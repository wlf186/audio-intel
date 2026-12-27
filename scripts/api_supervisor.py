"""Single-owner background API supervision. Foreground run remains platform-managed."""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
import http.client
import re
import json
import os
from pathlib import Path
import signal
import socket
import sqlite3
import ssl
import subprocess
import sys
import time
import uuid

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from audio_intel import __version__
from audio_intel.api_diagnostics import LIMIT, logger_for, recent_requests, record, timestamp
from audio_intel.config import settings as cfg
from audio_intel.executor_diagnostics import oom_kills
from audio_intel.gpu import _try_lock
from scripts.service_process import _alive

STATE = cfg.run_dir / 'api-supervisor.json'
PID = cfg.run_dir / 'api.pid'
STOP = cfg.run_dir / 'api-supervisor.stop'
LOG = logger_for('api-supervisor')
BACKOFF = (2, 5, 15)
WINDOW = 600
HEALTH_SNAPSHOT_SECONDS = 300
WINDOWS = os.name == 'nt'
DETACH = dict(creationflags=subprocess.CREATE_NO_WINDOW) if WINDOWS else dict(start_new_session=True)


def launch_python(args: list[str], *, env: dict[str, str] | None = None, **streams) -> subprocess.Popen:
    # Match multiprocessing on Windows. A venv redirector would give us the
    # launcher's PID instead of the process serving requests and writing logs.
    executable = sys.executable
    if WINDOWS and sys.prefix != sys.base_prefix:
        executable = sys._base_executable
        env = dict(os.environ if env is None else env, __PYVENV_LAUNCHER__=sys.executable)
    return subprocess.Popen([executable, *args], cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                            **streams, **DETACH)


def read(path: Path = STATE) -> dict:
    # The Windows CRT can surface a sharing violation during replace() as
    # EACCES without winerror. An unreadable state must never mean "no owner".
    retries = 10 if WINDOWS and path.name == STATE.name else 0
    while True:
        try:
            obj = json.loads(path.read_text(encoding='utf-8'))
            return obj if isinstance(obj, dict) else {}
        except (FileNotFoundError, ValueError):
            return {}
        except PermissionError as exc:
            if not retries or getattr(exc, 'winerror', None) not in (None, 5, 32, 33):
                raise
            retries -= 1
            time.sleep(.02)


def tracked_pid() -> int | None:
    try:
        value = PID.read_text(encoding='ascii').strip()
        return int(value) if value.isdecimal() else None
    except (FileNotFoundError, UnicodeError):
        return None


def write(path: Path, value: object) -> None:
    temp = path.with_suffix('.' + uuid.uuid4().hex + '.tmp')
    try:
        temp.write_text(json.dumps(value) + '\n', encoding='utf-8')
        for attempt in range(10):
            try:
                temp.replace(path)
                return
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(.02)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def lock(name: str):
    with (cfg.run_dir / f'api-{name}.lock').open('a+b') as handle:
        if not _try_lock(handle):
            raise RuntimeError(f'API {name} already active')
        yield


def identity(state: dict, key: str) -> psutil.Process | None:
    try:
        p = psutil.Process(state[key])
        if abs(p.create_time() - state[key + '_created']) >= .01 or p.status() == psutil.STATUS_ZOMBIE:
            return None
        if Path(p.cwd()).resolve() != ROOT:
            return None
        cmd = p.cmdline()
        if key == 'supervisor':
            return p if cmd[1:4] == [str(Path(__file__).resolve()), 'serve', state['generation']] else None
        return p if cmd[1:4] == ['-m', 'uvicorn', 'audio_intel.api:app'] else None
    except (KeyError, TypeError, ValueError, psutil.NoSuchProcess):
        return None


def probe() -> bool:
    host = {'0.0.0.0': '127.0.0.1', '::': '::1', '[::]': '::1'}.get(cfg.host, cfg.host)
    if cfg.protocol == 'https':
        conn = http.client.HTTPSConnection(host, cfg.port, timeout=.75, context=ssl._create_unverified_context())
    else:
        conn = http.client.HTTPConnection(host, cfg.port, timeout=.75)
    try:
        conn.request('GET', '/api/v1/health')
        res = conn.getresponse()
        return res.status == 200 and json.loads(res.read(4096)).get('status') == 'ok'
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return False
    finally:
        conn.close()


def sample(p: psutil.Process) -> dict:
    row = dict(time=timestamp())
    try:
        row.update(rss=p.memory_info().rss, cpu_percent=p.cpu_percent(), threads=p.num_threads(),
                   handles=p.num_handles() if WINDOWS else p.num_fds(),
                   available=psutil.virtual_memory().available, swap_used=psutil.swap_memory().used,
                   disk_free=psutil.disk_usage(str(cfg.data_dir)).free)
        row['connections'] = sum(c.status == 'ESTABLISHED' for c in p.net_connections('tcp'))
    except (psutil.Error, OSError):
        pass
    try:
        db = sqlite3.connect(cfg.database_path.as_uri() + '?mode=ro', uri=True, timeout=.05)
        try:
            row['jobs'] = db.execute("SELECT kind,stage_code,count(*) FROM jobs WHERE state IN "
                                     "('queued','running') GROUP BY kind,stage_code LIMIT 8").fetchall()
        finally:
            db.close()
    except (ValueError, sqlite3.Error):
        pass
    return row


def evidence(kind: str, state: dict, samples: deque, **details) -> None:
    try:
        directory = cfg.log_dir / 'diagnostics'
        directory.mkdir(exist_ok=True)
        now = time.time()
        path = directory / f"api-{kind}-{time.time_ns()}-{state['api']}.json"
        data = dict(state, time=timestamp(), version=__version__, **details)
        data['requests'] = recent_requests(cfg.log_dir / 'api.log', state['api'])
        data['samples'] = list(samples)
        if len(json.dumps(data)) > 1024**2:
            data['samples'] = []
        if len(json.dumps(data)) < 1024**2:
            write(path, data)
        files = sorted([*directory.glob('api-exit-*.json'), *directory.glob('api-health-*.json')],
                       key=lambda x: x.stat().st_mtime, reverse=True)
        for i, item in enumerate(files):
            if i >= 100 or now - item.stat().st_mtime > 30 * 86400:
                item.unlink(missing_ok=True)
    except Exception as exc:
        record(LOG, event='diagnostic_error', error=type(exc).__name__)


def terminate(targets: list[psutil.Process], grace: float = 1) -> bool:
    for p in _alive(targets):
        try:
            p.terminate()
        except psutil.NoSuchProcess:
            pass
    _, left = psutil.wait_procs(targets, timeout=grace)
    for p in _alive(left):
        try:
            p.kill()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(left, timeout=2)
    return not _alive(targets)


def exit_details(code: int, before: int | None, after: int | None) -> dict:
    sig = None
    if not WINDOWS and code < 0:
        try:
            sig = signal.Signals(-code).name
        except ValueError:
            pass
    return dict(exit_code=code, signal=sig, windows_status=f'0x{code & 0xffffffff:08X}' if WINDOWS else None,
                oom_before=before, oom_after=after,
                possible_oom=bool(sig == 'SIGKILL' and before is not None and after is not None and after > before))


class Supervisor:
    def __init__(self, generation: str):
        self.state = dict(generation=generation, version=__version__, profile=cfg.deployment_profile,
                          supervisor=os.getpid(), supervisor_created=psutil.Process().create_time(),
                          restarts=0, auto_restart=os.getenv('AUDIO_INTEL_API_AUTO_RESTART', '1') != '0')
        self.stopping = False
        self.ready_once = False
        self.down_since = None
        self.saved_health = None
        self.next_snapshot = 0.
        self.snapshot_failed = False

    def _save_state(self) -> None:
        write(STATE, self.state)
        self.saved_health = self.state.get('last_health')
        self.next_snapshot = time.monotonic() + HEALTH_SNAPSHOT_SECONDS
        self.snapshot_failed = False

    def _refresh_health(self) -> None:
        # A lifecycle publication on this probe already saved the latest result.
        if (not self.snapshot_failed and self.saved_health == self.state['last_health']
                and time.monotonic() < self.next_snapshot):
            return
        try:
            self._save_state()
        except OSError:
            if not self.snapshot_failed:
                record(LOG, event='health_metadata_unavailable')
            self.snapshot_failed = True

    def publish(self, status: str, **fields) -> None:
        self.state.update(status=status, **fields)
        self._save_state()
        record(LOG, event=status, **fields)

    def stop(self, *_):
        self.stopping = True

    def requested(self) -> bool:
        return self.stopping or read(STOP).get('generation') == self.state['generation']

    def launch(self) -> subprocess.Popen:
        # Detect occupied ports before Uvicorn imports the app and runs startup recovery.
        with socket.socket(socket.AF_INET6 if ':' in cfg.host else socket.AF_INET) as sock:
            if not WINDOWS:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((cfg.host, cfg.port))
        cmd = ['-m', 'uvicorn', 'audio_intel.api:app', '--host', cfg.host,
               '--port', str(cfg.port), '--no-access-log', '--workers', '1']
        if cfg.protocol == 'https':
            cmd.extend(['--ssl-certfile', str(cfg.tls_cert_file), '--ssl-keyfile', str(cfg.tls_key_file)])
        elif cfg.protocol != 'http':
            raise ValueError('Invalid protocol')
        env = dict(os.environ, AUDIO_INTEL_SUPERVISED_API='1', PYTHONFAULTHANDLER='1')
        native = cfg.log_dir / 'api-native.log'
        try:
            if native.exists() and native.stat().st_size >= LIMIT:
                logger_for('api-native').handlers[0].doRollover()
            stream = native.open('ab')
        except OSError:
            stream = open(os.devnull, 'ab')
        with stream as output:
            return launch_python(cmd, env=env, stdout=output, stderr=subprocess.STDOUT)

    def monitor(self) -> bool:
        before = oom_kills()
        started = time.monotonic()
        child = self.launch()
        descendants = set()
        samples = deque(maxlen=120)
        ready = False
        failures = peak = 0
        next_sample = next_probe = 0.
        try:
            proc = psutil.Process(child.pid)
            self.publish('starting', api=child.pid, api_created=proc.create_time(), started=timestamp(),
                         last_health='pending', last_health_at=None)
            write(PID, child.pid)
            while child.poll() is None:
                now = time.monotonic()
                try:
                    descendants.update(proc.children(recursive=True))
                    descendants = set(_alive(list(descendants)))
                except psutil.NoSuchProcess:
                    break
                except psutil.AccessDenied:
                    pass
                if self.requested() or (not ready and now - started >= 20):
                    break
                if now >= next_sample:
                    try:
                        row = sample(proc)
                    except Exception as exc:
                        row = dict(time=timestamp(), sample_error=type(exc).__name__)
                    samples.append(row)
                    peak = max(peak, row.get('rss', 0))
                    next_sample = now + 5
                if now >= next_probe:
                    passed = probe() and child.poll() is None
                    self.state.update(last_health='ok' if passed else 'failed', last_health_at=timestamp())
                    if passed:
                        if not ready or failures >= 3:
                            outage = None if self.down_since is None else round(time.monotonic() - self.down_since, 3)
                            self.publish('healthy', recovered_seconds=outage, ready_at=timestamp())
                            self.down_since = None
                        self.ready_once = ready = True
                        failures = 0
                    elif ready:
                        failures += 1
                        if failures == 3:
                            self.publish('unhealthy', unhealthy_at=timestamp())
                            evidence('health', self.state, samples, peak_rss=peak)
                    if ready:
                        self._refresh_health()
                    next_probe = now + (10 if ready else .2)
                time.sleep(.25 if ready else .1)
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=15 if ready else 1)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=2)
            clean = terminate(list(descendants))
            if self.requested():
                record(LOG, event='controlled_exit', child=child.pid, requested=True, exit_code=child.returncode)
            if not clean:
                record(LOG, event='incomplete_cleanup', child=child.pid)
            PID.unlink(missing_ok=True)
        if not clean:
            self.publish('cleanup_failed', remaining=[p.pid for p in _alive(list(descendants))])
        if self.requested():
            return False
        self.down_since = self.down_since or time.monotonic()
        info = exit_details(child.returncode, before, oom_kills())
        self.publish('exited', last_exit=dict(time=timestamp(), pid=child.pid, requested=False,
                                             uptime=round(time.monotonic()-started, 3), **info))
        evidence('exit', self.state, samples, peak_rss=peak)
        return clean and self.ready_once and self.state['auto_restart']

    def run(self) -> None:
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        retries = deque()
        self.publish('starting', version=__version__, profile=cfg.deployment_profile)
        while not self.requested():
            try:
                if not self.monitor():
                    break
            except OSError as exc:
                self.publish('launch_error', error=type(exc).__name__, errno=exc.errno)
                break
            now = time.monotonic()
            while retries and now - retries[0] >= WINDOW:
                retries.popleft()
            if len(retries) >= len(BACKOFF):
                break
            until = now + BACKOFF[len(retries)]
            self.publish('recovering', delay=BACKOFF[len(retries)])
            while time.monotonic() < until and not self.requested():
                time.sleep(.1)
            retries.append(time.monotonic())
            if not self.requested():
                self.state['restarts'] += 1
        stopped = self.requested()
        self.publish('stopped' if stopped else 'failed', ended=timestamp(),
                     retry_limit_reached=not stopped and len(retries) >= len(BACKOFF))


def control(action: str) -> int:
    state = read()
    owner = identity(state, 'supervisor')
    api = identity(state, 'api')
    if action == 'check-foreground':
        return int(owner is not None or api is not None)
    if action in ('status', 'diagnostics'):
        view = dict(state, supervisor_alive=bool(owner), api_alive=bool(api))
        if not owner and (api or PID.exists() or state.get('status') not in ('failed', 'stopped')):
            view['status'] = 'supervisor_missing' if PID.exists() or state else 'stopped'
        if action == 'diagnostics':
            files = [f for f in (cfg.log_dir / 'diagnostics').glob('api-*.json')
                     if not f.is_symlink() and re.fullmatch(r'api-(exit|health)-[0-9]+-[0-9]+\.json', f.name)]
            if files:
                view['latest_diagnostic'] = read(max(files, key=lambda p: p.stat().st_mtime))
        if '--json' in sys.argv or action == 'diagnostics':
            print(json.dumps(view, indent=None if '--json' in sys.argv else 2))
        else:
            print('  API supervisor:', view['status'], '| restarts:', view.get('restarts', 0),
                  '| last unexpected exit:', view.get('last_exit', 'none'))
        return 0
    if action == 'stop':
        if owner:
            write(STOP, dict(generation=state['generation']))
            try:
                owner.wait(timeout=22)
            except psutil.TimeoutExpired:
                raise RuntimeError('Supervisor stop timed out')
            state = read()
            api = identity(state, 'api')
        if api and not terminate([*api.children(recursive=True), api], 15):
            raise RuntimeError('API cleanup incomplete')
        if any(psutil.pid_exists(pid) for pid in state.get('remaining', [])):
            raise RuntimeError('API descendants still running')
        if tracked_pid() and tracked_pid() != state.get('api') and state.get('status') != 'stopped':
            raise RuntimeError('API PID does not match supervisor metadata')
        if tracked_pid() and state.get('api') == tracked_pid():
            PID.unlink(missing_ok=True)
        return 0
    if any(psutil.pid_exists(pid) for pid in state.get('remaining', [])):
        raise RuntimeError('API descendants still running')
    if owner or api:
        raise RuntimeError('API already managed or recovering')
    generation = uuid.uuid4().hex
    process = launch_python([str(Path(__file__).resolve()), 'serve', generation],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        return wait_for_start(process, generation)
    except Exception:
        # The child may be healthy even though the controller couldn't
        # observe it. Stop only this launch while still holding the lock.
        if process.poll() is None:
            write(STOP, dict(generation=generation))
            process.wait(timeout=22)
        raise


def wait_for_start(process: subprocess.Popen, generation: str) -> int:
    deadline = time.monotonic() + 24
    state = {}
    while process.poll() is None and time.monotonic() < deadline:
        state = read()
        if (state.get('generation') == generation and state.get('status') == 'healthy'
                and identity(state, 'api') is not None):
            print(f"started api (pid {state['api']})")
            return 0
        time.sleep(.1)
    if process.poll() is None:
        if state.get('generation') == generation and state.get('status') == 'healthy':
            try:
                candidate = psutil.Process(state['api'])
                record(LOG, event='startup_identity_mismatch',
                       created_matches=abs(candidate.create_time() - state['api_created']) < .01,
                       cwd_matches=Path(candidate.cwd()).resolve() == ROOT,
                       command_matches=candidate.cmdline()[1:4] == ['-m', 'uvicorn', 'audio_intel.api:app'])
            except (psutil.Error, OSError, KeyError, ValueError, TypeError):
                pass
    raise RuntimeError('See api-supervisor.log and api-native.log')


if __name__ == '__main__':
    try:
        action = sys.argv[1]
        if action == 'serve':
            with lock('owner'):
                Supervisor(sys.argv[2]).run()
        elif action in ('start', 'stop'):
            with lock('control'):
                sys.exit(control(action))
        else:
            sys.exit(control(action))
    except Exception as exc:
        record(LOG, event='control_error', error=type(exc).__name__)
        sys.exit(f'API supervision error: {exc}')
