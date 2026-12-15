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


def api(path: str, *, rerun: bool = False) -> Any:
    env = os.environ.copy()
    if not env.get('GITHUB_ACTIONS') and env.get('GHTK_AUIN'):
        env['GH_TOKEN'] = env['GHTK_AUIN']
    command = ['gh', 'api', ('repos/{owner}/{repo}/' + path).rstrip('/')]
    if rerun:
        command += ['--method', 'POST']
    for attempt in range(3):
        result = subprocess.run(command, env=env, capture_output=True, timeout=30)
        if result.returncode == 0:
            return json.loads(result.stdout or b'{}')
        if rerun or attempt == 2 or not re.search(rb'EOF|timed out|HTTP 5\d\d|connection reset', result.stderr):
            status = re.search(rb'HTTP \d+', result.stderr)
            raise RuntimeError(f'GitHub API {path.split("?")[0]} failed ({status[0].decode() if status else "transport or authorization"})')
        time.sleep(2 ** attempt)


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
        jobs = run['jobs']
        names = {job['name'] for job in jobs}
        if len(names) != len(jobs) or not {platform, 'browser'} <= names:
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
                        'Browser checks' if name == 'browser' else
                        'Require every check to pass' if name == platform else
                        'Audit every locked environment and tool' if name == 'security / audit' else None)
            if required and [s['conclusion'] for s in job['steps'] if s['name'] == required] != ['success']:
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
    if re.search(r'HTTP 403|Resource not accessible|permission denied', message, re.I):
        return 'permissions'
    if re.search(r'AssertionError|Error: expect\(|FAILED tests/|[2-9]\d* failed', message, re.I):
        return 'code-or-test'
    if re.search('ERR_NO_BUFFER_SPACE|runner has lost communication|runner lost communication', message, re.I):
        return 'infrastructure'
    if re.search('dependency|audit|vulnerabilit', message, re.I):
        return 'dependency'
    return 'investigate'


def rerun_infrastructure(job: Record) -> None:
    # No credentials, redirects or unredacted job logs are stored in the journal.
    env = os.environ.copy()
    if env.get('GHTK_AUIN'):
        env['GH_TOKEN'] = env['GHTK_AUIN']
    path = 'actions/jobs/' + str(int(job['id']))
    data = subprocess.run(['gh', 'api', 'repos/{owner}/{repo}/' + path + '/logs'],
                          env=env, timeout=60, capture_output=True)
    if data.returncode or failure_kind(data.stdout.decode(errors='replace')) != 'infrastructure':
        raise RuntimeError('No conclusive infrastructure evidence. Inspect failed steps before retrying.')
    api(path + '/rerun', rerun=True)


def poll_seconds(runs: dict[str, Record], unchanged: int) -> int:
    if len(runs) < 2:
        return 15
    pending = [j for r in runs.values() for j in r['jobs'] if j['status'] != 'completed']
    if not pending or all(j['name'] in ('windows', 'linux') for j in pending):
        return 20
    return 90 if unchanged >= 2 and any(j['status'] == 'in_progress' for j in pending) else 60


def timing(runs: dict[str, Record]) -> Record:
    result = {'runner_seconds': 0, 'queue_seconds': 0, 'steps': {}}
    seen = set()
    for r in runs.values():
        for job in r['jobs']:
            if not job['started_at'] or not job['completed_at']:
                continue
            identity = (r['id'], job['name'], job['started_at'])
            if identity in seen:  # successful jobs carried forward on partial reruns
                continue
            seen.add(identity)
            start = epoch(job['started_at'])
            result['runner_seconds'] += epoch(job['completed_at']) - start
            result['queue_seconds'] += max(0, start - epoch(job['created_at']))
            for s in job['steps']:
                if s.get('started_at') and s.get('completed_at'):
                    label = f"{job['name']} / {s['name']}"
                    result['steps'][label] = result['steps'].get(label, 0) + epoch(s['completed_at']) - epoch(s['started_at'])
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
