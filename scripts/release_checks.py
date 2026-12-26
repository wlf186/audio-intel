"""Local release checks. Only watch --retry-infra can mutate GitHub."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time
from typing import Any
import xml.etree.ElementTree as ET

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import release_ci as ci
from scripts.release_preflight import ROOT, check_candidate, git, isolated_checks, latest_security_audit, risk, version

HISTORY = ROOT / 'logs/releases'


def save(path: Path, record: dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(record, indent=2, ensure_ascii=False) + '\n'
    if path.exists() and path.read_text(encoding='utf-8') == data:
        return
    tmp = path.with_suffix('.tmp')
    try:
        tmp.write_text(data, encoding='utf-8')
        for attempt in range(10):
            try:
                tmp.replace(path)
                break
            except PermissionError:  # Short-lived open readers on Windows.
                if attempt == 9:
                    raise
                time.sleep(.02)
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def journal_lock(folder: Path):
    """Interprocess lock on a stable inode, held only during local journal I/O."""
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / '.journal.lock').open('a+b') as handle:
        if os.name == 'nt':
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield  # Closing the handle releases the lock even on failure.


@contextmanager
def journal(path: Path, record: dict):
    """Refresh before editing so parallel preflight, watch and report preserve each other."""
    with journal_lock(path.parent):
        if path.exists():
            current = json.loads(path.read_text(encoding='utf-8'))
            if (current['sha'], current['version']) != (record['sha'], record['version']):
                raise ValueError('Release journal identity mismatch')
            record.clear()
            record.update(current)
        yield record
        save(path, record)


def check_live() -> None:
    import httpx
    expected = version()
    if os.environ['GITHUB_REF_NAME'] != 'v' + expected or git('rev-parse', 'HEAD') != os.environ['GITHUB_SHA']:
        raise ValueError('Checkout and release identity mismatch')
    with httpx.Client(base_url=os.getenv('AUDIO_INTEL_URL', 'http://127.0.0.1:20810'), trust_env=False) as client:
        for path in ('/api/v1/health', '/api/v1/system', '/openapi.json'):
            payload = client.get(path, timeout=20).raise_for_status().json()
            value = payload['info']['version'] if path == '/openapi.json' else payload['version']
            print(path, value)
            if value != expected:
                raise ValueError('Release version mismatch')


def failed_jobs(run: dict) -> list[dict]:
    return [job for job in run['jobs'] if job['conclusion'] == 'failure'
            and job['name'] not in ('linux', 'windows')]


def notify_failures(record: dict, runs: dict) -> dict:
    """Emit diagnostics as soon as individual jobs fail, before waiting for summaries."""
    notices = {}
    for platform, run in runs.items():
        # A coverage check can fail in the summary itself, with all components green.
        for job in failed_jobs(run) or [j for j in run['jobs'] if j['conclusion'] == 'failure']:
            key = f"{run['id']}/{run['run_attempt']}/{job['id']}"
            previous = record.get('failures', {}).get(key)
            # A job may finish before GitHub exposes its log. Recheck on completion.
            if previous and (previous['kind'] != 'unavailable' or run['status'] != 'completed'):
                continue
            kind = ci.diagnose(job)
            if previous and kind == previous['kind']:
                continue
            notice = dict(platform=platform, sha=run['head_sha'], ref=run['head_branch'],
                          job=job['name'], url=f"{run['html_url']}/job/{job['id']}",
                          steps=[s['name'] for s in job['steps'] if s['conclusion'] == 'failure'],
                          kind=kind, observed=previous['observed'] if previous else time.time())
            notices[key] = notice
            print(json.dumps({'failed_job': key, **notice}), file=sys.stderr, flush=True)
    return notices


def watch(ref: str, sha: str, record: dict, path: Path, retry: bool, event: str) -> None:
    last = None
    runs = {}
    unchanged = 0
    retry_deadline = 0.
    deadline = time.monotonic() + 2 * 3600
    while time.monotonic() < deadline:
        runs = ci.evidence(sha, ref, event, cached=runs)
        state = {}
        for platform, run in runs.items():
            identity = f"{run['id']}/{run['run_attempt']}"
            state[platform] = [identity, run['status'], run['conclusion'], run['html_url'],
                               [(j['name'], j['status'], j['conclusion'],
                                 [s['name'] for s in j['steps'] if s['status'] == 'in_progress' or s['conclusion'] == 'failure'])
                                for j in run['jobs']]]
        if state != last:
            print(json.dumps(state), flush=True)
            notices = notify_failures(record, runs)
            with journal(path, record):
                for platform, run in runs.items():
                    identity = state[platform][0]
                    previous = record['runs'].get(identity)
                    if not previous or previous['status'] != 'completed' or run['status'] == 'completed':
                        record['runs'][identity] = run
                if notices:
                    record.setdefault('failures', {}).update(notices)
            unchanged = 0
            last = state
        else:
            unchanged += 1
        if ci.passed(runs):
            return
        # Never let a fast platform failure truncate evidence from its slower peer.
        if (len(runs) == 2 and all(r['status'] == 'completed' for r in runs.values())
                and time.monotonic() >= retry_deadline):
            failures = [r for r in runs.values() if r['conclusion'] != 'success']
            if not failures:
                raise ValueError('Incomplete successful job evidence')
            run = failures[0]
            failed = failed_jobs(run)
            if (not retry or len(failures) != 1 or run['conclusion'] != 'failure'
                    or len(failed) != 1 or run['run_attempt'] != 1):
                raise ValueError('Inspect failed or superseded run: ' + run['html_url'])
            with journal(path, record):
                if run['id'] in record.get('retries', []):
                    raise ValueError('Retry already requested: ' + run['html_url'])
                if record['failures'][f"{run['id']}/1/{failed[0]['id']}"]['kind'] != 'infrastructure':
                    raise ValueError('Inspect failed run: ' + run['html_url'])
                # Reserve before dispatch so a second watcher cannot duplicate the mutation.
                record.setdefault('retries', []).append(run['id'])
            ci.rerun_infrastructure(failed[0])
            retry_deadline = time.monotonic() + 120  # GitHub can briefly show the old attempt.
        seconds = ci.poll_seconds(runs, unchanged)
        while seconds:
            time.sleep(min(seconds, 60))
            seconds -= min(seconds, 60)
    raise TimeoutError('CI evidence still incomplete')


def verify(sha: str, tag: str | None) -> None:
    if git('status', '--porcelain') or git('rev-parse', 'HEAD') != sha:
        raise ValueError('Expected clean candidate at HEAD')
    for ref in ['main'] + ([tag] if tag else []):
        runs = ci.evidence(sha, ref)
        if not ci.passed(runs):
            raise ValueError(f'{ref} full success evidence missing')
        print(ref, *[r['html_url'] for r in runs.values()])
    if tag:
        if tag != 'v' + version() or not ci.tag_matches(tag, sha):
            raise ValueError('Tag mismatch')
    if ci.api('git/ref/heads/main')['object']['sha'] != sha:
        raise ValueError('Remote main moved')


def file_times(paths: list[Path]) -> dict[str, float]:
    totals = {}
    for path in paths:
        for case in ET.parse(path).iter('testcase'):
            key = case.get('file') or case.get('classname')
            if key:
                totals[key] = totals.get(key, 0.) + float(case.get('time', '0'))
    return {name: round(t, 3) for name, t in totals.items()}


def release_evidence(record: dict) -> tuple[dict, dict]:
    """Older watches can finish after --resume-from copied an incomplete snapshot."""
    runs = dict(record['runs'])
    failures = dict(record.get('failures', {}))
    previous = record.get('previous')
    visited = {record['sha']}
    while previous and previous not in visited:
        if len(previous) != 40 or any(c not in '0123456789abcdef' for c in previous):
            raise ValueError('Invalid previous release journal SHA')
        visited.add(previous)
        path = HISTORY / f'{previous}.json'
        if not path.exists():
            break  # Historical journals already carry snapshots.
        old = json.loads(path.read_text(encoding='utf-8'))
        if old['sha'] != previous or old['version'] != record['version']:
            raise ValueError('Previous release journal identity mismatch')
        for key, run in old['runs'].items():
            if run.get('head_sha') == previous and runs.get(key, {}).get('status') != 'completed':
                runs[key] = run
        failures.update(old.get('failures', {}))
        previous = old.get('previous')
    return runs, failures


def summary(record: dict) -> dict[str, Any]:
    runs, failures = release_evidence(record)
    totals = ci.timing(runs)
    finished = {}
    for attempt in totals['attempts']:
        if attempt['sha'] == record['sha']:
            key = attempt['ref']
            finished[key] = max(finished.get(key, 0), attempt['completed'])
    stages = record.get('stages', {})
    elapsed = {}
    if 'published' in stages and 'deployed' in stages:
        elapsed['publication_to_acceptance'] = stages['deployed'] - stages['published']
    if 'deployment' in record:
        deployment = record['deployment']
        elapsed['deployment'] = ci.epoch(deployment['accepted_at']) - ci.epoch(deployment['recorded_at'])
    if 'tag-check' in stages and 'main' in finished:
        elapsed['main_to_tag_check'] = stages['tag-check'] - finished['main']
    if 'published' in stages and 'v'+record['version'] in finished:
        elapsed['tag_to_publication'] = stages['published'] - finished['v'+record['version']]
    return dict(elapsed_seconds=elapsed, junit_seconds=record.get('junit_seconds', {}),
                route=record.get('selection', {}).get('route', 'unknown'),
                sha=record['sha'], version=record['version'], checks=record.get('preflight'),
                stages=stages, failures=failures,
                incomplete_runs=[key for key, run in runs.items() if run.get('conclusion') is None],
                recovery='previous' in record or any(r['run_attempt'] > 1 or r['conclusion'] == 'failure' for r in runs.values()),
                **totals)


def history(records: list[dict]) -> dict:
    result = {}
    for key, recovery in [('normal', False), ('recovery', True)]:
        values = sorted(r['total_seconds'] for r in records if r['recovery'] == recovery)
        if values:
            result[key] = dict(count=len(values), median=statistics.median(values),
                               p90=values[math.ceil(len(values)*.9)-1])
    return result


def analysis(records: list[dict]) -> dict:
    """Compare like-for-like release history, keeping wall and runner costs distinct."""
    result = {}
    for key in ('total_seconds', 'active_ci_seconds', 'runner_seconds', 'queue_seconds'):
        result[key] = history([dict(total_seconds=r[key], recovery=r['recovery'])
                               for r in records if key in r])
    counts = {}
    for record in records:
        for failure in record.get('failures', {}).values():
            kind = failure['kind']
            counts[kind] = counts.get(kind, 0) + 1
    result['routes'] = {route: history([row for row in records if row.get('route') == route])
                        for route in ('direct', 'quick', 'full')}
    result['failure_counts'] = counts
    return result


def delivery_metrics(record: dict, route: str) -> dict:
    # Only include CI pushes for this candidate, never tag or comparison runs.
    runs = {key: r for key, r in record['runs'].items()
            if r['event'] == 'push' and r['head_sha'] == record['sha']
            and (r['head_branch'] == 'main' or r['head_branch'].startswith('ci/'))}
    totals = ci.timing(runs)
    start = min(ci.epoch(r['created_at']) for r in runs.values())
    end = max(ci.epoch(r['updated_at']) for r in runs.values() if r['head_branch'] == 'main')
    steps = totals.pop('steps')
    for key, label in [('setup', 'Install API runtime and build frontend'),
                       ('backend', 'Backend checks'), ('browser', 'Browser checks')]:
        totals[key + '_runner_seconds'] = sum(t for name, t in steps.items() if name.endswith(' / ' + label))
    recovery = any(r['run_attempt'] > 1 or r['conclusion'] != 'success' for r in runs.values())
    return dict(sha=record['sha'], route=route, completed=end, total_seconds=end-start,
                recovery=recovery, **totals)


def track_delivery(record: dict, route: str) -> None:
    path = HISTORY / 'deliveries.json'
    current = delivery_metrics(record, route)
    with journal_lock(path.parent):
        rows = json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
        recent = [r for r in rows if r['sha'] != current['sha']] + [current]
        recent = sorted(recent, key=lambda r: r['completed'])[-10:]
        if rows != recent:
            save(path, recent)
    stats = {name: history([r for r in recent if r['route'] == name])
             for name in ('direct', 'quick', 'full')}
    print(json.dumps(dict(current=current, last_ten=stats), indent=2))


def resume(record: dict, previous: str) -> None:
    if len(previous) != 40 or any(c not in '0123456789abcdef' for c in previous) or record['sha'] == previous:
        raise ValueError('Expected a different full candidate SHA')
    old = json.loads((HISTORY / f'{previous}.json').read_text(encoding='utf-8'))
    if old['sha'] != previous or old['version'] != record['version'] or 'published' in old['stages']:
        raise ValueError('Expected an unpublished attempt for this version')
    record['started'] = min(record['started'], old['started'])
    record['runs'] = {**old['runs'], **record['runs']}
    record['failures'] = {**old.get('failures', {}), **record.get('failures', {})}
    record['retries'] = sorted(set(old.get('retries', []) + record.get('retries', [])))
    record['previous'] = previous


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    browser_trial = actions.add_parser('compare-browser')
    browser_trial.add_argument('platform', choices=['linux', 'windows'])
    browser_trial.add_argument('run_ids', nargs=2, type=int)
    trial = actions.add_parser('compare')
    trial.add_argument('run_ids', nargs=2, type=int)
    for action in ('mode', 'live', 'risk', 'preflight', 'verify', 'watch', 'report'):
        cmd = actions.add_parser(action)
        if action in ('risk', 'preflight'):
            cmd.add_argument('--base', default='origin/main')
        if action == 'preflight':
            cmd.add_argument('--resume-from')
            cmd.add_argument('--backup', choices=['none', 'database', 'files'], required=True)
        if action == 'verify':
            cmd.add_argument('--tag')
        if action == 'watch':
            cmd.add_argument('--ref', required=True)
            cmd.add_argument('--route', choices=['direct', 'quick', 'full'])
            cmd.add_argument('--event', choices=['push', 'pull_request', 'workflow_dispatch'], default='push')
            cmd.add_argument('--retry-infra', action='store_true')
        if action == 'report':
            cmd.add_argument('--junit', nargs='+', type=Path, help='JUnit files from the same platform and suite')
            cmd.add_argument('--mark', choices=['tag-check', 'published', 'deployed'])
    args = parser.parse_args()
    if args.action == 'compare-browser':
        trials = ci.compare_browser_trials(args.platform, args.run_ids)
        print(json.dumps(trials, indent=2))
        if not all(t['qualified'] for t in trials):
            raise ValueError('Keep the single browser job on ' + args.platform)
        return
    if args.action == 'compare':
        trials = ci.compare_trials(args.run_ids)
        print(json.dumps(trials, indent=2))
        if not all(t['qualified'] for t in trials):
            raise ValueError('Keep the single Windows backend job')
        return
    if args.action == 'mode':
        mode = ci.tag_mode()
        print('CI mode:', mode)
        with open(os.environ['GITHUB_ENV'], 'a', encoding='utf-8') as f:
            f.write(f'CI_TEST_MODE={mode}\n')
        return
    if args.action == 'live':
        check_live()
        return
    sha = git('rev-parse', 'HEAD')
    if args.action == 'verify':
        verify(sha, args.tag)
        return
    if args.action == 'risk':
        print(json.dumps(risk(args.base), indent=2))
        return
    path = HISTORY / f'{sha}.json'
    with journal_lock(HISTORY):
        record = json.loads(path.read_text(encoding='utf-8')) if path.exists() else dict(
            sha=sha, version=version(), started=time.time(), runs={}, stages={})
    if args.action == 'watch':
        if args.route and (args.ref != 'main' or args.event != 'push'):
            raise ValueError('--route requires a main push')
        watch(args.ref, sha, record, path, args.retry_infra, args.event)
        if args.route:
            track_delivery(record, args.route)
    elif args.action == 'preflight':
        check_candidate('v' + version(), args.backup)
        plan = risk(args.base)
        plan['scheduled_audit'] = latest_security_audit()
        print(json.dumps(plan, indent=2), flush=True)
        audit = plan['scheduled_audit']
        if audit['result'] != 'success' or audit['stale'] or audit['sha'] != plan['base_sha']:
            print('::warning::Review the latest dependency audit before pushing the candidate', flush=True)
        with journal(path, record):
            started = time.time()
            if 'selection' not in record:
                record['started'] = started
            if args.resume_from:
                resume(record, args.resume_from)
            record.pop('preflight', None)
            record['stages'].pop('checked', None)
            record.update(selection=plan, backup=args.backup, preflight_started=started)
        subprocess.run([sys.executable, 'scripts/audit_dependencies.py', '--deadlines'], cwd=ROOT, check=True)
        checks = isolated_checks(plan)
        with journal(path, record):
            if record['preflight_started'] != started:
                raise ValueError('Superseded by a newer preflight')
            record['preflight'] = checks
            record['stages']['checked'] = time.time()
    else:
        if args.junit:
            durations = file_times(args.junit)
            with journal(path, record):
                record['junit_seconds'] = durations
        if args.mark:
            marked_at = time.time()
            if args.mark == 'published':
                release = ci.api('releases/latest')
                if (release['tag_name'] != 'v' + record['version'] or release['draft'] or release['prerelease']):
                    raise ValueError('Unexpected latest release')
                verify(sha, release['tag_name'])
                marked_at = ci.epoch(release['published_at'])
            elif args.mark == 'deployed':
                deploy = json.loads((ROOT/'logs/local-deploy.json').read_text(encoding='utf-8'))
                if (deploy['status'] != 'accepted' or deploy.get('dirty') or deploy['target_sha'] != sha
                        or deploy['actual_version'] != version()):
                    raise ValueError('Local acceptance missing')
                marked_at = ci.epoch(deploy['accepted_at'])
            with journal(path, record):
                if args.mark == 'deployed':
                    record['deployment'] = {k: deploy[k] for k in ('recorded_at', 'accepted_at', 'actual_version')}
                record['stages'][args.mark] = marked_at
        with journal_lock(HISTORY):
            if path.exists():
                record = json.loads(path.read_text(encoding='utf-8'))
            report = summary(record)
            if ('preflight' in record and 'published' in record['stages']
                    and record['started'] <= record['stages']['published']):
                report['total_seconds'] = record['stages']['published'] - record['started']
                save(HISTORY/'completed'/path.name, report)
            files = (HISTORY/'completed').glob('*.json')
            records = sorted((json.loads(p.read_text(encoding='utf-8')) for p in files),
                             key=lambda r: r['stages']['published'])[-10:]
        previous = next((r for r in reversed(records) if r['sha'] != sha and r.get('junit_seconds')), {})
        diffs = {key: round(value - previous['junit_seconds'][key], 3)
                 for key, value in report['junit_seconds'].items() if key in previous.get('junit_seconds', {})}
        print(json.dumps(dict(current=report, last_ten=history(records), analysis=analysis(records),
                              junit_delta_seconds=diffs), indent=2))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, TimeoutError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
