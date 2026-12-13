from __future__ import annotations

import argparse
import multiprocessing
import os
import shutil
import signal
import socket
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Callable

import psutil

from .config import settings
from .db import (
    claim_job, finish_job, get_job, get_job_control, init_db, recover_stale,
    touch_job_heartbeat, update_job, update_job_progress, update_voiceprint_sample,
    upsert_worker, utcnow,
)
from .observability import stage_details
from .executor_diagnostics import ExecutorDiagnostics
from .asr_resources import AsrResourceLimitError, Budget, current_budget, record_diagnostic
from .utils import atomic_json, read_json


WORKER_MONITOR_SECONDS = 0.10
EXECUTOR_TERMINATE_SECONDS = 0.75
EXECUTOR_KILL_SECONDS = 0.50
WORKER_HEARTBEAT_SECONDS = 1.0
EXECUTOR_RECYCLE_ATTRIBUTE = "_audio_intel_executor_recycle_reason"


class JobCancelled(RuntimeError):
    pass


def mark_executor_for_recycle(exc: BaseException, reason: str) -> None:
    setattr(exc, EXECUTOR_RECYCLE_ATTRIBUTE, reason)


def _fail_voiceprint_import(job: dict[str, Any], message: str) -> None:
    request = job.get("request") or {}
    if request.get("purpose") != "voiceprint_import":
        return
    try:
        update_voiceprint_sample(
            request.get("voiceprint_sample_id", ""), state="failed",
            error_message=message[:500],
        )
    except Exception:
        pass


class JobContext:
    def __init__(self, job: dict[str, Any], worker_id: str, worker_pid: int | None = None) -> None:
        self.job = job
        self.job_id = job["id"]
        self.worker_id = worker_id
        self.worker_pid = worker_pid or os.getpid()
        self.work_dir = settings.temp_dir / self.job_id
        self.output_dir = settings.jobs_dir / self.job_id / "output"
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def progress(
        self, value: float, stage: str,
        completed: int | None = None, total: int | None = None,
        *, stage_progress: float | None = None, unit: str | None = None,
        basis: str = "observed", activity: dict[str, Any] | None = None,
    ) -> None:
        snapshot = get_job_control(self.job_id)
        if snapshot and snapshot.get("cancel_requested"):
            raise JobCancelled("Job cancellation requested")
        budget = current_budget.get()
        if budget:
            budget.observe_progress(stage, completed, activity)
        detail = stage_details({
            "stage": stage, "stage_current": completed, "stage_total": total,
            "stage_progress": stage_progress, "stage_unit": unit,
            "progress_basis": basis, "progress_activity": activity,
        })
        update_job_progress(
            self.job_id, max(0.01, min(float(value), 0.99)), stage,
            detail["stage_code"], completed, total,
            stage_progress=detail["stage_progress"], stage_unit=detail["unit"],
            progress_basis=detail["basis"], activity=detail["activity"],
            worker=(self.worker_id, self.job["kind"], self.worker_pid, "busy", self.job_id,
                    {"stage": stage, "executor_pid": os.getpid()}),
            return_job=False,
        )

    def set_input_duration(self, seconds: float) -> None:
        update_job(self.job_id, input_duration_seconds=max(0.0, float(seconds)))


def _processor(kind: str) -> Callable[[JobContext], dict[str, Any]]:
    if kind == "asr":
        from asr.pipeline import process_job
    else:
        from tts.pipeline import process_job
    return process_job


def _run_one_job(
    kind: str,
    job_id: str,
    worker_id: str,
    worker_pid: int,
    processor: Callable[[JobContext], dict[str, Any]],
) -> dict[str, Any]:
    job = get_job(job_id)
    if job is None or job["state"] != "running" or job.get("worker_id") != worker_id:
        return {"state": "skipped", "recycle_reason": None}
    context = JobContext(job, worker_id, worker_pid)
    state = "failed"
    recycle_reason: str | None = None
    budget = None
    resource_failure = False
    token = current_budget.set(None)
    try:
        if kind == 'asr':
            budget = Budget.start(settings, os.getpid(), context.work_dir, context.output_dir, request=job['request'])
            current_budget.set(budget)
            atomic_json(context.work_dir / 'resource-policy.json', budget.policy)
        result = processor(context)
        if budget:
            budget.check(force=True)
            budget.record(settings.jobs_dir / job_id, job['attempts'])
        current = get_job(job_id)
        if current and current.get("cancel_requested"):
            raise JobCancelled("Job cancellation requested")
        shutil.rmtree(context.work_dir, ignore_errors=True)
        finish_job(
            job_id, "succeeded", stage="completed", progress=1,
            result_json=result, heartbeat_at=utcnow(),
        )
        state = "succeeded"
    except AsrResourceLimitError as exc:
        resource_failure = True
        return {"state": "resource_limited", "error_message": str(exc)[:2000],
                "diagnostic": exc.diagnostic or (budget.diagnostic() if budget else None)}
    except JobCancelled as exc:
        # The supervisor owns terminal cancellation. Keeping the row running here
        # ensures clients cannot observe ``cancelled`` before this executor and
        # every stage child have exited.
        state = "cancelled"
    except Exception as exc:
        if job["request"].get("purpose") == "tts_document":
            from tts.document import retry_delay
            delay = retry_delay(job, exc)
            if delay is not None:
                update_job(job_id, stage="document_retry_wait", stage_code="document_retry_wait",
                           error_code=type(exc).__name__, error_message=f"Automatic retry in {delay}s: {str(exc)[:1000]}")
                return {"state": "retrying", "recycle_reason": "document_resource_retry", "retry_delay": str(delay)}
        marked_reason = getattr(exc, EXECUTOR_RECYCLE_ATTRIBUTE, None)
        if isinstance(marked_reason, str) and marked_reason:
            recycle_reason = marked_reason
        _fail_voiceprint_import(job, str(exc))
        error_path = settings.jobs_dir / job_id / "error.log"
        error_path.parent.mkdir(parents=True, exist_ok=True)
        error_path.write_text(traceback.format_exc(), encoding="utf-8")
        shutil.rmtree(context.work_dir, ignore_errors=True)
        finish_job(
            job_id, "failed", stage="failed", error_code=type(exc).__name__,
            error_message=str(exc)[:2000], heartbeat_at=utcnow(),
        )
        state = "failed"
    finally:
        current_budget.reset(token)
        # Supervisor records terminal resource failure only after the complete tree exits.
        if not resource_failure:
            shutil.rmtree(context.work_dir, ignore_errors=True)
    return {"state": state, "recycle_reason": recycle_reason}


def _executor_main(kind: str, worker_id: str, worker_pid: int, connection: Any) -> None:
    processor = _processor(kind)
    try:
        while True:
            try:
                job_id = connection.recv()
            except EOFError:
                return
            if job_id is None:
                return
            outcome = _run_one_job(kind, str(job_id), worker_id, worker_pid, processor)
            try:
                connection.send({"job_id": job_id, **outcome})
            except (BrokenPipeError, EOFError, OSError):
                return
    finally:
        connection.close()


def _receive_executor_message(connection: Any, timeout: float = 0.0) -> Any:
    try:
        return connection.recv() if connection.poll(timeout) else None
    except (EOFError, BrokenPipeError):
        # Windows can report a closed pipe from poll(), before is_alive()
        # observes the executor exit. The supervisor owns exit/cleanup recovery.
        return None


def _executor_metadata_path(kind: str) -> Path:
    return settings.run_dir / f"{kind}-executor.json"


def _alive(processes: list[psutil.Process]) -> list[psutil.Process]:
    alive = []
    for process in processes:
        try:
            if process.is_running() and process.status() != psutil.STATUS_ZOMBIE:
                alive.append(process)
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            pass
    return alive


def _terminate_processes(processes: list[psutil.Process]) -> list[psutil.Process]:
    targets = _alive(processes)
    for process in targets:
        try:
            process.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    _, alive = psutil.wait_procs(targets, timeout=EXECUTOR_TERMINATE_SECONDS)
    for process in alive:
        try:
            process.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    _, alive = psutil.wait_procs(alive, timeout=EXECUTOR_KILL_SECONDS)
    return _alive(alive)


def _terminate_process_tree(pid: int) -> list[int]:
    try:
        root = psutil.Process(pid)
        processes = list(reversed(root.children(recursive=True))) + [root]
    except (psutil.NoSuchProcess, psutil.ZombieProcess):
        return []
    return [process.pid for process in _terminate_processes(processes)]


def _terminate_remaining(pids: list[int]) -> list[int]:
    processes = []
    for pid in pids:
        try:
            processes.append(psutil.Process(pid))
        except (psutil.NoSuchProcess, psutil.ZombieProcess):
            pass
    return [process.pid for process in _terminate_processes(processes)]


def _cleanup_stale_executor(kind: str) -> None:
    path = _executor_metadata_path(kind)
    metadata = read_json(path, {}) or {}
    try:
        pid = int(metadata["pid"])
        expected_created = float(metadata["created_at"])
        process = psutil.Process(pid)
        same_process = abs(process.create_time() - expected_created) < 0.01
        same_runtime = Path(process.exe()).resolve() == Path(metadata["executable"]).resolve()
        if same_process and same_runtime:
            remaining = _terminate_process_tree(pid)
            if remaining:
                raise RuntimeError(f"Unable to stop stale executor processes: {remaining}")
    except (
        KeyError, TypeError, ValueError, psutil.NoSuchProcess,
        psutil.ZombieProcess, psutil.AccessDenied,
    ):
        pass
    finally:
        path.unlink(missing_ok=True)


def _spawn_executor(kind: str, worker_id: str, worker_pid: int) -> tuple[Any, Any]:
    context = multiprocessing.get_context("spawn")
    parent_connection, child_connection = context.Pipe()
    process = context.Process(
        target=_executor_main,
        args=(kind, worker_id, worker_pid, child_connection),
        name=f"audio-intel-{kind}-executor",
    )
    process.start()
    child_connection.close()
    created_at = psutil.Process(process.pid).create_time()
    atomic_json(_executor_metadata_path(kind), {
        "pid": process.pid,
        "created_at": created_at,
        "executable": sys.executable,
        "worker_id": worker_id,
    })
    return process, parent_connection


def _retire_executor(kind: str, process: Any, connection: Any) -> None:
    descendants: list[int] = []
    try:
        descendants = [child.pid for child in psutil.Process(process.pid).children(recursive=True)]
    except (psutil.NoSuchProcess, psutil.ZombieProcess, psutil.AccessDenied):
        pass
    try:
        connection.send(None)
    except (BrokenPipeError, EOFError, OSError):
        pass
    try:
        connection.close()
    except (BrokenPipeError, EOFError, OSError):
        pass
    process.join(timeout=EXECUTOR_TERMINATE_SECONDS)
    remaining = _terminate_remaining(descendants)
    if process.is_alive():
        remaining.extend(_terminate_process_tree(process.pid))
    remaining = list(dict.fromkeys(remaining))
    while remaining:
        time.sleep(0.25)
        remaining = _terminate_remaining(remaining)
    process.join(timeout=0.1)
    _executor_metadata_path(kind).unlink(missing_ok=True)


def _forced_cancel(job: dict[str, Any]) -> None:
    current = get_job(job["id"])
    if current is None or current["state"] != "running":
        return
    message = "Job cancelled after the execution process tree stopped"
    _fail_voiceprint_import(current, message)
    shutil.rmtree(settings.temp_dir / job["id"], ignore_errors=True)
    from .document_store import clean_partials
    clean_partials(job["id"], settings.jobs_dir)
    finish_job(
        job["id"], "cancelled", stage="cancelled", error_code="cancelled",
        error_message=message, heartbeat_at=utcnow(),
    )


def _complete_cancelled_executor(
    kind: str, process: Any, connection: Any, job: dict[str, Any],
) -> None:
    remaining_processes = _terminate_process_tree(process.pid)
    while remaining_processes:
        update_job(
            job["id"], stage="cancelling",
            error_message=f"Waiting for worker processes to stop: {remaining_processes}",
            heartbeat_at=utcnow(),
        )
        time.sleep(0.25)
        remaining_processes = _terminate_remaining(remaining_processes)
    process.join(timeout=0.1)
    _forced_cancel(job)
    connection.close()
    _executor_metadata_path(kind).unlink(missing_ok=True)


def _complete_resource_failure(kind: str, process: Any, connection: Any, job: dict, message: str,
                               diagnostic: dict[str, Any] | None) -> None:
    _retire_executor(kind, process, connection)
    current = get_job(job['id'])
    if current is None or current['state'] != 'running':
        return
    if current.get('cancel_requested'):
        _forced_cancel(current)
        return
    from .document_store import clean_partials
    clean_partials(job['id'], settings.jobs_dir)
    # Only the supervisor publishes a failed attempt. A competing sample during
    # shutdown must not replace the one that caused the terminal error.
    directory = settings.jobs_dir / job['id']
    message = message[:2000]
    evidence = diagnostic or {'stage': current['stage'], 'policy': None, 'source': 'executor'}
    record_diagnostic(directory, current['attempts'], dict(evidence, error=message))
    shutil.rmtree(settings.temp_dir / job['id'], ignore_errors=True)
    _fail_voiceprint_import(current, message)
    try:
        (directory / 'error.log').write_text(message, encoding='utf-8')
    except OSError:
        pass
    finish_job(job['id'], 'failed', stage='failed', error_code='AsrResourceLimitError',
               error_message=message[:2000], heartbeat_at=utcnow())


def run(kind: str) -> None:
    init_db()
    from .db import keep_database_open
    with keep_database_open():
        _run(kind)


def _run(kind: str) -> None:
    worker_pid = os.getpid()
    worker_id = f"{kind}-{socket.gethostname()}-{worker_pid}"
    stop = False

    def request_stop(*_: object) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    _cleanup_stale_executor(kind)
    recovered = recover_stale(kind)
    process, connection = _spawn_executor(kind, worker_id, worker_pid)
    upsert_worker(worker_id, kind, worker_pid, "idle", details={
        "recovered_jobs": recovered, "executor_pid": process.pid,
    })
    current_job: dict[str, Any] | None = None
    next_heartbeat = 0.0
    next_idle_heartbeat = 0.0
    remaining_processes: list[int] = []
    executor_dirty = False
    idle_since: float | None = None
    diagnostics: ExecutorDiagnostics | None = None
    resource_budget: Budget | None = None

    try:
        while not stop:
            if not process.is_alive():
                if current_job is not None:
                    from .document_store import clean_partials
                    clean_partials(current_job["id"], settings.jobs_dir)
                    current = get_job(current_job["id"])
                    if current and current["state"] == "running":
                        if current.get("cancel_requested"):
                            _forced_cancel(current)
                        else:
                            probe = diagnostics or ExecutorDiagnostics(process.pid)
                            message = probe.record(current, process.exitcode,
                                                   settings.jobs_dir / current['id'], utcnow())
                            _fail_voiceprint_import(current, message)
                            shutil.rmtree(settings.temp_dir / current["id"], ignore_errors=True)
                            finish_job(
                                current["id"], "failed", stage="failed",
                                error_code="WorkerProcessExit", error_message=message,
                                heartbeat_at=utcnow(),
                            )
                connection.close()
                process.join(timeout=0.1)
                time.sleep(min(settings.worker_poll_seconds, 0.5))
                process, connection = _spawn_executor(kind, worker_id, worker_pid)
                current_job = None
                executor_dirty = False
                idle_since = None
                diagnostics = None
                upsert_worker(worker_id, kind, worker_pid, "idle", details={"executor_pid": process.pid})

            if current_job is None:
                current_job = claim_job(kind, worker_id)
                if current_job is None:
                    if executor_dirty:
                        now = time.monotonic()
                        if idle_since is None:
                            idle_since = now
                        if now - idle_since >= settings.executor_idle_seconds:
                            _retire_executor(kind, process, connection)
                            if stop:
                                break
                            process, connection = _spawn_executor(kind, worker_id, worker_pid)
                            executor_dirty = False
                            idle_since = None
                            upsert_worker(
                                worker_id, kind, worker_pid, "idle",
                                details={"executor_pid": process.pid},
                            )
                            continue
                    if time.monotonic() >= next_idle_heartbeat:
                        upsert_worker(worker_id, kind, worker_pid, "idle", details={"executor_pid": process.pid})
                        next_idle_heartbeat = time.monotonic() + 5.0
                    time.sleep(settings.worker_poll_seconds)
                    continue
                idle_since = None
                upsert_worker(
                    worker_id, kind, worker_pid, "busy", current_job["id"],
                    {"stage": "starting", "executor_pid": process.pid},
                )
                diagnostics = ExecutorDiagnostics(process.pid)
                resource_budget = None
                connection.send(current_job["id"])
                next_heartbeat = 0.0

            completed = _receive_executor_message(connection)
            if completed is not None:
                if completed.get("job_id") == current_job["id"]:
                    if completed.get("state") == "resource_limited":
                        _complete_resource_failure(kind, process, connection, current_job,
                                                   completed['error_message'], completed.get('diagnostic'))
                        process, connection = _spawn_executor(kind, worker_id, worker_pid)
                        current_job = None
                        resource_budget = None
                        executor_dirty = False
                        idle_since = None
                        upsert_worker(worker_id, kind, worker_pid, 'idle', details={'executor_pid': process.pid})
                        continue
                    if completed.get("state") == "retrying":
                        _retire_executor(kind, process, connection)
                        from .document_store import clean_partials
                        clean_partials(current_job["id"], settings.jobs_dir)
                        deadline = time.monotonic() + float(completed["retry_delay"])
                        while not stop and time.monotonic() < deadline:
                            current = get_job_control(current_job["id"])
                            if current is None or current.get("cancel_requested"):
                                if current:
                                    _forced_cancel(current)
                                current_job = None
                                break
                            touch_job_heartbeat(current_job["id"])
                            time.sleep(min(.25, max(0, deadline - time.monotonic())))
                        if stop:
                            break
                        process, connection = _spawn_executor(kind, worker_id, worker_pid)
                        executor_dirty = False
                        idle_since = None
                        upsert_worker(worker_id, kind, worker_pid, "running" if current_job else "idle", current_job["id"] if current_job else None, details={"executor_pid": process.pid})
                        if current_job is not None:
                            update_job(current_job["id"], error_code=None, error_message=None)
                            diagnostics = ExecutorDiagnostics(process.pid)
                            connection.send(current_job["id"])
                        continue
                    if completed.get("state") == "cancelled":
                        _complete_cancelled_executor(kind, process, connection, current_job)
                        process, connection = _spawn_executor(kind, worker_id, worker_pid)
                        current_job = None
                        executor_dirty = False
                        idle_since = None
                        upsert_worker(
                            worker_id, kind, worker_pid, "idle",
                            details={"executor_pid": process.pid},
                        )
                        continue
                    recycle_reason = completed.get("recycle_reason")
                    if isinstance(recycle_reason, str) and recycle_reason:
                        _retire_executor(kind, process, connection)
                        process, connection = _spawn_executor(kind, worker_id, worker_pid)
                        current_job = None
                        executor_dirty = False
                        idle_since = None
                        upsert_worker(
                            worker_id, kind, worker_pid, "idle",
                            details={
                                "executor_pid": process.pid,
                                "recycled_after": recycle_reason,
                            },
                        )
                        continue
                    current_job = None
                    executor_dirty = True
                    idle_since = None
                    upsert_worker(worker_id, kind, worker_pid, "idle", details={"executor_pid": process.pid})
                continue

            current = get_job_control(current_job["id"])
            if current is None or current["state"] != "running":
                time.sleep(WORKER_MONITOR_SECONDS)
                continue

            now = time.monotonic()
            if now >= next_heartbeat:
                if kind == 'asr' and not current.get('cancel_requested'):
                    policy_path = settings.temp_dir / current['id'] / 'resource-policy.json'
                    if resource_budget is None:
                        policy = read_json(policy_path)
                        if policy:
                            resource_budget = Budget(policy, source='supervisor')
                    if resource_budget and process.is_alive() and policy_path.exists():
                        resource_budget.observe_progress(current['stage'], current['stage_current'],
                                                         current['progress_activity'])
                        try:
                            resource_budget.check(force=True)
                        except AsrResourceLimitError as exc:
                            _complete_resource_failure(kind, process, connection, current, str(exc),
                                                       exc.diagnostic or resource_budget.diagnostic())
                            process, connection = _spawn_executor(kind, worker_id, worker_pid)
                            current_job = None
                            resource_budget = None
                            executor_dirty = False
                            idle_since = None
                            upsert_worker(worker_id, kind, worker_pid, 'idle', details={'executor_pid': process.pid})
                            continue
                if diagnostics is not None:
                    diagnostics.sample()
                touch_job_heartbeat(current["id"], worker=(
                    worker_id, kind, worker_pid, "busy", current["id"],
                    {"stage": current["stage"], "executor_pid": process.pid},
                ))
                next_heartbeat = now + WORKER_HEARTBEAT_SECONDS

            if not current.get("cancel_requested"):
                time.sleep(WORKER_MONITOR_SECONDS)
                continue

            cooperative_deadline = time.monotonic() + max(0.0, settings.cancel_grace_seconds)
            cooperative_cancelled = False
            while time.monotonic() < cooperative_deadline and process.is_alive():
                completed = _receive_executor_message(connection, WORKER_MONITOR_SECONDS)
                if completed is not None:
                    if completed.get("job_id") == current["id"]:
                        cooperative_cancelled = completed.get("state") in {"cancelled", "resource_limited"}
                        if not cooperative_cancelled:
                            current_job = None
                            executor_dirty = True
                            idle_since = None
                        break
                latest = get_job_control(current["id"])
                if latest is None or latest["state"] != "running":
                    current_job = None
                    break
            if current_job is None:
                upsert_worker(worker_id, kind, worker_pid, "idle", details={"executor_pid": process.pid})
                continue

            _complete_cancelled_executor(kind, process, connection, current)
            process, connection = _spawn_executor(kind, worker_id, worker_pid)
            current_job = None
            executor_dirty = False
            idle_since = None
            upsert_worker(worker_id, kind, worker_pid, "idle", details={"executor_pid": process.pid})
    finally:
        try:
            connection.close()
        except Exception:
            pass
        if process.pid:
            remaining_processes.extend(_terminate_process_tree(process.pid))
        remaining_processes = list(dict.fromkeys(remaining_processes))
        while remaining_processes:
            remaining_processes = _terminate_remaining(remaining_processes)
        process.join(timeout=0.1)
        _executor_metadata_path(kind).unlink(missing_ok=True)
        upsert_worker(worker_id, kind, worker_pid, "stopped")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=("asr", "tts"))
    run(parser.parse_args().kind)
