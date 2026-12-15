"""Run a full suite, a tag smoke suite, or an isolated Windows pytest shard."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ''):
    sys.path.insert(0, str(ROOT))

from scripts import ci_selection

REPORTS = ROOT / 'logs/ci'


def partition(files: set[str], weights: dict[str, float]) -> dict[str, set[str]]:
    buckets: dict[str, set[str]] = {'a': set(), 'b': set()}
    totals = dict.fromkeys(buckets, 0.)
    for name in sorted(files, key=lambda key: (-weights.get(key, 1.), key)):
        group = min(totals, key=totals.get)
        buckets[group].add(name)
        totals[group] += weights.get(name, 1.)
    return buckets


def selected_weights(weights: dict[str, float], targets: list[str]) -> dict[str, float]:
    # Full-file timings include expensive stress cases that quick CI may not run.
    partial = Counter(name.split('::')[0] for name in targets if '::' in name)
    return {**weights, **{path: float(count) for path, count in partial.items() if path not in targets}}


class Inventory:
    def __init__(self, group: str):
        self.group = group
        self.collected: list[str] = []
        self.selected: list[str] = []
        self.finished: list[str] = []
        self.skipped: list[str] = []

    def pytest_collection_modifyitems(self, config: Any, items: list[Any]) -> None:
        self.collected = sorted(item.nodeid for item in items)
        if self.group != 'all':
            weights = json.loads((ROOT/'scripts/windows_test_seconds.json').read_text(encoding='utf-8'))
            weights = selected_weights(weights, config.args)
            files = {item.nodeid.split('::')[0] for item in items}
            keep = partition(files, weights)[self.group]
            removed = [item for item in items if item.nodeid.split('::')[0] not in keep]
            items[:] = [item for item in items if item.nodeid.split('::')[0] in keep]
            config.hook.pytest_deselected(items=removed)
        self.selected = sorted(item.nodeid for item in items)

    def pytest_runtest_logreport(self, report: Any) -> None:
        if report.when == 'call' or (report.when == 'setup' and report.skipped):
            self.finished.append(report.nodeid)
            if report.skipped:
                self.skipped.append(report.nodeid)


def validate(reports: list[dict], expected: list[str]) -> None:
    by_group = {entry['group']: entry for entry in reports}
    if len(reports) != len(expected) or set(by_group) != set(expected):
        raise ValueError('Missing or duplicate backend report')
    suite = reports[0]['collected']
    if not suite or len(set(suite)) != len(suite):
        raise ValueError('Missing or duplicate test identity')
    for item in reports:
        if (item['collected'] != suite or not item['selected']
                or Counter(item['selected']) != Counter(item['finished'])):
            raise ValueError('Incomplete pytest execution')
        if item['group'] == 'all' and item['selected'] != suite:
            raise ValueError('Incomplete control')
    if 'a' in expected:
        a, b = by_group['a'], by_group['b']
        if Counter(a['finished'] + b['finished']) != Counter(suite):
            raise ValueError('Shard coverage differs from collection')
        if 'all' in expected and Counter(a['skipped'] + b['skipped']) != Counter(by_group['all']['skipped']):
            raise ValueError('Shards changed skip identities')


def groups(mode: str) -> list[str]:
    return {'trial': ['all', 'a', 'b'], '2': ['a', 'b']}.get(mode, ['all'])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['backend', 'browser', 'merge', 'route'])
    parser.add_argument('--base', default='refs/remotes/origin/main')
    parser.add_argument('--group', choices=['all', 'a', 'b'], default='all')
    parser.add_argument('--mode', default='1')
    args = parser.parse_args()
    if args.action == 'route':
        if ci_selection.git('status', '--porcelain'):
            raise ValueError('Commit the candidate before checking its route')
        print(json.dumps(ci_selection.candidate(args.base), indent=2))
        return
    if args.action == 'merge':
        reports = [json.loads(p.read_text(encoding='utf-8')) for p in REPORTS.rglob('inventory-*.json')]
        validate(reports, groups(args.mode))
        print('Verified', len(reports[0]['collected']), 'pytest identities')
        return
    smoke = os.getenv('CI_TEST_MODE') == 'tag' and os.getenv('GITHUB_REF_TYPE') == 'tag' and os.getenv('GITHUB_EVENT_NAME') == 'push'
    os.chdir(ROOT)
    quick = ci_selection.quick()
    REPORTS.mkdir(parents=True, exist_ok=True)
    if args.action == 'browser':
        if quick:
            # Avoid cmd.exe interpreting regex metacharacters in corepack.cmd.
            command = ['node', 'node_modules/@playwright/test/cli.js', 'test',
                       '--grep', ci_selection.browser_filter(quick['browser'])]
            subprocess.run(command, cwd=ROOT/'frontend', check=True)
            ci_selection.check_browser_report(REPORTS/'browser.xml', quick['browser'])
            return
        command = [shutil.which('corepack') or 'corepack', 'pnpm@10.34.5', '--dir', 'frontend', 'test:e2e']
        if smoke:
            command += ['--grep', '@release-smoke']
        raise SystemExit(subprocess.call(command))
    import pytest
    options = ['-q', '--durations=20', '--junitxml=logs/ci/backend.xml']
    if smoke:
        options.extend(['tests/test_version.py', 'tests/test_api_docs.py', 'tests/test_ci_workflows.py'])
    elif quick:
        options.extend(quick['backend'])
    inventory = Inventory(args.group)
    result = pytest.main(options, plugins=[inventory])
    (REPORTS / f'inventory-{args.group}.json').write_text(json.dumps(vars(inventory)), encoding='utf-8')
    raise SystemExit(result)


if __name__ == '__main__':
    main()
