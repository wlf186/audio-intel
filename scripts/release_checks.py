"""Local release checks. Only watch --retry-infra can mutate GitHub."""
from __future__ import annotations

import argparse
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
from scripts.release_preflight import ROOT, check_candidate, git, isolated_checks, risk, version

HISTORY = ROOT / 'logs/releases'


def save(path: Path, record: dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(record, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    tmp.replace(path)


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


def watch(ref: str, sha: str, record: dict, path: Path, retry: bool, event: str) -> None:
    last = None
    runs = {}
    unchanged = 0
    deadline = time.monotonic() + 2 * 3600
    while time.monotonic() < deadline:
        runs = ci.evidence(sha, ref, event, cached=runs)
        state = {}
        for platform, run in runs.items():
            identity = f"{run['id']}/{run['run_attempt']}"
            record['runs'][identity] = run
            state[platform] = [identity, run['status'], run['conclusion'], run['html_url'],
                               [(j['name'], j['status'], j['conclusion'],
                                 [s['name'] for s in j['steps'] if s['status'] == 'in_progress' or s['conclusion'] == 'failure'])
                                for j in run['jobs']]]
        if state != last:
            save(path, record)
            print(json.dumps(state), flush=True)
            unchanged = 0
            last = state
        else:
            unchanged += 1
        if ci.passed(runs):
            return
        if len(runs) == 2 and all(r['conclusion'] == 'success' for r in runs.values()):
            raise ValueError('Incomplete successful job evidence')
        for run in runs.values():
            if run['status'] != 'completed' or run['conclusion'] == 'success':
                continue
            failed = [j for j in run['jobs'] if j['conclusion'] == 'failure' and j['name'] not in ('linux', 'windows')]
            if (not retry or run['conclusion'] != 'failure' or len(failed) != 1 or run['run_attempt'] != 1
                    or run['id'] in record.get('retries', [])):
                raise ValueError('Inspect failed or superseded run: ' + run['html_url'])
            ci.rerun_infrastructure(failed[0])
            record.setdefault('retries', []).append(run['id'])
            save(path, record)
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


def summary(record: dict) -> dict[str, Any]:
    runs = record['runs']
    intervals = {}
    for run in runs.values():
        for job in run['jobs']:
            if job['started_at'] and job['completed_at']:
                start, end = ci.epoch(job['started_at']), ci.epoch(job['completed_at'])
                key = run['head_branch']
                a, b = intervals.get(key, (start, end))
                intervals[key] = min(a, ci.epoch(run['created_at'])), max(b, end)
    stages = record.get('stages', {})
    elapsed = {}
    if 'published' in stages and 'deployed' in stages:
        elapsed['publication_to_acceptance'] = stages['deployed'] - stages['published']
    if 'deployment' in record:
        deployment = record['deployment']
        elapsed['deployment'] = ci.epoch(deployment['accepted_at']) - ci.epoch(deployment['recorded_at'])
    if 'tag-check' in stages and 'main' in intervals:
        elapsed['main_to_tag_check'] = stages['tag-check'] - intervals['main'][1]
    if 'published' in stages and 'v'+record['version'] in intervals:
        elapsed['tag_to_publication'] = stages['published'] - intervals['v'+record['version']][1]
    return dict(elapsed_seconds=elapsed, junit_seconds=record.get('junit_seconds', {}),
                sha=record['sha'], version=record['version'], checks=record.get('preflight'),
                stages=record.get('stages', {}), by_ref_seconds={k: b-a for k, (a,b) in intervals.items()},
                recovery='previous' in record or any(r['run_attempt'] > 1 or r['conclusion'] == 'failure' for r in runs.values()),
                **ci.timing(runs))


def history(records: list[dict]) -> dict:
    result = {}
    for key, recovery in [('normal', False), ('recovery', True)]:
        values = sorted(r['total_seconds'] for r in records if r['recovery'] == recovery)
        if values:
            result[key] = dict(count=len(values), median=statistics.median(values),
                               p90=values[math.ceil(len(values)*.9)-1])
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
    record['retries'] = sorted(set(old.get('retries', []) + record.get('retries', [])))
    record['previous'] = previous


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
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
        if 'selection' not in record:
            record['started'] = time.time()
        if args.resume_from:
            resume(record, args.resume_from)
        record.pop('preflight', None)
        record['stages'].pop('checked', None)
        plan = risk(args.base)
        print(json.dumps(plan, indent=2), flush=True)
        record.update(selection=plan, backup=args.backup)
        save(path, record)
        record['preflight'] = isolated_checks(plan)
        record['stages']['checked'] = time.time()
        save(path, record)
    else:
        if args.junit:
            record['junit_seconds'] = file_times(args.junit)
            save(path, record)
        if args.mark:
            if args.mark == 'published':
                release = ci.api('releases/latest')
                if (release['tag_name'] != 'v' + record['version'] or release['draft'] or release['prerelease']):
                    raise ValueError('Unexpected latest release')
                verify(sha, release['tag_name'])
                record['stages']['published'] = ci.epoch(release['published_at'])
            elif args.mark == 'deployed':
                deploy = json.loads((ROOT/'logs/local-deploy.json').read_text(encoding='utf-8'))
                if deploy['status'] != 'accepted' or deploy['target_sha'] != sha or deploy['actual_version'] != version():
                    raise ValueError('Local acceptance missing')
                record['deployment'] = {k: deploy[k] for k in ('recorded_at', 'accepted_at', 'actual_version')}
                record['stages']['deployed'] = ci.epoch(deploy['accepted_at'])
            else:
                record['stages'][args.mark] = time.time()
            save(path, record)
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
        print(json.dumps(dict(current=report, last_ten=history(records), junit_delta_seconds=diffs), indent=2))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, TimeoutError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
