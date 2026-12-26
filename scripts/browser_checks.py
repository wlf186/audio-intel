"""Run independent browser groups and record exact Playwright test identities."""
from __future__ import annotations

from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Callable

from scripts.ci_selection import ROOT

REPORTER = './scripts/browser-inventory.cjs'
COMMAND = ['node', 'node_modules/@playwright/test/cli.js', 'test']


def resource_counts() -> dict:
    """Bounded aggregate diagnostics only. Never record URLs, handles or process arguments."""
    import psutil

    sockets = Counter(conn.status for conn in psutil.net_connections(kind='tcp'))
    processes = Counter()
    handles = 0
    for process in psutil.process_iter(['name']):
        name = (process.info['name'] or '').lower()
        if name in ('node.exe', 'chrome.exe', 'headless_shell.exe', 'chrome-headless-shell.exe'):
            processes[name] += 1
            try:
                handles += process.num_handles()
            except psutil.Error:
                pass
    return dict(tcp=sockets, processes=processes, handles=handles, free_mb=psutil.virtual_memory().available >> 20)


def run_monitored(command: list[str], env: dict[str, str]) -> None:
    def sample() -> None:
        if os.name == 'nt' and os.getenv('GITHUB_ACTIONS'):
            try:
                print('Windows browser resources:', json.dumps(resource_counts()), flush=True)
            except Exception as exc:
                print('Resource counters unavailable:', type(exc).__name__, flush=True)

    sample()
    with subprocess.Popen(command, env=env, cwd=ROOT/'frontend') as child:
        while True:
            try:
                code = child.wait(timeout=60)
                break
            except subprocess.TimeoutExpired:
                sample()
    sample()
    if code:
        raise SystemExit(code)


def run(group: str, reports: Path, partition: Callable, filters: list[str]) -> None:
    env = dict(os.environ)
    env.pop('PW_INVENTORY', None)
    if group == 'all' and os.getenv('BROWSER_MODE') != 'trial':
        run_monitored(COMMAND + filters, env)
        return
    if filters:
        raise ValueError('Only full suites can be split')
    cases = json.loads(subprocess.check_output(
        COMMAND + ['--list', '--reporter=' + REPORTER], cwd=ROOT/'frontend', env=env, encoding='utf-8'))
    if not cases or len({identity for identity, _ in cases}) != len(cases):
        raise ValueError('Empty or ambiguous Playwright collection')
    files = {name for _, name in cases}
    weights = json.loads((ROOT/'scripts/browser_test_seconds.json').read_text(encoding='utf-8'))
    keep = files if group == 'all' else partition(files, weights['windows' if os.name == 'nt' else 'linux'])[group]
    if not keep:
        raise ValueError('Empty browser group')
    # Pass regex arguments directly to node, never through cmd.exe.
    patterns = [] if group == 'all' else [r'(?:^|[/\\])' + re.escape(name).replace('/', r'[/\\]') + '$' for name in sorted(keep)]
    path = reports / f'browser-{group}.json'
    path.unlink(missing_ok=True)  # A stale inventory must never certify a later invocation.
    env.update(PW_INVENTORY=str(path), PLAYWRIGHT_JUNIT_OUTPUT_FILE=str(reports/'browser.xml'))
    run_monitored(COMMAND + ['--reporter=line,junit,' + REPORTER, *patterns], env)
    result = json.loads(path.read_text(encoding='utf-8'))
    if result['selected'] != sorted(identity for identity, name in cases if name in keep):
        raise ValueError('Unexpected Playwright selection')
    result.update(group=group, collected=sorted(identity for identity, name in cases))
    path.write_text(json.dumps(result), encoding='utf-8')
