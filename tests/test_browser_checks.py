"""Check the collection boundary without launching any browsers."""
import json
from pathlib import Path
import subprocess

import pytest

from scripts import browser_checks as browser, ci_tests


def test_owning_spec_wins_over_shared_fixture():
    # A declaration can live in scrollbar-fixture.ts and be imported by two specs.
    javascript = """
const Inventory = require('./frontend/scripts/browser-inventory.cjs')
const tests = ['classic.spec.ts','overlay.spec.ts'].map(id=>({
  id,location:{file:'e2e/shared.ts'},
  parent:{type:'describe',parent:{type:'file',location:{file:'e2e/'+id}}}
}))
const report = new Inventory()
report.onBegin({rootDir:'e2e'}, {allTests:()=>tests})
console.log(JSON.stringify(report.cases))
"""
    output = subprocess.check_output(['node', '-e', javascript], cwd=browser.ROOT, encoding='utf-8')
    assert json.loads(output) == [['classic.spec.ts', 'classic.spec.ts'], ['overlay.spec.ts', 'overlay.spec.ts']]


@pytest.mark.parametrize('platform', ['linux', 'windows'])
def test_browser_weights_and_report_identity(platform, monkeypatch, tmp_path):
    weights = json.loads((browser.ROOT/'scripts/browser_test_seconds.json').read_text(encoding='utf-8'))
    files = {p.name for p in (browser.ROOT/'frontend/e2e').glob('*.spec.ts')}
    assert set(weights[platform]) <= files
    files.add('future.spec.ts')
    split = ci_tests.partition(files, weights[platform])
    assert split['a'] | split['b'] == files and not split['a'] & split['b']
    assert all(cost >= 0 for cost in weights[platform].values())
    monkeypatch.setenv('BROWSER_MODE', 'trial')
    monkeypatch.setattr(subprocess, 'check_output', lambda *args, **kwargs:
                        json.dumps([[name, name] for name in files]))

    def run(command, env):
        import re
        patterns = command[command.index('--reporter=line,junit,' + browser.REPORTER)+1:]
        selected = sorted(name for name in files if not patterns or
                          any(re.search(pattern, 'e2e/' + name) for pattern in patterns))
        skipped = sorted(set(selected) & {'future.spec.ts'})
        Path(env['PW_INVENTORY']).write_text(json.dumps(dict(
            selected=selected, finished=selected[::-1], skipped=skipped)), encoding='utf-8')

    monkeypatch.setattr(browser, 'run_monitored', run)
    reports = []
    for group in ('all', 'a', 'b'):
        browser.run(group, tmp_path, lambda names, _: ci_tests.partition(names, weights[platform]), [])
        reports.append(json.loads((tmp_path / f'browser-{group}.json').read_text(encoding='utf-8')))
    ci_tests.validate(reports, ci_tests.groups('trial'))
    reports[0]['skipped'] = []
    with pytest.raises(ValueError, match='skip identities'):
        ci_tests.validate(reports, ci_tests.groups('trial'))
    with pytest.raises(ValueError, match='Only full suites'):
        browser.run('a', tmp_path, ci_tests.partition, ['--grep', '@release-smoke'])
