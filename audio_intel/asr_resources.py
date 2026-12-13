"""Host-resource limits for ASR. No samples or telemetry enter job summaries."""
from __future__ import annotations

from contextvars import ContextVar
import json
from pathlib import Path
import shutil
import time
import threading
import os
import stat
from typing import Any

import psutil

from .model_registry import asr_aligner_model, default_asr_model, resolve_asr_model
from .utils import atomic_json, read_json

GIB = 1024**3
current_budget: ContextVar[Budget | None] = ContextVar('asr_budget', default=None)


class AsrResourceLimitError(RuntimeError):
    """A deliberate resource failure; never an optional enhancement fallback."""

    def __init__(self, message: str, diagnostic: dict[str, Any] | None = None):
        super().__init__(message)
        self.diagnostic = diagnostic


def _gib(size: int) -> str:
    return f'{size / GIB:.2f} GiB' if size >= GIB // 100 else f'{size} B'


def record_diagnostic(directory: Path, attempt: int, value: dict[str, Any]) -> None:
    def fits(data: dict[str, Any]) -> bool:
        rendered = json.dumps(data, ensure_ascii=False, indent=2).replace('\n', os.linesep)
        return len(rendered.encode('utf-8')) <= 16384

    try:
        if not fits(value):
            value = {key: value.get(key) for key in ('source', 'stage', 'phase', 'error', 'trigger')}
            if not fits(value):
                return
        atomic_json(directory / 'diagnostics' / f'attempt-{attempt}-resource-budget.json', value)
    except (OSError, ValueError, TypeError):
        pass


def memory_capacity() -> tuple[int, int]:
    memory = psutil.virtual_memory()
    total, available = memory.total, memory.available
    # cgroup v2 paths use the same namespace-aware resolution as exit evidence.
    from .executor_diagnostics import cgroup_memory_directory
    folder = cgroup_memory_directory()
    if folder is not None:
        try:
            limit = (folder / 'memory.max').read_text(encoding='utf-8').strip()
            if limit != 'max':
                total = min(total, int(limit))
                available = min(available, max(0, int(limit) - int((folder / 'memory.current').read_text(encoding='utf-8'))))
        except (OSError, ValueError):
            pass
    return total, available


def tree_rss(pid: int, created: float) -> int:
    process = psutil.Process(pid)
    if abs(process.create_time() - created) > .01:
        raise AsrResourceLimitError('ASR executor identity changed')
    result = process.memory_info().rss
    for child in process.children(recursive=True):
        try:
            result += child.memory_info().rss
        except psutil.NoSuchProcess:
            pass
    return result


class Budget:
    def __init__(self, policy: dict[str, Any], *, source: str = 'executor'):
        self.policy = policy
        self.source = source
        self.last_check = 0.
        self.peak_rss = policy['baseline_rss']
        self.peak_work = 0
        self.stage = 'starting'
        self.phase: str | None = None
        self.phase_peaks: dict[str, int] = {}
        self.audio_stores = []
        self.lock = threading.RLock()

    @classmethod
    def start(cls, config: Any, pid: int, work: Path, output: Path,
              *, request: dict[str, Any] | None = None) -> Budget:
        try:
            from .video_uploads import remaining_bytes
            total, available = memory_capacity()
            reserve = max(GIB, total // 10)
            process = psutil.Process(pid)
            baseline = tree_rss(pid, process.create_time())
            free = min(shutil.disk_usage(config.temp_dir).free, shutil.disk_usage(output).free) - remaining_bytes()
            model = None
            if request and request.get('compute_device') == 'cpu' and not config.mock_mode:
                model = resolve_asr_model(request.get('model'))
            estimate = model['cpu_memory_estimate_mib'] * 1024**2 if model else 0
            headroom = max(0, available - reserve)
            memory = config.asr_memory_budget_bytes or min(headroom, max(headroom // 2, estimate))
            disk = config.asr_work_budget_bytes or max(0, (free - config.min_free_disk_bytes) // 2)
            budget = cls(dict(version=1, pid=pid, created=process.create_time(), baseline_rss=baseline,
                              memory_bytes=memory, work_bytes=disk, memory_reserve=reserve,
                              initial_available_bytes=available, configured_memory_bytes=config.asr_memory_budget_bytes,
                              audio_cache_bytes=min(config.asr_audio_cache_max_bytes, memory // 4) // 262144 * 262144,
                              disk_reserve=config.min_free_disk_bytes, work=str(work), output=str(output)))
            if model:
                budget.policy.update(cpu_model=model['name'], cpu_memory_estimate_bytes=estimate)
                budget._preflight(model['name'], estimate, baseline, available)
            if memory <= 0 or disk <= 0:
                raise AsrResourceLimitError('Insufficient ASR resource headroom / ASR 资源余量不足')
            return budget
        except AsrResourceLimitError:
            raise
        except Exception as exc:
            raise AsrResourceLimitError('Cannot inspect ASR resource capacity') from exc

    def _preflight(self, model: str, estimate: int, rss: int, available: int) -> None:
        # The estimate covers the entire attempt. Do not charge the executor's
        # existing preprocessing allocations again before spawning the model.
        growth = max(0, rss - self.policy['baseline_rss'])
        remaining = max(0, estimate - growth)
        reserve = self.policy['memory_reserve']
        budget = self.policy['memory_bytes']
        shortfall = max(0, remaining + reserve - available)
        cap_gap = max(0, estimate - budget) if self.policy['configured_memory_bytes'] else 0
        if not shortfall and not cap_gap:
            return
        self.phase = 'preflight'
        message = (f'ASR {self.stage} / {model} CPU 内存预检失败。'
                   f'预计任务需 {_gib(estimate)}，当前可用 {_gib(available)}，系统预留 {_gib(reserve)}，'
                   f'任务预算 {_gib(budget)}。')
        if growth:
            message += f'任务已用 {_gib(growth)}，预计还需 {_gib(remaining)}。'
        if shortfall:
            message += f'系统内存尚缺 {_gib(shortfall)}，请释放内存后重试。'
        if cap_gap:
            message += (f'管理员上限尚差 {_gib(cap_gap)}，请将 AUDIO_INTEL_ASR_MEMORY_BUDGET_BYTES '
                        f'调整到至少 {estimate} 或设为 0（自动），重启服务后重试。')
        smaller = default_asr_model()
        smaller_bytes = smaller['cpu_memory_estimate_mib'] * 1024**2
        if smaller_bytes < estimate and smaller_bytes <= min(budget, available - reserve + growth):
            message += f'也可选择 {smaller["name"]} 重新提交。'
        message += (f'原始输入已保留。 CPU memory preflight failed. Estimated {_gib(estimate)}, '
                    f'available {_gib(available)}, reserve {_gib(reserve)}, budget {_gib(budget)}.')
        if shortfall:
            message += f' Free {_gib(shortfall)} and retry.'
        if cap_gap:
            message += ' Raise the administrator cap or reset it to 0 and restart before retrying.'
        trigger = dict(resource='cpu_memory_preflight', model=model, required_bytes=estimate,
                       tree_rss_bytes=rss, available_bytes=available, remaining_bytes=remaining,
                       system_shortfall_bytes=shortfall, configured_shortfall_bytes=cap_gap)
        raise AsrResourceLimitError(message, self.diagnostic(trigger))

    def check_stage(self, operation: str) -> None:
        self.stage = operation
        if 'cpu_model' not in self.policy or operation not in {'transcribe', 'align'}:
            self.check(force=True)
            return
        model, estimate = self.policy['cpu_model'], self.policy['cpu_memory_estimate_bytes']
        if operation == 'align':
            aligner = asr_aligner_model()
            model, estimate = aligner['name'], aligner['cpu_memory_estimate_mib'] * 1024**2
        with self.lock:
            self._check(memory=0, work=0, force=True, reclaim=True, disk_only=False,
                        preflight=(model, estimate))
        # CPU diarization has released the cache. Preserve its final counters
        # for a supervisor-triggered failure during either model stage.
        if operation == 'transcribe' and self.audio_stores:
            try:
                atomic_json(Path(self.policy['work']) / 'resource-audio-cache.json',
                            [store.stats for store in self.audio_stores])
            except OSError:
                pass

    def observe_progress(self, stage: str, current: int | None, activity: dict[str, Any] | None) -> None:
        self.stage = stage
        self.phase = None
        if stage.startswith('qwen3_asr_'):
            if activity and activity.get('unit') == 'model_load' and activity.get('current') == 0:
                self.phase = 'model_load'
            elif current is not None:
                self.phase = 'inference'
        elif stage.startswith('qwen3_forced_alignment_'):
            self.phase = 'model_load' if current is None else 'inference'

    def fail(self, resource: str, required: int, limit: int, rss: int, available: int) -> None:
        message = (f'ASR {self.stage}: {resource} requires {required} bytes; '
                   f'budget/available {max(0, limit)} bytes / 资源预算不足，输入已保留')
        trigger = dict(resource=resource, required_bytes=required, limit_bytes=limit,
                       tree_rss_bytes=rss, available_bytes=available)
        raise AsrResourceLimitError(message, self.diagnostic(trigger))

    def check(self, *, memory: int = 0, work: int = 0, force: bool = False,
              reclaim: bool = True, disk_only: bool = False) -> None:
        with self.lock:
            self._check(memory=memory, work=work, force=force, reclaim=reclaim, disk_only=disk_only)

    def _check(self, *, memory: int, work: int, force: bool, reclaim: bool, disk_only: bool,
               preflight: tuple[str, int] | None = None) -> None:
        if not force and not memory and not work and time.monotonic() - self.last_check < .5:
            return
        try:
            refresh = force or not hasattr(self, '_snapshot') or time.monotonic() - self.last_check >= .5
            if refresh:
                rss = tree_rss(self.policy['pid'], self.policy['created'])
                self.peak_rss = max(self.peak_rss, rss)
                used = 0
                for key in ('work', 'output'):
                    pending = [Path(self.policy[key])]
                    while pending:
                        directory = pending.pop()
                        try:
                            with os.scandir(directory) as entries:
                                for entry in entries:
                                    try:
                                        info = entry.stat(follow_symlinks=False)
                                    except FileNotFoundError:
                                        continue
                                    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
                                        continue
                                    if stat.S_ISDIR(info.st_mode):
                                        pending.append(Path(entry.path))
                                    elif stat.S_ISREG(info.st_mode):
                                        used += info.st_size
                        except FileNotFoundError:
                            continue
                self.peak_work = max(self.peak_work, used)
                _, available = memory_capacity()
                from .video_uploads import remaining_bytes
                volumes = {}
                for key in ('work', 'output'):
                    path = Path(self.policy[key])
                    if not path.exists():
                        path = path.parent
                    device = path.stat().st_dev
                    if device not in volumes:
                        volumes[device] = shutil.disk_usage(path).free
                free = min(volumes.values()) - remaining_bytes()
                self._snapshot = rss, used, available, free
                self._cache_snapshot = sum(x.memory_bytes for x in self.audio_stores)
                self._write_snapshot = sum(x.stats['spilled_bytes'] + x.stats['normalized_written_bytes'] for x in self.audio_stores)
                self.last_check = time.monotonic()
            else:
                rss, used, available, free = self._snapshot
                growth = max(0, sum(x.memory_bytes for x in self.audio_stores) - self._cache_snapshot)
                writes = max(0, sum(x.stats['spilled_bytes'] + x.stats['normalized_written_bytes'] for x in self.audio_stores) - self._write_snapshot)
                if memory >= 64 * 1024**2:
                    rss = tree_rss(self.policy['pid'], self.policy['created'])
                    _, available = memory_capacity()
                    self.peak_rss = max(self.peak_rss, rss)
                    self._cache_snapshot = sum(x.memory_bytes for x in self.audio_stores)
                    self._snapshot = rss, self._snapshot[1], available, self._snapshot[3]
                else:
                    rss += growth
                    available -= growth
                used += writes
                free -= writes
            if self.phase and refresh:
                self.phase_peaks[self.phase] = max(rss, self.phase_peaks.get(self.phase, 0))
            if reclaim and not disk_only and any(x.memory_bytes for x in self.audio_stores):
                margin = min(512 * 1024**2, self.policy['memory_bytes'] // 10)
                needed = max(0, rss + memory - self.policy['baseline_rss'] - self.policy['memory_bytes'] + margin,
                             memory - available + self.policy['memory_reserve'] + margin)
                if needed:
                    freed = 0
                    for store in self.audio_stores:
                        try:
                            freed += store.reclaim(needed - freed)
                        except AsrResourceLimitError:
                            break  # Soft reclamation is optional; enforce the hard limits below.
                        if freed >= needed:
                            break
                    if freed:
                        self._check(memory=memory, work=work, force=True, reclaim=False, disk_only=False,
                                    preflight=preflight)
                        return
            if preflight:
                self._preflight(*preflight, rss, available)
            checks = [('memory growth', rss + memory - self.policy['baseline_rss'], self.policy['memory_bytes']),
                      ('system memory', memory + self.policy['memory_reserve'], available),
                      ('workspace', used + work, self.policy['work_bytes']),
                      ('disk headroom', work, free - self.policy['disk_reserve'])]
            for name, required, limit in checks:
                if disk_only and name in {'memory growth', 'system memory'}:
                    continue
                if required > limit:
                    self.fail(name, required, limit, rss, available)
        except AsrResourceLimitError:
            raise
        except psutil.NoSuchProcess:
            return  # Supervisor reconciles an exited executor via the normal exit path.
        except Exception as exc:
            raise AsrResourceLimitError('Cannot inspect ASR resource usage') from exc

    def diagnostic(self, trigger: dict[str, Any] | None = None) -> dict[str, Any]:
        value = dict(policy=self.policy, observed_peak_tree_rss_bytes=self.peak_rss,
                     observed_peak_work_bytes=self.peak_work, stage=self.stage, phase=self.phase,
                     source=self.source, trigger=trigger, phase_peak_tree_rss_bytes=dict(self.phase_peaks),
                     note='RSS sums shared pages conservatively; sampling is not an OS hard limit.')
        if self.audio_stores:
            value['audio_cache'] = [dict(x.stats) for x in self.audio_stores]
        elif self.source == 'supervisor' and 'cpu_model' in self.policy:
            try:
                cache = read_json(Path(self.policy['work']) / 'resource-audio-cache.json')
                if cache:
                    value['audio_cache'] = cache
            except OSError:
                pass
        return value

    def record(self, directory: Path, attempt: int, error: str | None = None) -> None:
        record_diagnostic(directory, attempt, dict(self.diagnostic(), error=error))


def check_resources(*, memory: int = 0, work: int = 0, stage: str | None = None) -> None:
    budget = current_budget.get()
    if budget:
        if stage:
            budget.stage = stage
        budget.check(memory=memory, work=work)


def clustering_memory(windows: int) -> int:
    # Pinned FunASR: spectral below 2048, UMAP/HDBSCAN (min cluster size 10) above.
    return windows ** 2 * 64 if windows < 2048 else windows * 16384 + (windows // 10 + 1) ** 2 * 64
