from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import replace

import psutil
import pytest

import audio_intel.db as db_module
import audio_intel.worker as worker_module
from audio_intel.config import settings


def _wait_for_job(job_id: str, predicate, timeout: float = 8.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = db_module.get_job(job_id)
        if job is not None and predicate(job):
            return job
        time.sleep(0.03)
    raise AssertionError(f"Timed out waiting for job {job_id}: {db_module.get_job(job_id)}")


def _wait_for_executor_pid(path, predicate=lambda _pid: True, timeout: float = 8.0) -> int:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            pid = int(json.loads(path.read_text())["pid"])
        except (FileNotFoundError, KeyError, TypeError, ValueError, json.JSONDecodeError):
            time.sleep(0.03)
            continue
        if predicate(pid):
            return pid
        time.sleep(0.03)
    raise AssertionError(f"Timed out waiting for executor PID at {path}")


def _wait_for_mock_completion(job_id: str):
    # Native Windows runners can spend over eight seconds synthesizing a mock
    # waveform in a fresh executor. Completion is not a latency contract; keep
    # cancellation, executor-startup and idle/recycle deadlines independent.
    job = _wait_for_job(
        job_id, lambda job: job["state"] in {"succeeded", "failed", "cancelled"},
        timeout=30,
    )
    assert job["state"] == "succeeded", job
    return job


def _stop_test_supervisor(supervisor) -> None:
    # The worker's bounded termination primitive can return survivors; its own
    # shutdown drains them before declaring success. Test teardown must do the
    # same, while retaining a deadline and a strict no-survivors assertion.
    deadline = time.monotonic() + 5
    remaining = worker_module._terminate_process_tree(supervisor.pid)
    while remaining and time.monotonic() < deadline:
        remaining = worker_module._terminate_remaining(remaining)
    assert remaining == [], f"Test supervisor cleanup left processes: {remaining}"
    supervisor.wait(timeout=5)


@pytest.mark.parametrize("outcome", ["succeeded", "failed", "cancelled", "running"])
def test_mock_completion_handles_slow_success_and_terminal_failure(monkeypatch, outcome) -> None:
    clock = [0.0]

    def advance(seconds):
        clock[0] += seconds

    def read_job(_job_id):
        # Emulate the observed 94% writing stage beyond the old eight-second
        # completion window, without slowing the test or changing worker code.
        state = outcome if clock[0] >= 9 or outcome in {"failed", "cancelled"} else "running"
        return {"state": state, "stage": "writing_audio", "progress": .94}

    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", advance)
    monkeypatch.setattr(db_module, "get_job", read_job)
    if outcome == "succeeded":
        assert _wait_for_mock_completion("next")["state"] == "succeeded"
        assert 9 <= clock[0] < 9.1
    elif outcome == "running":
        with pytest.raises(AssertionError, match="Timed out waiting for job next"):
            _wait_for_mock_completion("next")
        assert 30 <= clock[0] < 30.1
    else:
        with pytest.raises(AssertionError, match=outcome):
            _wait_for_mock_completion("next")
        assert clock[0] == 0


@pytest.mark.parametrize("exits", [True, False])
def test_supervisor_teardown_drains_survivors_or_fails(monkeypatch, exits) -> None:
    from unittest.mock import Mock

    supervisor = Mock(pid=123)
    monkeypatch.setattr(worker_module, "_terminate_process_tree", Mock(return_value=[456]))
    drain = Mock(return_value=[] if exits else [456])
    monkeypatch.setattr(worker_module, "_terminate_remaining", drain)
    ticks = iter([0, 1, 6])
    monkeypatch.setattr(time, "monotonic", lambda: next(ticks))
    if exits:
        _stop_test_supervisor(supervisor)
        supervisor.wait.assert_called_once_with(timeout=5)
    else:
        with pytest.raises(AssertionError, match="456"):
            _stop_test_supervisor(supervisor)
        supervisor.wait.assert_not_called()
    drain.assert_called_once_with([456])


def test_process_tree_termination_removes_descendants() -> None:
    parent = subprocess.Popen(
        [
            sys.executable, "-c",
            "import subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']); print(p.pid,flush=True); time.sleep(60)",
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert parent.stdout is not None
    child_pid = int(parent.stdout.readline().strip())

    remaining = worker_module._terminate_process_tree(parent.pid)

    assert remaining == []
    parent.wait(timeout=2)
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and psutil.pid_exists(child_pid):
        time.sleep(0.03)
    assert not psutil.pid_exists(child_pid)


def test_terminal_cuda_oom_requests_executor_recycle(tmp_path, monkeypatch) -> None:
    local = replace(
        settings,
        data_dir=tmp_path / "data",
        temp_dir=tmp_path / "tmp",
        run_dir=tmp_path / "run",
        log_dir=tmp_path / "logs",
        models_dir=tmp_path / "models",
    )
    monkeypatch.setattr(db_module, "settings", local)
    monkeypatch.setattr(worker_module, "settings", local)
    local.ensure_directories()
    db_module.init_db()
    worker_id = "tts-test-worker"
    job = db_module.create_job("tts", "oom", {
        "text": "你好。", "compute_device": "gpu",
    })
    db_module.claim_job("tts", worker_id)

    def fail(_context):
        exc = RuntimeError("CUDA out of memory")
        worker_module.mark_executor_for_recycle(exc, "cuda_oom")
        raise exc

    outcome = worker_module._run_one_job(
        "tts", job["id"], worker_id, os.getpid(), fail,
    )

    assert outcome == {"state": "failed", "recycle_reason": "cuda_oom"}
    assert db_module.get_job(job["id"])["error_code"] == "RuntimeError"
    assert not (local.temp_dir / job["id"]).exists()


@pytest.mark.skipif(os.name == "nt", reason="fork-only integration injection")
def test_supervisor_rebuilds_poisoned_executor_before_next_job(
    tmp_path, monkeypatch,
) -> None:
    local = replace(
        settings,
        data_dir=tmp_path / "data",
        temp_dir=tmp_path / "tmp",
        run_dir=tmp_path / "run",
        log_dir=tmp_path / "logs",
        models_dir=tmp_path / "models",
        worker_poll_seconds=0.03,
        executor_idle_seconds=60,
    )
    monkeypatch.setattr(db_module, "settings", local)
    monkeypatch.setattr(worker_module, "settings", local)
    local.ensure_directories()
    db_module.init_db()
    child_path = local.run_dir / "poison-child.pid"

    def processor(context):
        if context.job["display_name"] == "oom":
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            child_path.write_text(str(child.pid), encoding="utf-8")
            exc = RuntimeError("CUDA out of memory")
            worker_module.mark_executor_for_recycle(exc, "cuda_oom")
            raise exc
        return {"duration": 1.0}

    fork_context = worker_module.multiprocessing.get_context("fork")
    monkeypatch.setattr(worker_module, "_processor", lambda _kind: processor)
    monkeypatch.setattr(worker_module.multiprocessing, "get_context", lambda _method: fork_context)
    supervisor = fork_context.Process(target=worker_module.run, args=("tts",))
    supervisor.start()
    metadata = local.run_dir / "tts-executor.json"
    tracked: set[int] = set()
    try:
        initial_pid = _wait_for_executor_pid(metadata)
        tracked.add(initial_pid)
        first = db_module.create_job("tts", "oom", {"compute_device": "gpu"})
        second = db_module.create_job("tts", "next", {"compute_device": "gpu"})

        _wait_for_job(first["id"], lambda job: job["state"] == "failed")
        completed = _wait_for_job(second["id"], lambda job: job["state"] == "succeeded")
        replacement_pid = _wait_for_executor_pid(metadata, lambda pid: pid != initial_pid)
        tracked.add(replacement_pid)
        child_pid = int(child_path.read_text())

        assert completed["result"]["duration"] == 1.0
        assert not psutil.pid_exists(initial_pid)
        assert not psutil.pid_exists(child_pid)
        assert supervisor.is_alive()
    finally:
        supervisor.terminate()
        supervisor.join(timeout=5)
        if supervisor.is_alive():
            supervisor.kill()
            supervisor.join(timeout=2)
        for pid in tracked:
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and psutil.pid_exists(pid):
                time.sleep(0.03)
            assert not psutil.pid_exists(pid)


def test_supervised_worker_cancels_running_job_and_continues(tmp_path, monkeypatch) -> None:
    local = replace(
        settings,
        data_dir=tmp_path / "data",
        temp_dir=tmp_path / "tmp",
        run_dir=tmp_path / "run",
        log_dir=tmp_path / "logs",
        models_dir=tmp_path / "models",
        mock_mode=True,
        worker_poll_seconds=0.03,
        cancel_grace_seconds=1.0,
    )
    monkeypatch.setattr(db_module, "settings", local)
    db_module.init_db()
    environment = {
        **os.environ,
        "AUDIO_INTEL_DATA_DIR": str(local.data_dir),
        "AUDIO_INTEL_TEMP_DIR": str(local.temp_dir),
        "AUDIO_INTEL_RUN_DIR": str(local.run_dir),
        "AUDIO_INTEL_LOG_DIR": str(local.log_dir),
        "AUDIO_INTEL_MODELS_DIR": str(local.models_dir),
        "AUDIO_INTEL_MOCK_MODE": "1",
        "AUDIO_INTEL_WORKER_POLL_SECONDS": "0.03",
        "AUDIO_INTEL_CANCEL_GRACE_SECONDS": "1",
        "PYTHONPATH": str(settings.root),
    }
    supervisor = subprocess.Popen(
        [sys.executable, "-m", "audio_intel.worker", "tts"],
        cwd=settings.root,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    metadata = local.run_dir / "tts-executor.json"
    try:
        initial_executor_pid = _wait_for_executor_pid(metadata)
        first = db_module.create_job("tts", "blocking", {
            "text": "测" * 3000, "voice_mode": "preset", "speaker": "Vivian",
            "compute_device": "cpu", "response_format": "wav", "language": "Chinese",
        })
        _wait_for_job(
            first["id"],
            lambda job: job["state"] == "running" and job["stage"].startswith("synthesizing_"),
        )
        second = db_module.create_job("tts", "next", {
            "text": "你好。", "voice_mode": "preset", "speaker": "Vivian",
            "compute_device": "cpu", "response_format": "wav", "language": "Chinese",
        })

        assert db_module.get_job(second["id"])["state"] == "queued"
        started = time.monotonic()
        db_module.request_cancel(first["id"])
        cancelled = _wait_for_job(first["id"], lambda job: job["state"] == "cancelled", timeout=3)
        # Queue submission and replacement startup are separate from cancellation.
        # Enqueue before timing so Windows DB I/O cannot inflate cancellation latency.
        assert time.monotonic() - started < 3
        assert cancelled["stage"] == "cancelled"
        assert not psutil.pid_exists(initial_executor_pid)
        assert not (local.temp_dir / first["id"]).exists()

        completed = _wait_for_mock_completion(second["id"])
        assert completed["result"]["duration"] > 0
        assert supervisor.poll() is None
        assert _wait_for_executor_pid(
            metadata, lambda pid: pid != initial_executor_pid,
        ) != initial_executor_pid
    finally:
        supervisor.terminate()
        try:
            supervisor.wait(timeout=5)
        except subprocess.TimeoutExpired:
            supervisor.kill()
            supervisor.wait(timeout=2)


@pytest.mark.parametrize("kind", ["asr", "tts"])
def test_worker_reuses_executor_for_queue_then_recycles_once_when_idle(
    tmp_path, monkeypatch, kind,
) -> None:
    local = replace(
        settings,
        data_dir=tmp_path / "data",
        temp_dir=tmp_path / "tmp",
        run_dir=tmp_path / "run",
        log_dir=tmp_path / "logs",
        models_dir=tmp_path / "models",
        mock_mode=True,
        worker_poll_seconds=0.03,
        executor_idle_seconds=0.6,
    )
    monkeypatch.setattr(db_module, "settings", local)
    db_module.init_db()
    environment = {
        **os.environ,
        "AUDIO_INTEL_DATA_DIR": str(local.data_dir),
        "AUDIO_INTEL_TEMP_DIR": str(local.temp_dir),
        "AUDIO_INTEL_RUN_DIR": str(local.run_dir),
        "AUDIO_INTEL_LOG_DIR": str(local.log_dir),
        "AUDIO_INTEL_MODELS_DIR": str(local.models_dir),
        "AUDIO_INTEL_MOCK_MODE": "1",
        "AUDIO_INTEL_WORKER_POLL_SECONDS": "0.03",
        "AUDIO_INTEL_EXECUTOR_IDLE_SECONDS": "0.6",
        "PYTHONPATH": str(settings.root),
    }
    supervisor = subprocess.Popen(
        [sys.executable, "-m", "audio_intel.worker", kind],
        cwd=settings.root,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    metadata = local.run_dir / f"{kind}-executor.json"
    tracked: set[int] = set()

    def request(label: str, *, long: bool = False) -> dict[str, object]:
        if kind == "tts":
            return {
                "text": (label + "。") * (120 if long else 1),
                "voice_mode": "preset", "speaker": "Vivian", "compute_device": "cpu",
                "response_format": "wav", "language": "Chinese",
            }
        source = tmp_path / f"{label}.wav"
        source.write_bytes(b"mock audio")
        return {
            "input_path": str(source), "model": "qwen3-asr-0.6b", "compute_device": "cpu",
            "language": "Chinese", "diarize": False, "align": False,
            "use_voiceprint_library": False, "export_formats": ["json"],
        }

    try:
        initial_pid = _wait_for_executor_pid(metadata)
        tracked.add(initial_pid)
        first = db_module.create_job(kind, "first", request("第一批", long=True))
        second = db_module.create_job(kind, "second", request("第二批"))

        _wait_for_mock_completion(first["id"])
        _wait_for_mock_completion(second["id"])
        assert _wait_for_executor_pid(metadata) == initial_pid

        replacement_pid = _wait_for_executor_pid(
            metadata, lambda pid: pid != initial_pid, timeout=4,
        )
        tracked.add(replacement_pid)
        assert not psutil.pid_exists(initial_pid)
        time.sleep(0.8)
        assert _wait_for_executor_pid(metadata) == replacement_pid

        third = db_module.create_job(kind, "third", request("回收后继续"))
        _wait_for_mock_completion(third["id"])
        assert supervisor.poll() is None
        assert not (local.temp_dir / first["id"]).exists()
        assert not (local.temp_dir / second["id"]).exists()
        assert not (local.temp_dir / third["id"]).exists()
    finally:
        # Popen.terminate() is a hard kill on Windows: it cannot ask the worker
        # to reap its executor, especially when an earlier assertion failed.
        _stop_test_supervisor(supervisor)
        for pid in tracked:
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and psutil.pid_exists(pid):
                time.sleep(0.03)
            assert not psutil.pid_exists(pid)


@pytest.mark.skipif(os.name == "nt", reason="fork-only integration injection")
def test_document_resource_retry_retains_slot_and_reaps_tree(tmp_path, monkeypatch):
    from audio_intel import document_store
    import tts.document as document
    local=replace(settings,data_dir=tmp_path/'data',temp_dir=tmp_path/'tmp',run_dir=tmp_path/'run',log_dir=tmp_path/'logs',worker_poll_seconds=.03)
    monkeypatch.setattr(db_module,'settings',local)
    monkeypatch.setattr(worker_module,'settings',local)
    local.ensure_directories();db_module.init_db()
    first=db_module.create_job('tts','document',{'purpose':'tts_document'})
    document_store.ensure_sections(first['id'],[{'id':'first','title':'first','start':0,'end':10}])
    second=db_module.create_job('tts','next',{})
    child_path=local.run_dir/'child.pid'
    old_executor=local.run_dir/'old.pid'
    def processor(context):
        if context.job['id']==first['id']:
            if not child_path.exists():
                old_executor.write_text(str(os.getpid()))
                child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])
                child_path.write_text(str(child.pid))
                raise MemoryError('temporary memory shortage')
            assert not psutil.pid_exists(int(child_path.read_text()))
            assert not psutil.pid_exists(int(old_executor.read_text()))
            assert db_module.get_job(second['id'])['state']=='queued'
        return {'duration':1}
    original_delay=document.retry_delay
    monkeypatch.setattr(document,'retry_delay',lambda job,error:.1 if original_delay(job,error) else None)
    fork=worker_module.multiprocessing.get_context('fork')
    monkeypatch.setattr(worker_module,'_processor',lambda kind:processor)
    monkeypatch.setattr(worker_module.multiprocessing,'get_context',lambda method:fork)
    supervisor=fork.Process(target=worker_module.run,args=('tts',));supervisor.start()
    try:
        job=_wait_for_job(first['id'],lambda job:job['state'] in {'succeeded','failed'},timeout=15)
        assert job['state']=='succeeded',job
        assert job['attempts']==1
        assert document_store.sections(first['id'])[0]['retries']==1
        assert _wait_for_job(second['id'],lambda job:job['state']=='succeeded')['result']['duration']==1
    finally:
        supervisor.terminate();supervisor.join(timeout=10)
        if supervisor.is_alive():supervisor.kill();supervisor.join()


@pytest.mark.parametrize("kind", ["asr", "tts"])
def test_idle_heartbeat_coalesces_writes_and_preserves_details(tmp_path, monkeypatch, kind):
    local = replace(settings, data_dir=tmp_path / "data")
    monkeypatch.setattr(db_module, "settings", local)
    db_module.init_db()
    clock = 0
    writes = []

    def save(*args, **kwargs):
        writes.append(clock)
        # Sample the first two writes per executor against SQLite.
        if clock in (0, 15, 3614, 3629):
            db_module.upsert_worker(*args, **kwargs)

    monkeypatch.setattr(worker_module, "upsert_worker", save)
    monkeypatch.setattr(worker_module.time, "monotonic", lambda: clock)
    heartbeat = worker_module._IdleHeartbeat("worker", kind, 42)
    heartbeat.publish(100, recovered_jobs=2)
    revision = db_module.event_revision()
    for clock in range(3601):
        heartbeat.refresh_if_due()
    assert writes == list(range(0, 3601, 15))
    assert db_module.event_revision() == revision

    clock = 3614
    heartbeat.publish(101, recycled_after="resource recovery")
    changed = db_module.event_revision()
    assert changed != revision
    for clock in range(3614, 3630):
        heartbeat.refresh_if_due()
    assert writes[-2:] == [3614, 3629]
    assert db_module.event_revision() == changed
