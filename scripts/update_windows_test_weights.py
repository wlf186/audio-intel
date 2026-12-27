"""Preview or apply per-file medians from three successful Windows full runs."""
from __future__ import annotations

import argparse
from collections import Counter
from io import BytesIO
import json
import math
from pathlib import Path
import re
from statistics import median
import sys
from zipfile import ZipFile

from defusedxml import ElementTree

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts import ci_tests, release_ci
from scripts.release_checks import save

ROOT = ci_tests.ROOT
MAX_REPORT_BYTES = 16 * 1024**2


def junit(xml: bytes, suite: str) -> tuple[dict[str, float], Counter]:
    """Use repository-relative keys, including tests nested in pytest classes."""
    times = Counter()
    counts = Counter()
    for case in ElementTree.fromstring(xml).iter('testcase'):
        name = case.get('classname', '').replace('\\', '/')
        if suite == 'backend':
            # Pytest's xunit2 format omits the file attribute.
            match = re.fullmatch(r'(tests(?:\.\w+)*?\.test_\w+)(?:\.\w+)*', name)
            if not match:
                raise ValueError(f'Unknown pytest module {name}')
            name = match[1].replace('.', '/') + '.py'
        elif not name.endswith('.spec.ts'):
            raise ValueError(f'Unknown Playwright spec {name}')
        duration = float(case.get('time', '0' if case.find('skipped') is not None else 'nan'))
        if (not math.isfinite(duration) or duration < 0 or case.find('failure') is not None
                or case.find('error') is not None):
            raise ValueError(f'Invalid JUnit result for {name}')
        times[name] += duration
        counts[name] += 1
    if not times or not times.total():
        raise ValueError('No test durations')
    return dict(times), counts


def read_report(artifact: dict, suite: str, group: str) -> tuple[dict, dict | None]:
    if artifact['expired'] or artifact['size_in_bytes'] > MAX_REPORT_BYTES:
        raise ValueError('Expired or oversized test report')
    data = release_ci.api_bytes(f"actions/artifacts/{int(artifact['id'])}/zip")
    with ZipFile(BytesIO(data)) as archive:
        if sum(i.file_size for i in archive.infolist()) > MAX_REPORT_BYTES:
            raise ValueError('Expanded report too large')
        times, counts = junit(archive.read(suite + '.xml'), suite)
        if suite == 'browser' and group == 'all' and 'browser-all.json' not in archive.namelist():
            return times, None
        prefix = 'inventory' if suite == 'backend' else 'browser'
        inventory = json.loads(archive.read(f'{prefix}-{group}.json'))
        if inventory['group'] != group or len(inventory['finished']) != counts.total():
            raise ValueError('JUnit and inventory counts differ')
        if suite == 'backend' and Counter(x.split('::')[0] for x in inventory['finished']) != counts:
            raise ValueError('Wrong pytest file counts')
        return times, inventory


def measurements(run_id: int) -> dict:
    run = release_ci.api(f'actions/runs/{run_id}')
    if (run['path'] != '.github/workflows/windows.yml' or run['conclusion'] != 'success'
            or run['run_attempt'] != 1 or run['head_branch'].startswith(('ci/quick/', 'v'))
            or run['head_repository']['full_name'] != run['repository']['full_name']):
        raise ValueError(f'Expected an unretried full Windows run from this repository: {run_id}')
    artifacts = release_ci.pages(f'actions/runs/{run_id}/artifacts', 'artifacts')
    result = {}
    for suite in ('backend', 'browser'):
        groups = {}
        for artifact in artifacts:
            match = re.fullmatch(f'windows-{suite}-(all|a|b)-reports', artifact['name'])
            if match:
                if match[1] in groups:
                    raise ValueError('Duplicate suite report')
                groups[match[1]] = artifact
        # A comparison's control represents the complete suite on one runner.
        selected = ['all'] if 'all' in groups else ['a', 'b']
        if not set(selected) <= groups.keys():
            raise ValueError(f'Missing {suite} reports in {run_id}')
        times, inventories = {}, []
        for group in selected:
            part, inventory = read_report(groups[group], suite, group)
            if times.keys() & part.keys():
                raise ValueError('Test file executed by multiple groups')
            times.update(part)
            if inventory is not None:
                inventories.append(inventory)
        if inventories or selected != ['all'] or suite == 'backend':
            ci_tests.validate(inventories, selected)
        result[suite] = times
    return result


def candidate(old: dict, files: set[str], samples: list[dict]) -> tuple[dict, dict]:
    weights, missing, changes = {}, [], {}
    for name in sorted(files):
        if not all(name in row for row in samples):
            missing.append(name)
            if name in old:
                weights[name] = old[name]
            continue
        seconds = round(median(row[name] for row in samples), 3)
        weights[name] = seconds
        if name in old and abs(seconds-old[name]) >= max(5, old[name]*.5):
            changes[name] = [old[name], seconds]
    groups = ci_tests.partition(files, weights)
    totals = {group: round(sum(weights.get(k, 1.) for k in sorted(names)), 2)
              for group, names in groups.items()}
    return weights, dict(added=sorted(files-old.keys()), removed=sorted(old.keys()-files),
                         insufficient_samples=missing, outliers=changes, group_seconds=totals)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runs', type=int, nargs=3)
    parser.add_argument('--write', action='store_true', help='Save reviewed weights to the tracked JSON files')
    args = parser.parse_args(argv)
    if len(set(args.runs)) != 3:
        parser.error('Need three distinct runs')
    samples = [measurements(run) for run in args.runs]
    backend = ROOT/'scripts/windows_test_seconds.json'
    browser = ROOT/'scripts/browser_test_seconds.json'
    specs = ROOT/'frontend/e2e'
    tests = {p.relative_to(ROOT).as_posix() for p in (ROOT/'tests').rglob('test_*.py')}
    files = {p.relative_to(specs).as_posix() for p in specs.rglob('*.spec.ts')}
    web = json.loads(browser.read_text(encoding='utf-8'))
    weights, pytest_diff = candidate(json.loads(backend.read_text(encoding='utf-8')), tests,
                                     [r['backend'] for r in samples])
    web['windows'], web_diff = candidate(web['windows'], files, [r['browser'] for r in samples])
    print(json.dumps(dict(backend=pytest_diff, browser=web_diff), indent=2))
    if args.write:
        save(backend, weights)
        save(browser, web)


if __name__ == '__main__':
    main()
