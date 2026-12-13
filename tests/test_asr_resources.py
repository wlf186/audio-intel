import json
import os
from pathlib import Path
import subprocess
import sys
import tracemalloc
import types
from dataclasses import replace

import numpy as np
import pytest
import soundfile as sf

from audio_intel import asr_resources as resources, db, worker
from audio_intel.audio_store import AudioStore, BLOCK, MAX_READ, speaker_windows, window_audio
from audio_intel.asr_resources import GIB
from audio_intel.config import settings
from test_worker import _wait_for_job, _stop_test_supervisor


def test_13_hour_decode_buffers_are_bounded(tmp_path, monkeypatch):
    class VirtualAudio:
        def __len__(self):
            return 779_695_104
        def __getitem__(self, item):
            assert item.stop - item.start <= BLOCK
            return np.full(min(item.stop, len(self)) - item.start, -.25, dtype=np.float32)
    with AudioStore(tmp_path / 'virtual.f32') as store:
        monkeypatch.setattr(store, '_write', lambda block: 0)
        tracemalloc.start()
        try:
            store.append(VirtualAudio())
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert len(store) == 779_695_104 and store.peak == .25
        assert peak < 64 * 1024**2


def test_vad_keeps_60_second_cache_and_final_flush(tmp_path, monkeypatch):
    from asr.pipeline import run_vad
    calls = []
    class Model:
        def generate(self, input, fs, cache, **kwargs):
            calls.append((len(input), id(cache), kwargs))
            count = cache.get('count', 0)
            cache['count'] = count + 1
            return [{'value': [[count * 60000, count * 60000 + 100]]}]
    monkeypatch.setitem(sys.modules, 'funasr', types.SimpleNamespace(AutoModel=lambda **kwargs: Model()))
    with AudioStore(tmp_path / 'vad.f32') as store:
        store.silence(120 * 16000 + 127)
        result = run_vad(store, 16000)
    assert [x[0] for x in calls] == [960000, 960000, 127]
    assert len({x[1] for x in calls}) == 1
    assert [x[2]['is_final'] for x in calls] == [False, False, True]
    assert all(x[2]['chunk_size'] == 60000 and not x[2]['is_streaming_input'] for x in calls)
    assert result[-1] == {'start': 120., 'end': 120.1}


def test_store_preserves_unquantized_samples_normalization_and_wav(tmp_path):
    values = (np.sin(np.arange(200_137) / 13) * 2).astype(np.float32)
    expected = values.copy()
    expected /= float(np.max(np.abs(expected)))
    target = tmp_path / 'normalized.wav'
    with AudioStore(tmp_path / 'samples.f32') as store:
        for offset in range(0, len(values), 1024):
            store.append(values[offset:offset + 1024])
        store.finish(target)
        assert np.array_equal(store[:], expected)
        with pytest.raises(TypeError):
            np.asarray(store)
        with pytest.raises(ValueError):
            store.read(0, MAX_READ + 1)
    sf.write(tmp_path / 'legacy.wav', expected, 16000, subtype='PCM_16')
    assert target.read_bytes() == (tmp_path / 'legacy.wav').read_bytes()
    target.unlink()  # Native Windows handle ownership.
    assert not (tmp_path / 'samples.f32').exists()


def test_60_second_float_endpoints_preserve_the_extra_sample(tmp_path, monkeypatch):
    from asr import pipeline
    monkeypatch.setattr(pipeline, 'settings', replace(settings, mock_mode=False))
    start, end = 2.01, 62.01
    first, last = int(start * 16000), int(end * 16000)
    assert last - first == 960001
    values = np.linspace(-.7, .7, last + 1, dtype=np.float32)
    with AudioStore(tmp_path / 'endpoints.f32') as store:
        store.append(values)
        chunks = pipeline.combine_vad([{'start': start, 'end': end}], end)
        assert len(chunks) == 1
        output = pipeline.write_chunks(store, 16000, chunks, tmp_path / 'chunks')
    sf.write(tmp_path / 'legacy.wav', values[first:last], 16000, subtype='PCM_16')
    assert Path(output[0]['path']).read_bytes() == (tmp_path / 'legacy.wav').read_bytes()


@pytest.mark.parametrize('enhanced', [False, True])
def test_no_vad_fallback_streams_original_long_chunk(tmp_path, monkeypatch, enhanced):
    from asr import pipeline
    monkeypatch.setattr(pipeline, 'settings', replace(settings, mock_mode=False))
    values = np.linspace(-.6, .6, 65 * 16000, dtype=np.float32)
    source = tmp_path / 'enhanced.wav'
    sf.write(source, values, 16000, subtype='PCM_16')
    with AudioStore(tmp_path / 'long.f32') as store:
        store.append(values)
        chunks = pipeline.combine_vad([], 65.)
        assert chunks == [{'start': 0., 'end': 65.}]
        output = pipeline.write_chunks(store, 16000, chunks, tmp_path / 'chunks', source=source if enhanced else None)
    assert Path(output[0]['path']).read_bytes() == source.read_bytes()


def test_model_input_budget_rejects_large_no_vad_chunk_before_spawn(tmp_path, monkeypatch):
    from asr import pipeline
    monkeypatch.setattr(resources, 'tree_rss', lambda *args: 100)
    monkeypatch.setattr(resources, 'memory_capacity', lambda: (10 * 1024**3, 10 * 1024**3))
    monkeypatch.setattr('audio_intel.video_uploads.remaining_bytes', lambda: 0)
    monkeypatch.setattr(pipeline.subprocess, 'Popen', lambda *a, **k: pytest.fail('Must reject before spawning'))
    token = resources.current_budget.set(resources.Budget(policy(tmp_path)))
    try:
        with pytest.raises(resources.AsrResourceLimitError, match='memory growth'):
            pipeline.run_stage('transcribe', {'chunks': [{'start': 0., 'end': 13.5 * 3600}], 'batch_size': 1}, tmp_path)
        assert not (tmp_path / 'transcribe-input.json').exists()
    finally:
        resources.current_budget.reset(token)


def test_silence_and_window_descriptors_match_legacy(tmp_path):
    from importlib.util import find_spec
    with AudioStore(tmp_path / 'samples.f32') as store:
        store.silence(16000)
        store.append(np.ones(91_321, dtype=np.float32))
        regions = [{'start': 1., 'end': 1.5}, {'start': 2., 'end': 6.7}]
        descriptors = speaker_windows(store, regions)
        assert all(isinstance(x[2], tuple) for x in descriptors)
        assert np.max(np.abs(store[:16000])) == 0
        for item in descriptors:
            samples = window_audio(store, item)
            assert len(samples) == 24000
        if find_spec('funasr'):
            from funasr.models.campplus.utils import sv_chunk
            old = sv_chunk([[x['start'], x['end'], store[int(x['start'] * 16000):int(x['end'] * 16000)]] for x in regions])
            assert [(x[0], x[1]) for x in old] == [(x[0], x[1]) for x in descriptors]
            assert all(np.array_equal(x[2], window_audio(store, y)) for x, y in zip(old, descriptors))


def policy(tmp_path):
    tmp_path.mkdir(exist_ok=True)
    return dict(pid=os.getpid(), created=resources.psutil.Process().create_time(), baseline_rss=0,
                memory_bytes=1024**3, work_bytes=1024**3, memory_reserve=0, disk_reserve=0,
                work=str(tmp_path), output=str(tmp_path / 'output'))


@pytest.fixture
def cpu_host(tmp_path, monkeypatch):
    host = dict(total=32 * GIB, available=20 * GIB, rss=GIB)
    monkeypatch.setattr(resources, 'memory_capacity', lambda: (host['total'], host['available']))
    monkeypatch.setattr(resources, 'tree_rss', lambda *_: host['rss'])
    monkeypatch.setattr('audio_intel.video_uploads.remaining_bytes', lambda: 0)
    config = replace(settings, temp_dir=tmp_path, mock_mode=False, asr_memory_budget_bytes=0,
                     asr_work_budget_bytes=GIB, min_free_disk_bytes=0)
    return host, config


@pytest.mark.parametrize('model,device,mock,available,cap,expected', [
    ('qwen3-asr-1.7b', 'cpu', False, 20, 0, 15 * GIB),
    ('Qwen/Qwen3-ASR-1.7B', 'cpu', False, 20, 16, 16 * GIB),
    (None, 'cpu', False, 13, 0, 8 * GIB),
    ('qwen3-asr-0.6b', 'cpu', False, 26, 0, (26 * GIB - 32 * GIB // 10) // 2),
    ('qwen3-asr-1.7b', 'gpu', False, 13, 0, (13 * GIB - 32 * GIB // 10) // 2),
    ('qwen3-asr-1.7b', 'cpu', True, 13, 0, (13 * GIB - 32 * GIB // 10) // 2),
])
def test_cpu_model_budget_is_scoped_to_real_cpu_jobs(
    tmp_path, cpu_host, model, device, mock, available, cap, expected,
):
    host, config = cpu_host
    host['available'] = available * GIB
    config = replace(config, mock_mode=mock, asr_memory_budget_bytes=cap * GIB)
    budget = resources.Budget.start(config, os.getpid(), tmp_path, tmp_path,
                                    request={'model': model, 'compute_device': device})
    assert budget.policy['memory_bytes'] == expected
    assert ('cpu_model' in budget.policy) == (device == 'cpu' and not mock)
    assert budget.policy['audio_cache_bytes'] <= expected // 4


@pytest.mark.parametrize('available,cap', [(13, 0), (15, 0), (15, 24), (26, 6), (13, 6), (2, 0)])
def test_cpu_preflight_separates_system_and_configured_limit(tmp_path, cpu_host, available, cap):
    host, config = cpu_host
    host['available'] = available * GIB
    config = replace(config, asr_memory_budget_bytes=cap * GIB)
    with pytest.raises(resources.AsrResourceLimitError, match='Qwen3-ASR-1.7B') as error:
        resources.Budget.start(config, os.getpid(), tmp_path, tmp_path,
                               request={'model': 'qwen3-asr-1.7b', 'compute_device': 'cpu'})
    diagnostic = error.value.diagnostic
    assert diagnostic['phase'] == 'preflight'
    trigger = diagnostic['trigger']
    assert trigger['system_shortfall_bytes'] == max(0, 15 * GIB + 32 * GIB // 10 - available * GIB)
    assert trigger['configured_shortfall_bytes'] == (9 * GIB if cap == 6 else 0)
    assert ('AUDIO_INTEL_ASR_MEMORY_BUDGET_BYTES' in str(error.value)) == (cap == 6)
    assert ('释放内存' in str(error.value)) == (available < 19)
    assert all(text in str(error.value) for text in ['当前可用', '系统预留', '任务预算', '原始输入已保留'])


def test_preflight_uses_effective_cgroup_capacity_to_the_byte(tmp_path, monkeypatch):
    monkeypatch.setattr(resources.psutil, 'virtual_memory', lambda: types.SimpleNamespace(total=64*GIB, available=48*GIB))
    monkeypatch.setattr('audio_intel.executor_diagnostics.cgroup_memory_directory', lambda: tmp_path)
    monkeypatch.setattr('audio_intel.video_uploads.remaining_bytes', lambda: 0)
    (tmp_path / 'memory.max').write_text(str(20 * GIB), encoding='utf-8')
    current = tmp_path / 'memory.current'
    config = replace(settings, temp_dir=tmp_path, mock_mode=False, asr_memory_budget_bytes=0, asr_work_budget_bytes=GIB)
    request = {'model': 'qwen3-asr-1.7b', 'compute_device': 'cpu'}
    current.write_text(str(3 * GIB), encoding='utf-8')
    budget = resources.Budget.start(config, os.getpid(), tmp_path, tmp_path, request=request)
    assert budget.policy['memory_bytes'] == 15 * GIB
    assert budget.policy['memory_reserve'] == 2 * GIB
    current.write_text(str(3 * GIB + 1), encoding='utf-8')
    with pytest.raises(resources.AsrResourceLimitError, match='1 B'):
        resources.Budget.start(config, os.getpid(), tmp_path, tmp_path, request=request)


def test_cpu_stage_checks_current_headroom_without_double_charging_preprocessing(tmp_path, cpu_host, monkeypatch):
    from asr import pipeline
    host, config = cpu_host
    budget = resources.Budget.start(config, os.getpid(), tmp_path, tmp_path,
                                    request={'model': 'qwen3-asr-1.7b', 'compute_device': 'cpu'})
    host['rss'] += GIB
    host['available'] = 14 * GIB + budget.policy['memory_reserve']
    budget.check_stage('transcribe')
    host['available'] -= GIB  # Another application or TTS used RAM during preprocessing.
    budget.check_stage('align')
    monkeypatch.setattr(pipeline.subprocess, 'Popen', lambda *a, **k: pytest.fail('Model must not start'))
    token = resources.current_budget.set(budget)
    try:
        with pytest.raises(resources.AsrResourceLimitError) as error:
            pipeline.run_stage('transcribe', {'chunks': []}, tmp_path)
        assert error.value.diagnostic['trigger']['system_shortfall_bytes'] == GIB
        assert budget.policy['memory_bytes'] == 15 * GIB
        assert not (tmp_path / 'transcribe-input.json').exists()
    finally:
        resources.current_budget.reset(token)


def test_supervisor_keeps_cpu_audio_cache_evidence_when_memory_pressure_returns(tmp_path, cpu_host):
    host, config = cpu_host
    budget = resources.Budget.start(config, os.getpid(), tmp_path, tmp_path,
                                    request={'compute_device': 'cpu'})
    token = resources.current_budget.set(budget)
    try:
        with AudioStore(tmp_path / 'cache.f32') as store:
            store.append(np.ones(BLOCK, dtype=np.float32))
        budget.check_stage('transcribe')
    finally:
        resources.current_budget.reset(token)
    host['available'] = GIB
    with pytest.raises(resources.AsrResourceLimitError, match='释放内存'):
        budget.check_stage('align')
    supervisor = resources.Budget(budget.policy, source='supervisor')
    supervisor.observe_progress('qwen3_asr_cpu', 0, {'unit': 'model_load', 'current': 0})
    with pytest.raises(resources.AsrResourceLimitError) as error:
        supervisor.check(force=True)
    evidence = error.value.diagnostic
    assert evidence['audio_cache'][0]['peak_cache_bytes'] == BLOCK * 4
    assert evidence['trigger']['resource'] == 'system memory'
    assert evidence['trigger']['available_bytes'] == GIB
    assert evidence['phase'] == 'model_load'


@pytest.mark.parametrize('purpose', [None, 'video_transcription', 'tts_clone_reference', 'voiceprint_import'])
def test_worker_cpu_preflight_precedes_processing_and_preserves_input(tmp_path, cpu_host, monkeypatch, purpose):
    host, config = cpu_host
    host['available'] = 14 * GIB
    config = replace(config, data_dir=tmp_path / 'data', temp_dir=tmp_path / 'tmp',
                     run_dir=tmp_path / 'run', cache_dir=tmp_path / 'cache', log_dir=tmp_path / 'logs')
    for module in (db, worker):
        monkeypatch.setattr(module, 'settings', config)
    db.init_db()
    source = tmp_path / 'original.wav'
    source.write_bytes(b'preserve me')
    request = {'input_path': str(source), 'compute_device': 'cpu', 'model': 'qwen3-asr-1.7b', 'purpose': purpose}
    job_id = db.create_job('asr', 'preflight', request)['id']
    claimed = db.claim_job('asr', 'preflight-worker')
    outcome = worker._run_one_job('asr', job_id, 'preflight-worker', os.getpid(),
                                  lambda _: pytest.fail('Must reject before decoding'))
    assert outcome['state'] == 'resource_limited'
    assert outcome['diagnostic']['phase'] == 'preflight'
    assert db.get_job(job_id)['state'] == 'running'
    assert not (config.jobs_dir / job_id / 'diagnostics').exists()
    monkeypatch.setattr(worker, '_retire_executor', lambda *_: None)
    worker._complete_resource_failure('asr', None, None, claimed, outcome['error_message'], outcome['diagnostic'])
    assert db.get_job(job_id)['error_code'] == 'AsrResourceLimitError'
    assert not (config.temp_dir / job_id).exists()
    assert source.read_bytes() == b'preserve me'
    assert db.retry_job(job_id)['request'] == request
    host['available'] = 24 * GIB
    db.claim_job('asr', 'preflight-worker')
    result = worker._run_one_job('asr', job_id, 'preflight-worker', os.getpid(), lambda _: {'text': 'retry'})
    assert result['state'] == 'succeeded'
    diagnostics = config.jobs_dir / job_id / 'diagnostics'
    assert json.loads((diagnostics / 'attempt-1-resource-budget.json').read_text(encoding='utf-8'))['error'] == outcome['error_message']
    assert json.loads((diagnostics / 'attempt-2-resource-budget.json').read_text(encoding='utf-8'))['error'] is None


def test_budget_preflights_large_allocations_and_bounds_diagnostics(tmp_path, monkeypatch):
    monkeypatch.setattr(resources, 'tree_rss', lambda *args: 100)
    monkeypatch.setattr(resources, 'memory_capacity', lambda: (10 * 1024**3, 10 * 1024**3))
    monkeypatch.setattr('audio_intel.video_uploads.remaining_bytes', lambda: 0)
    budget = resources.Budget(policy(tmp_path))
    budget.check(memory=1024)
    with pytest.raises(resources.AsrResourceLimitError, match='memory growth'):
        budget.check(memory=2 * 1024**3)
    with pytest.raises(resources.AsrResourceLimitError, match='workspace'):
        budget.check(work=2 * 1024**3)
    budget.record(tmp_path / 'job', 3, 'fixture')
    path = tmp_path / 'job/diagnostics/attempt-3-resource-budget.json'
    assert path.stat().st_size < 16384
    assert json.loads(path.read_text(encoding='utf-8'))['error'] == 'fixture'


def test_diagnostic_freezes_trigger_and_separates_load_from_inference(tmp_path, cpu_host):
    host, _ = cpu_host
    budget = resources.Budget(policy(tmp_path), source='supervisor')
    budget.observe_progress('qwen3_asr_cpu', 0, {'unit': 'model_load', 'current': 0})
    budget.check(force=True)
    budget.observe_progress('qwen3_asr_cpu', 0, {'unit': 'model_load', 'current': 1})
    host['rss'] += 1024
    with pytest.raises(resources.AsrResourceLimitError) as error:
        budget.check(force=True)
    budget.observe_progress('writing_exports', None, None)
    diagnostic = error.value.diagnostic
    assert diagnostic['source'] == 'supervisor'
    assert diagnostic['stage'] == 'qwen3_asr_cpu'
    assert diagnostic['phase'] == 'inference'
    assert diagnostic['phase_peak_tree_rss_bytes'] == {'model_load': GIB, 'inference': host['rss']}
    trigger = diagnostic['trigger']
    assert trigger['required_bytes'] == trigger['tree_rss_bytes'] == host['rss']
    assert trigger['available_bytes'] == host['available']
    assert trigger['limit_bytes'] == GIB


def test_supervisor_publishes_only_terminal_sample_after_exit(tmp_path, monkeypatch):
    config = replace(settings, data_dir=tmp_path / 'data', temp_dir=tmp_path / 'tmp')
    monkeypatch.setattr(worker, 'settings', config)
    job = {'id': 'race', 'attempts': 3, 'state': 'running', 'stage': 'qwen3_asr_cpu', 'request': {}}
    directory = config.jobs_dir / job['id']
    report = directory / 'diagnostics/attempt-3-resource-budget.json'
    retired = []
    terminal = []

    def retire(*_):
        assert not report.exists()
        # The old implementation could leave an executor sample during shutdown.
        resources.Budget(policy(tmp_path)).record(directory, 3, 'different executor sample')
        retired.append(True)

    def finish(job_id, state, **fields):
        assert retired and job_id == job['id'] and state == 'failed'
        saved = json.loads(report.read_text(encoding='utf-8'))
        assert saved['error'] == fields['error_message'] == 'supervisor failure'
        assert saved['source'] == 'supervisor' and saved['trigger']['required_bytes'] == 111
        terminal.append(True)

    monkeypatch.setattr(worker, '_retire_executor', retire)
    monkeypatch.setattr(worker, 'get_job', lambda _: job)
    monkeypatch.setattr(worker, 'finish_job', finish)
    diagnostic = resources.Budget(policy(tmp_path), source='supervisor').diagnostic({'required_bytes': 111})
    worker._complete_resource_failure('asr', None, None, job, 'supervisor failure', diagnostic)
    assert terminal


def test_stage_failure_returns_its_own_sample_to_executor(tmp_path, monkeypatch, cpu_host):
    from asr import pipeline, stage
    host, _ = cpu_host
    host['rss'] = GIB // 2
    parent = resources.Budget(policy(tmp_path))

    def enhance(_payload):
        host['rss'] = GIB + 1
        resources.check_resources(memory=1, stage='enhancement')

    def run_in_process(args, **_):
        from contextvars import Context
        monkeypatch.setattr(sys, 'argv', args[2:])
        Context().run(stage.main)
        host['rss'] = GIB // 2
        return types.SimpleNamespace(poll=lambda: 0, returncode=0)

    monkeypatch.setattr(stage, 'enhance', enhance)
    monkeypatch.setattr(pipeline.subprocess, 'Popen', run_in_process)
    token = resources.current_budget.set(parent)
    try:
        with pytest.raises(resources.AsrResourceLimitError) as error:
            pipeline.run_stage('enhance', {}, tmp_path)
        diagnostic = error.value.diagnostic
        assert diagnostic['source'] == 'stage'
        assert diagnostic['stage'] == 'enhancement'
        assert diagnostic['trigger']['tree_rss_bytes'] == GIB + 1
    finally:
        resources.current_budget.reset(token)


def test_small_preflights_reuse_snapshot_without_postponing_refresh(tmp_path, monkeypatch):
    clock = [10.]
    samples = []
    monkeypatch.setattr(resources.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(resources, 'tree_rss', lambda *args: samples.append(1) or 100)
    monkeypatch.setattr(resources, 'memory_capacity', lambda: (10 * 1024**3, 10 * 1024**3))
    monkeypatch.setattr('audio_intel.video_uploads.remaining_bytes', lambda: 0)
    budget = resources.Budget(policy(tmp_path))
    budget.check(memory=1024)
    clock[0] += .2
    budget.check(memory=1024)
    clock[0] += .4
    budget.check(memory=1024)
    assert len(samples) == 2


def test_huge_timestamp_gap_rejected_before_zero_allocation(tmp_path, monkeypatch):
    p = policy(tmp_path)
    p['work_bytes'] = 1024
    budget = resources.Budget(p)
    token = resources.current_budget.set(budget)
    try:
        with AudioStore(tmp_path / 'samples.f32') as store:
            monkeypatch.setattr(np, 'zeros', lambda *a, **k: pytest.fail('Must check before allocating silence'))
            with pytest.raises(resources.AsrResourceLimitError):
                store.silence(16000 * 3600 * 13)
            assert len(store) == 0
    finally:
        resources.current_budget.reset(token)


@pytest.mark.parametrize("cooperative", [True, False])
def test_native_resource_failure_exits_tree_and_next_job_proceeds(tmp_path, monkeypatch, cooperative):
    local = replace(settings, data_dir=tmp_path/'data', temp_dir=tmp_path/'tmp',
                    cache_dir=tmp_path/'cache', log_dir=tmp_path/'logs', run_dir=tmp_path/'run', mock_mode=True)
    monkeypatch.setattr(db, 'settings', local)
    local.ensure_directories(); db.init_db()
    first = db.create_job('asr', 'budget fixture', {'budget_failure': True, 'cooperative': cooperative})
    second = db.create_job('asr', 'next fixture', {})
    script = tmp_path/'supervisor.py'
    script.write_text('''import os,subprocess,sys,time
from audio_intel import worker
from audio_intel.asr_resources import AsrResourceLimitError
def processor(context):
    if context.job['request'].get('budget_failure'):
        context.progress(.32, 'qwen3_asr_cpu', 0, 1, activity={'unit':'model_load','current':0})
        child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(120)'])
        (context.output_dir/'child.pid').write_text(str(child.pid),encoding='utf-8')
        if context.job['request']['cooperative']:
            raise AsrResourceLimitError('fixture allocation exceeds budget')
        memory = bytearray(20 * 1024**2)
        time.sleep(120)
    time.sleep(.2)
    return {'text':'next fixture','duration':1}
worker._processor=lambda kind:processor
if __name__=='__main__':worker.run('asr')
''', encoding='utf-8')
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1]),
           'AUDIO_INTEL_LOAD_ENV':'0','AUDIO_INTEL_WORKER_POLL_SECONDS':'.03',
           'AUDIO_INTEL_ASR_MEMORY_BUDGET_BYTES':str(GIB if cooperative else 4194304)}
    for key, folder in [('DATA','data'),('TEMP','tmp'),('CACHE','cache'),('LOG','logs'),('RUN','run')]:
        env['AUDIO_INTEL_'+key+'_DIR'] = str(tmp_path/folder)
    supervisor = subprocess.Popen([sys.executable,str(script)],env=env)
    try:
        failed=_wait_for_job(first['id'],lambda j:j['state']=='failed',timeout=20)
        assert failed['error_code']=='AsrResourceLimitError'
        directory = local.jobs_dir / first['id']
        report = directory / 'diagnostics/attempt-1-resource-budget.json'
        assert report.stat().st_size <= 16384
        diagnostic = json.loads(report.read_text(encoding='utf-8'))
        assert diagnostic['error'] == failed['error_message'] == (directory / 'error.log').read_text(encoding='utf-8')
        assert diagnostic['stage'] == 'qwen3_asr_cpu' and diagnostic['phase'] == 'model_load'
        assert diagnostic['source'] == ('executor' if cooperative else 'supervisor')
        if not cooperative:
            assert str(diagnostic['trigger']['required_bytes']) in failed['error_message']
        child=int((local.jobs_dir/first['id']/'output/child.pid').read_text(encoding='utf-8'))
        assert not resources.psutil.pid_exists(child) or resources.psutil.Process(child).status()==resources.psutil.STATUS_ZOMBIE
        assert not (local.temp_dir/first['id']).exists()
        done=_wait_for_job(second['id'],lambda j:j['state'] in ('succeeded','failed'),timeout=20)
        assert done['state']=='succeeded' and done['worker_id']==failed['worker_id']
        assert supervisor.poll() is None
    finally:
        _stop_test_supervisor(supervisor)


def test_large_memory_checks_do_not_rescan_fresh_workspace(tmp_path, monkeypatch):
    clock = [10.]
    scans = []
    rss = []
    original = resources.os.scandir
    def scan(path):
        scans.append(path)
        return original(path)
    monkeypatch.setattr(resources.os, 'scandir', scan)
    monkeypatch.setattr(resources.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(resources, 'tree_rss', lambda *args: rss.append(1) or 100)
    monkeypatch.setattr(resources, 'memory_capacity', lambda: (10 * 1024**3, 10 * 1024**3))
    monkeypatch.setattr('audio_intel.video_uploads.remaining_bytes', lambda: 0)
    budget = resources.Budget(policy(tmp_path))
    budget.check(memory=128 * 1024**2)
    initial = len(scans)
    for _ in range(3):
        clock[0] += .1
        budget.check(memory=128 * 1024**2)
    assert len(scans) == initial
    assert len(rss) == 4
    clock[0] += .3
    budget.check(memory=128 * 1024**2)
    assert len(scans) == initial * 2
    budget.check(force=True)
    assert len(scans) == initial * 3
