"""Fault injection is restricted to disposable, loopback-only API instances."""
from collections import deque
import json
import os
from pathlib import Path
import socket
import subprocess
import time

import httpx
import psutil
import pytest

from scripts import api_supervisor as guard

ROOT = Path(__file__).resolve().parents[1]


def wait_for_state(path: Path, status: str) -> dict:
    deadline = time.monotonic() + 15
    last = 'no observation'
    while time.monotonic() < deadline:
        try:
            state = json.loads(path.read_text(encoding='utf-8'))
        except PermissionError as error:
            # Windows can briefly deny a read during atomic state replacement.
            last = str(error)
        else:
            if state['status'] == status:
                return state
            last = str(state)
        time.sleep(.05)
    pytest.fail(f'Expected {status}, got {last}')


def test_wait_for_state_handles_transient_sharing_violation(tmp_path, monkeypatch):
    path = tmp_path / 'api-supervisor.json'
    observations = iter([PermissionError('sharing violation'), 'starting', 'failed'])

    def read_state(self, encoding):
        assert self == path
        value = next(observations)
        if isinstance(value, PermissionError):
            raise value
        return json.dumps({'status': value})

    monkeypatch.setattr(Path, 'read_text', read_state)
    assert wait_for_state(path, 'failed') == {'status': 'failed'}


@pytest.fixture
def instance(tmp_path):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    env = dict(os.environ, AUDIO_INTEL_LOAD_ENV='0', AUDIO_INTEL_HOST='127.0.0.1',
               AUDIO_INTEL_PORT=str(port), AUDIO_INTEL_MOCK_MODE='1', AUDIO_INTEL_API_KEY='',
               AUDIO_INTEL_API_AUTO_RESTART='1', AUDIO_INTEL_PROTOCOL='http')
    for key in ('RUN', 'LOG', 'DATA', 'TEMP', 'CACHE', 'MODELS'):
        env[f'AUDIO_INTEL_{key}_DIR'] = str(tmp_path / key)
    path = tmp_path / 'RUN/api-supervisor.json'

    def command(action, *args):
        program = ROOT / ('service.cmd' if os.name == 'nt' else 'service.sh')
        return subprocess.run([str(program), action, 'api', *args], cwd=ROOT, env=env, capture_output=True,
                              text=True, timeout=40, check=True).stdout

    def wait(status):
        return wait_for_state(path, status)

    try:
        yield command, wait, env, f'http://127.0.0.1:{port}/api/v1'
    finally:
        command('stop')


def test_recover_and_stop_during_backoff(instance, tmp_path):
    command, wait, _, url = instance
    command('start')
    first = wait('healthy')
    assert psutil.Process(first['api']).ppid() == first['supervisor']
    startup = json.loads((tmp_path / 'LOG/api.log').read_text(encoding='utf-8').splitlines()[0])
    assert startup['event'] == 'startup' and startup['pid'] == first['api']
    with httpx.Client(trust_env=False) as client:
        assert client.get(url + '/system?secret=do-not-log').status_code == 200
        assert client.get(url + '/jobs/private-name').status_code == 404
    psutil.Process(first['api']).kill()
    wait('recovering')
    second = wait('healthy')
    assert second['api'] != first['api'] and second['supervisor'] == first['supervisor']
    assert second['restarts'] == 1
    assert httpx.get(url + '/health', trust_env=False).status_code == 200
    report = json.loads(command('diagnostics', '--json'))
    diag = report['latest_diagnostic']
    assert diag['api'] == first['api'] and diag['samples'] and diag['requests']
    if os.name != 'nt':
        assert diag['last_exit']['signal'] == 'SIGKILL'
    logs = (tmp_path / 'LOG/api.log').read_text(encoding='utf-8') + json.dumps(report)
    assert 'private-name' not in logs and 'do-not-log' not in logs
    psutil.Process(second['api']).kill()
    assert wait('recovering')['delay'] == 5
    command('stop')
    assert wait('stopped')['restarts'] == 1
    assert not (tmp_path / 'RUN/api.pid').exists()
    assert not json.loads(command('diagnostics', '--json'))['supervisor_alive']


def test_opt_out_and_unwritable_diagnostics(instance, tmp_path):
    command, wait, env, _ = instance
    env['AUDIO_INTEL_API_AUTO_RESTART'] = '0'
    command('start')
    first = wait('healthy')
    (tmp_path / 'LOG/diagnostics').touch()
    psutil.Process(first['api']).kill()
    assert wait('failed')['restarts'] == 0
    assert not (tmp_path / 'RUN/api.pid').exists()


@pytest.mark.skipif(os.name == 'nt', reason='POSIX orphan process semantics')
def test_supervisor_loss_preserves_single_api(instance):
    command, wait, _, url = instance
    command('start')
    first = wait('healthy')
    owner = psutil.Process(first['supervisor'])
    owner.kill()
    owner.wait(5)
    assert 'supervisor_missing' in command('status')
    command('start')
    assert int(Path(instance[2]['AUDIO_INTEL_RUN_DIR'], 'api.pid').read_text()) == first['api']
    assert httpx.get(url + '/health', trust_env=False).status_code == 200


def test_retry_limit_with_fake_clock(monkeypatch):
    supervisor = guard.Supervisor('test')
    clock = [0.]
    delays = []
    monkeypatch.setattr(guard.signal, 'signal', lambda *_: None)
    monkeypatch.setattr(guard.time, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(guard.time, 'sleep', lambda dt: clock.__setitem__(0, clock[0]+dt))
    monkeypatch.setattr(supervisor, 'requested', lambda: False)
    monkeypatch.setattr(supervisor, 'monitor', lambda: True)
    monkeypatch.setattr(supervisor, 'publish', lambda status, **kw: delays.append(kw.get('delay',status)))
    supervisor.run()
    assert delays == ['starting', 2, 5, 15, 'failed']


@pytest.mark.skipif(os.name == 'nt', reason='POSIX signal numbers')
def test_signal_and_oom_evidence():
    assert guard.exit_details(-9, 0, 1)['possible_oom']
    for code, before, after in [(-9, None, 3), (-9, 3, 3), (-11, 3, 4)]:
        assert not guard.exit_details(code, before, after)['possible_oom']


def test_windows_exit_evidence(monkeypatch):
    monkeypatch.setattr(guard, 'WINDOWS', True)
    assert guard.exit_details(-1073741819, None, None)['windows_status'] == '0xC0000005'
    assert not guard.exit_details(-9, 0, 1)['possible_oom']


def test_retention_and_identity(tmp_path, monkeypatch):
    from dataclasses import replace
    monkeypatch.setattr(guard, 'cfg', replace(guard.cfg, log_dir=tmp_path))
    for n in range(103):
        guard.evidence('exit', dict(api=n), deque())
    assert len(list((tmp_path / 'diagnostics').glob('*.json'))) == 100
    assert guard.identity(dict(api=os.getpid(), api_created=0), 'api') is None


@pytest.mark.skipif(os.name == 'nt', reason='POSIX SIGSTOP fault injection')
def test_unresponsive_api_reports_health_without_replacement(instance):
    command, wait, _, _ = instance
    command('start')
    first = wait('healthy')
    proc = psutil.Process(first['api'])
    proc.suspend()
    try:
        deadline = time.monotonic() + 43
        while time.monotonic() < deadline:
            view = json.loads(command('diagnostics', '--json'))
            if view['status'] == 'unhealthy' and view.get('latest_diagnostic'):
                break
            time.sleep(1)
        assert view['status'] == 'unhealthy'
        assert view['api'] == first['api'] and not view['restarts']
        assert view['latest_diagnostic']['samples']
    finally:
        proc.resume()
    assert wait('healthy')['api'] == first['api']


def test_restart_invalidates_session_and_replays_accepted_job(instance):
    command, wait, env, url = instance
    env['AUDIO_INTEL_API_KEY'] = 'isolated-api-guard-key'
    command('start')
    first = wait('healthy')
    token = {'Authorization': 'Bearer ' + env['AUDIO_INTEL_API_KEY']}
    payload = dict(files={'file': ('sample.wav', b'RIFF-data', 'audio/wav')},
                   headers={**token, 'Idempotency-Key': 'isolated-replay-after-crash'},
                   data={'compute_device': 'cpu'})
    with httpx.Client(trust_env=False, timeout=10) as c:
        assert c.post(url + '/auth/session', headers=token).status_code == 204
        assert c.get(url + '/system').status_code == 200
        original = c.post(url + '/asr/jobs', **payload)
        assert original.status_code == 202
        with c.stream('GET', url + '/events') as stream:
            assert next(stream.iter_lines()) == 'event: snapshot'
            psutil.Process(first['api']).kill()
        wait('recovering')
        wait('healthy')
        assert c.get(url + '/system').status_code == 401
        replay = c.post(url + '/asr/jobs', **payload)
        assert replay.status_code == 200 and replay.json()['id'] == original.json()['id']
        with c.stream('GET', url + '/events', headers=token) as stream:
            lines = stream.iter_lines()
            assert next(lines) == 'event: snapshot'
            assert original.json()['id'] in next(lines)
    assert env['AUDIO_INTEL_API_KEY'] not in command('diagnostics', '--json')


def test_request_log_rotation_and_write_failure(tmp_path, monkeypatch):
    from dataclasses import replace
    from audio_intel import api_diagnostics as diag
    monkeypatch.setattr(diag, 'settings', replace(diag.settings, log_dir=tmp_path))
    monkeypatch.setattr(diag, 'LIMIT', 128)
    log = diag.logger_for('rotation-test')
    try:
        for _ in range(12):
            diag.record(log, event='request')
        assert len(list(tmp_path.glob('rotation-test.log*'))) == 6
        log.handlers[0].close()
        (tmp_path / 'rotation-test.log').unlink()
        (tmp_path / 'rotation-test.log').mkdir()
        diag.record(log, event='request')
    finally:
        log.handlers[0].close()


def test_invalid_supervisor_birth_time_cannot_authorize_stop(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, 'PID', tmp_path / 'api.pid')
    unrelated = psutil.Process()
    guard.write(guard.PID, unrelated.pid)
    stale = dict(status='failed', api=unrelated.pid, api_created=unrelated.create_time()-100)
    monkeypatch.setattr(guard, 'read', lambda: stale)
    monkeypatch.setattr(guard, 'terminate', lambda *args: pytest.fail('wrong process targeted'))
    assert guard.control('stop') == 0
    assert unrelated.is_running()


def test_probe_cadence_and_snapshot_writes(monkeypatch, tmp_path):
    from unittest.mock import Mock

    supervisor = guard.Supervisor('test')
    child = Mock(pid=123)
    child.poll.return_value = None
    proc = Mock()
    proc.children.return_value = []
    clock = 0.
    snapshots = []
    probes = []
    events = []

    def advance(seconds):
        nonlocal clock
        clock += seconds

    def probe():
        probes.append(clock)
        return clock not in (3610, 3630, 3640, 3650)

    def write(path, state):
        if path == guard.STATE:
            if clock in (3960, 3970):
                raise OSError('metadata unavailable')
            snapshots.append((clock, state['status'], state['last_health']))

    monkeypatch.setattr(guard, 'PID', tmp_path / 'api.pid')
    monkeypatch.setattr(guard.time, 'monotonic', lambda: clock)
    monkeypatch.setattr(guard.time, 'sleep', advance)
    monkeypatch.setattr(guard.psutil, 'Process', lambda pid: proc)
    monkeypatch.setattr(supervisor, 'launch', lambda: child)
    monkeypatch.setattr(supervisor, 'requested', lambda: clock > 3990)
    monkeypatch.setattr(guard, 'sample', lambda _: {})
    monkeypatch.setattr(guard, 'probe', probe)
    monkeypatch.setattr(guard, 'write', write)
    monkeypatch.setattr(guard, 'record', lambda _, event, **kw: events.append(event))
    monkeypatch.setattr(guard, 'evidence', lambda *args, **kw: events.append('evidence'))
    assert not supervisor.monitor()
    assert probes == list(range(0, 4000, 10))
    assert snapshots == [
        (0, 'starting', 'pending'),
        *((t, 'healthy', 'ok') for t in range(0, 3601, 300)),
        (3610, 'healthy', 'failed'),
        (3620, 'healthy', 'ok'),
        (3630, 'healthy', 'failed'),
        (3650, 'unhealthy', 'failed'),
        (3660, 'healthy', 'ok'),
        (3980, 'healthy', 'ok'),
    ]
    assert events.count('evidence') == 1
    assert events.count('health_metadata_unavailable') == 1


@pytest.mark.parametrize('action', ['start', 'stop', 'status', 'diagnostics', 'check-foreground'])
def test_windows_busy_supervisor_file_never_looks_stopped(monkeypatch, action):
    from unittest.mock import Mock

    # An inaccessible state must never authorize launching a second API or
    # terminating a process using a stale PID.
    busy = PermissionError(13, 'sharing violation')
    reads = Mock(side_effect=busy)
    sleeps = []
    monkeypatch.setattr(guard, 'WINDOWS', True)
    monkeypatch.setattr(Path, 'read_text', reads)
    monkeypatch.setattr(guard.time, 'sleep', sleeps.append)
    monkeypatch.setattr(guard, 'launch_python', lambda *a, **k: pytest.fail('duplicate supervisor'))
    monkeypatch.setattr(guard, 'terminate', lambda *a: pytest.fail('unexpected termination'))
    with pytest.raises(PermissionError) as error:
        guard.control(action)
    assert error.value is busy
    assert 1 < reads.call_count <= 11
    assert sleeps == [.02] * (reads.call_count - 1)


def test_read_retries_only_windows_state_sharing_errors(monkeypatch, tmp_path):
    from unittest.mock import Mock

    path = tmp_path / 'api-supervisor.json'
    sleeps = []
    monkeypatch.setattr(guard.time, 'sleep', sleeps.append)
    monkeypatch.setattr(guard, 'WINDOWS', False)
    monkeypatch.setattr(Path, 'read_text', Mock(side_effect=PermissionError()))
    with pytest.raises(PermissionError):
        guard.read(path)
    monkeypatch.setattr(guard, 'WINDOWS', True)
    with pytest.raises(PermissionError):
        guard.read(tmp_path / 'diagnostic.json')
    monkeypatch.setattr(Path, 'read_text', Mock(side_effect=OSError('disk error')))
    with pytest.raises(OSError, match='disk error'):
        guard.read(path)
    assert not sleeps
    busy = PermissionError()
    busy.winerror = 32
    monkeypatch.setattr(Path, 'read_text', Mock(side_effect=[busy, busy, '{"status":"healthy"}']))
    assert guard.read(path) == {'status': 'healthy'}
    assert sleeps == [.02, .02]


@pytest.mark.parametrize('persistent', [False, True])
def test_windows_sharing_violation_during_launch(monkeypatch, persistent):
    from unittest.mock import Mock

    process = Mock()
    process.poll.return_value = None
    writes = []
    generation = 'new-generation'
    monkeypatch.setattr(guard.uuid, 'uuid4', lambda: Mock(hex=generation))
    monkeypatch.setattr(guard, 'WINDOWS', True)
    monkeypatch.setattr(guard, 'launch_python', lambda *a, **k: process)
    monkeypatch.setattr(guard, 'write', lambda path, data: writes.append((path, data)))
    monkeypatch.setattr(guard, 'identity', lambda state, key: state.get(key))
    monkeypatch.setattr(guard.time, 'sleep', lambda _: None)
    ready = dict(generation=generation, status='healthy', api=123)
    observations = iter(['{}', PermissionError(13, 'sharing violation'),
                         json.dumps(dict(ready, generation='old')), json.dumps(ready)])

    def read_state(path, encoding):
        assert path == guard.STATE and encoding == 'utf-8'
        value = next(observations)
        if isinstance(value, Exception):
            if persistent:
                monkeypatch.setattr(Path, 'read_text', Mock(side_effect=value))
            raise value
        return value

    monkeypatch.setattr(Path, 'read_text', read_state)
    if persistent:
        with pytest.raises(PermissionError):
            guard.control('start')
        assert writes == [(guard.STOP, {'generation': generation})]
        process.wait.assert_called_once_with(timeout=22)
    else:
        assert guard.control('start') == 0
        assert next(observations, None) is None
        assert not writes
        process.wait.assert_not_called()
