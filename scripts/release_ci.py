"""Read GitHub Actions evidence. Never infer success from an empty result."""
from __future__ import annotations

from datetime import datetime
import json
import os
import re
import subprocess
import time
from urllib.parse import urlencode
from typing import Any

Record = dict[str, Any]


def api_bytes(path: str, *, rerun: bool = False) -> bytes:
    env = os.environ.copy()
    if not env.get('GITHUB_ACTIONS') and env.get('GHTK_AUIN'):
        env['GH_TOKEN'] = env['GHTK_AUIN']
    command = ['gh', 'api', ('repos/{owner}/{repo}/' + path).rstrip('/')]
    if rerun:
        command += ['--method', 'POST']
    for attempt in range(3):
        result = subprocess.run(command, env=env, capture_output=True, timeout=30)
        if result.returncode == 0:
            return result.stdout
        if rerun or attempt == 2 or not re.search(rb'EOF|timed out|HTTP 5\d\d|connection reset', result.stderr):
            status = re.search(rb'HTTP \d+', result.stderr)
            raise RuntimeError(f'GitHub API {path.split("?")[0]} failed ({status[0].decode() if status else "transport or authorization"})')
        time.sleep(2 ** attempt)


def api(path: str, *, rerun: bool = False) -> Any:
    return json.loads(api_bytes(path, rerun=rerun) or b'{}')


def epoch(iso: str) -> float:
    return datetime.fromisoformat(iso.replace('Z', '+00:00')).timestamp()


def pages(path: str, key: str, **query: str) -> list[Record]:
    items = []
    for page in range(1, 11):
        args = urlencode(dict(query, per_page=100, page=page))
        data = api(f'{path}?{args}')
        items.extend(data[key])
        if len(items) == data['total_count']:
            return items
        if len(data[key]) < 100:
            break
    raise ValueError('Incomplete GitHub query')


def evidence(sha: str, ref: str, event: str = 'push', cached: dict | None = None) -> dict[str, Record]:
    if not re.fullmatch('[0-9a-f]{40}', sha):
        raise ValueError('Expected a complete commit SHA')
    repo = os.getenv('GITHUB_REPOSITORY') or api('')['full_name']
    runs = pages('actions/runs', 'workflow_runs', event=event, head_sha=sha)
    result = {}
    for platform in ('linux', 'windows'):
        matches = [r for r in runs if r['path'] == f'.github/workflows/{platform}.yml'
                   and r['event'] == event and r['head_branch'] == ref and r['head_sha'] == sha
                   and r['repository']['full_name'] == repo and r['head_repository']['full_name'] == repo]
        if not matches:
            continue
        run = max(matches, key=lambda r: (r['run_number'], r['run_attempt']))
        previous = (cached or {}).get(platform, {})
        if (previous.get('id') == run['id'] and previous['run_attempt'] == run['run_attempt']
                and previous['conclusion'] == 'success' and run['conclusion'] == 'success'):
            result[platform] = previous
            continue
        jobs = pages(f"actions/runs/{run['id']}/jobs", 'jobs', filter='latest')
        result[platform] = {k: run[k] for k in ('id', 'run_attempt', 'head_sha', 'head_branch', 'event',
                                                'created_at', 'updated_at', 'status', 'conclusion', 'html_url')}
        result[platform]['platform'] = platform
        result[platform]['jobs'] = [{key: job[key] for key in (
            'name', 'id', 'status', 'conclusion', 'created_at', 'started_at', 'completed_at', 'steps'
        )} for job in jobs]
    return result


def passed(runs: dict[str, Record], *, fresh: bool = False) -> bool:
    for platform in ('linux', 'windows'):
        run = runs.get(platform)
        if not run or run['status'] != 'completed' or run['conclusion'] != 'success':
            return False
        if fresh and (run.get('event') != 'push' or run.get('head_branch') != 'main'
                      or not 0 <= time.time() - epoch(run['created_at']) <= 86400):
            return False
        if not platform_passed(platform, run['jobs']):
            return False
    return True


def platform_passed(platform: str, jobs: list[Record]) -> bool:
    names = {job['name'] for job in jobs}
    browser = {name for name in names if name.startswith('browser')}
    if (len(names) != len(jobs) or platform not in names
            or browser not in ({'browser'}, {'browser (a)', 'browser (b)'})):
        return False
    if platform == 'linux' and not {'backend', 'security / audit'} <= names:
        return False
    if platform == 'windows':
        backend = {n for n in names if n.startswith('backend')}
        if backend not in ({'backend'}, {'backend (all)'}, {'backend (a)', 'backend (b)'},
                           {'backend (all)', 'backend (a)', 'backend (b)'}):
            return False
    for job in jobs:
        if job['status'] != 'completed' or job['conclusion'] != 'success':
            return False
        name = job['name']
        required = ('Backend checks' if name.startswith('backend') else
                    'Browser checks' if name in browser else
                    'Require every check to pass' if name == platform else
                    'Audit every locked environment and tool' if name == 'security / audit' else None)
        if required and [s['conclusion'] for s in job['steps'] if s['name'] == required] != ['success']:
            return False
        if name == platform and len(browser) == 2 and not any(
            s['name'] == 'Verify exact browser coverage' and s['conclusion'] == 'success'
            for s in job['steps']
        ):
            return False
        if name == 'windows' and 'backend' not in names and not any(
            s['name'] == 'Verify exact pytest coverage' and s['conclusion'] == 'success' for s in job['steps']
        ):
            return False
    return True


def tag_matches(tag: str, sha: str) -> bool:
    local = subprocess.check_output(
        ['git', 'rev-parse', '--verify', f'refs/tags/{tag}^{{commit}}'], text=True
    ).strip()
    remote = api('git/ref/tags/' + tag)['object']
    if remote['type'] == 'tag':
        remote = api('git/tags/' + remote['sha'])['object']
    return remote['type'] == 'commit' and local == remote['sha'] == sha


def tag_mode() -> str:
    env = os.environ
    if (env.get('GITHUB_EVENT_NAME') != 'push' or env.get('GITHUB_REF_TYPE') != 'tag'
            or not re.fullmatch(r'v\d+\.\d+\.\d+', env.get('GITHUB_REF_NAME', ''))
            or env.get('RELEASE_FORCE_FULL_CI', '').lower() != 'false'):
        return 'full'
    sha = env.get('GITHUB_SHA', '')
    try:
        if (subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip() == sha
                and tag_matches(env['GITHUB_REF_NAME'], sha)
                and api('git/ref/heads/main')['object']['sha'] == sha):
            runs = evidence(sha, 'main')
            if passed(runs, fresh=True):
                print('Reusing full main checks', *[r['html_url'] for r in runs.values()])
                return 'tag'
    except (ValueError, KeyError, TypeError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        print('Cannot confirm main results, using full suite:', type(exc).__name__)
    return 'full'


def failure_kind(message: str) -> str:
    if re.search(r'HTTP 403|Resource not accessible', message, re.I):
        return 'permissions'
    if re.search(r'AssertionError|Error: expect\(|FAILED tests[/\\]|\b(?:[2-9]|\d{2,}) failed', message, re.I):
        return 'code-or-test'
    if re.search(r'permission denied', message, re.I):
        return 'permissions'
    if re.search('ERR_NO_BUFFER_SPACE|runner has lost communication|runner lost communication', message, re.I):
        return 'infrastructure'
    if re.search('dependency|audit|vulnerabilit', message, re.I):
        return 'dependency'
    return 'investigate'


def diagnose(job: Record) -> str:
    """Return only a fixed classification. Never print or save job logs."""
    env = os.environ.copy()
    if env.get('GHTK_AUIN'):
        env['GH_TOKEN'] = env['GHTK_AUIN']
    path = 'actions/jobs/' + str(int(job['id']))
    try:
        data = subprocess.run(['gh', 'api', 'repos/{owner}/{repo}/' + path + '/logs'],
                              env=env, timeout=15, capture_output=True)
    except (OSError, subprocess.TimeoutExpired):
        return 'unavailable'
    return 'unavailable' if data.returncode else failure_kind(data.stdout.decode(errors='replace'))


def rerun_infrastructure(job: Record) -> None:
    if diagnose(job) != 'infrastructure':
        raise RuntimeError('No conclusive infrastructure evidence. Inspect failed steps before retrying.')
    api('actions/jobs/' + str(int(job['id'])) + '/rerun', rerun=True)


def poll_seconds(runs: dict[str, Record], unchanged: int) -> int:
    if len(runs) < 2:
        return 15
    pending = [j for r in runs.values() for j in r['jobs'] if j['status'] != 'completed']
    if not pending or all(j['name'] in ('windows', 'linux') for j in pending):
        return 20
    return 90 if unchanged >= 2 and any(j['status'] == 'in_progress' for j in pending) else 60


def active_seconds(intervals: list[tuple[float, float]]) -> float:
    """Measure wall time once even if CI for multiple SHAs/platforms overlaps."""
    total = end = 0.
    for start, finish in sorted(intervals):
        total += max(0., finish - max(start, end))
        end = max(end, finish)
    return total


def timing(runs: dict[str, Record]) -> Record:
    result = {'runner_seconds': 0, 'queue_seconds': 0, 'steps': {}, 'attempts': []}
    refs, shas = {}, {}
    seen = set()
    for r in sorted(runs.values(), key=lambda r: (r['id'], r['run_attempt'])):
        sha, ref = r.get('head_sha', ''), r['head_branch']
        platform = r.get('platform') or next((j['name'] for j in r['jobs'] if j['name'] in ('linux', 'windows')), None)
        attempt = dict(sha=sha, ref=ref, platform=platform, run_id=r['id'], attempt=r['run_attempt'],
                       conclusion=r['conclusion'], runner_seconds=0., queue_seconds=0.)
        jobs = []
        for job in r['jobs']:
            if not job['started_at'] or not job['completed_at']:
                continue
            # GitHub can assign a fresh job ID and creation time to carried
            # successes. The original execution keeps its name and start time.
            identity = (sha, r['id'], job['name'], job['started_at'])
            if identity in seen or (r['run_attempt'] > 1 and epoch(job['completed_at']) < epoch(job['created_at'])):
                continue
            seen.add(identity)
            jobs.append(job)
            start = epoch(job['started_at'])
            attempt['runner_seconds'] += epoch(job['completed_at']) - start
            attempt['queue_seconds'] += max(0, start - epoch(job['created_at']))
            for s in job['steps']:
                if s.get('started_at') and s.get('completed_at'):
                    label = f"{job['name']} / {s['name']}"
                    result['steps'][label] = result['steps'].get(label, 0) + epoch(s['completed_at']) - epoch(s['started_at'])
        if not jobs:
            continue
        # GitHub keeps created_at from attempt 1 even after a partial rerun.
        start = epoch(r['created_at']) if r['run_attempt'] == 1 else min(epoch(j['created_at']) for j in jobs)
        end = max(epoch(j['completed_at']) for j in jobs)
        components = [j for j in jobs if j['name'] not in ('linux', 'windows')]
        last = max(components or jobs, key=lambda j: epoch(j['completed_at']))
        attempt.update(started=start, completed=end, wall_seconds=end-start, last_job=last['name'])
        result['attempts'].append(attempt)
        result['runner_seconds'] += attempt['runner_seconds']
        result['queue_seconds'] += attempt['queue_seconds']
        refs.setdefault(ref, []).append((start, end))
        shas.setdefault(sha, []).append((start, end))
    result['by_ref_seconds'] = {k: active_seconds(v) for k, v in refs.items()}
    result['by_sha_seconds'] = {k: active_seconds(v) for k, v in shas.items()}
    result['active_ci_seconds'] = active_seconds([v for values in refs.values() for v in values])
    return result


def compare_trials(ids: list[int]) -> list[Record]:
    """Compare both arms from the same hosted run. Include browser and setup time."""
    if len(ids) != 2 or len(set(ids)) != 2:
        raise ValueError('Need two distinct Windows comparison runs')
    sha = None
    results = []
    for run_id in ids:
        run = api(f'actions/runs/{run_id}')
        if (run['event'] != 'workflow_dispatch' or run['path'] != '.github/workflows/windows.yml'
                or run['conclusion'] != 'success' or run['run_attempt'] != 1
                or sha and run['head_sha'] != sha):
            raise ValueError('Require two successful, unretried Windows comparisons on the same SHA')
        sha = run['head_sha']
        jobs = pages(f'actions/runs/{run_id}/jobs', 'jobs', filter='latest')
        names = {j['name']: j for j in jobs}
        expected = {'backend (all)', 'backend (a)', 'backend (b)', 'browser', 'windows'}
        if (set(names) != expected or len(jobs) != len(expected)
                or any(job['conclusion'] != 'success' for job in jobs)
                or not any(s['name'] == 'Verify exact pytest coverage' and s['conclusion'] == 'success'
                           for s in names['windows']['steps'])):
            raise ValueError('Comparison coverage missing')
        finish = {key: epoch(job['completed_at']) - epoch(run['created_at']) for key, job in names.items()}
        full = max(finish['browser'], finish['backend (all)'])
        pair = max(finish['browser'], finish['backend (a)'], finish['backend (b)'])
        runtime = {key: epoch(job['completed_at']) - epoch(job['started_at'])
                   for key, job in names.items() if job.get('started_at')}
        extra = (runtime['backend (a)'] + runtime['backend (b)'] - runtime['backend (all)']
                 if len(runtime) == len(names) else None)
        results.append(dict(sha=sha, run_id=run_id, full_seconds=full, pair_seconds=pair,
                            extra_runner_seconds=extra,
                            saved_seconds=full-pair, qualified=extra is not None and full-pair >= 120))
    return results


def compare_browser_trials(platform: str, ids: list[int]) -> list[Record]:
    """Measure both arms from creation through the last required component."""
    if platform not in ('linux', 'windows') or len(set(ids)) != 2 or len(ids) != 2:
        raise ValueError('Need two distinct browser comparisons on one platform')
    results = []
    identity = None
    previous_end = 0.
    for run_id in ids:
        run = api(f'actions/runs/{run_id}')
        current = (run['head_sha'], run['head_branch'])
        start = epoch(run['created_at'])
        if (run['event'] != 'workflow_dispatch' or run['path'] != f'.github/workflows/{platform}.yml'
                or run['conclusion'] != 'success' or run['run_attempt'] != 1
                or (identity and current != identity) or start < previous_end):
            raise ValueError('Require sequential, successful, unretried trials on the same branch and SHA')
        identity = current
        previous_end = epoch(run['updated_at'])
        jobs = pages(f'actions/runs/{run_id}/jobs', 'jobs', filter='latest')
        pair = {'browser (a)', 'browser (b)'}
        shared = [j for j in jobs if j['name'] not in pair | {'browser'}]
        for arm in [pair, {'browser'}]:
            if not platform_passed(platform, shared + [j for j in jobs if j['name'] in arm]):
                raise ValueError('Missing browser comparison evidence')
        if (any(not j['started_at'] or not j['completed_at'] for j in jobs)
                or any(j['name'].startswith('browser') for j in shared)
                or (platform == 'windows' and sum(j['name'].startswith('backend') for j in shared) > 2)):
            raise ValueError('Unexpected comparison jobs or missing timing')
        finish = {j['name']: epoch(j['completed_at']) - start for j in jobs}
        runtime = {j['name']: epoch(j['completed_at']) - epoch(j['started_at']) for j in jobs}
        common = max(finish[j['name']] for j in shared if j['name'] != platform)
        full = max(common, finish['browser'])
        split = max(common, *(finish[n] for n in pair))
        results.append(dict(platform=platform, sha=current[0], run_id=run_id, full_seconds=full,
                            pair_seconds=split, saved_seconds=full-split, qualified=full-split >= 120,
                            extra_runner_seconds=sum(runtime[n] for n in pair)-runtime['browser']))
    return results
