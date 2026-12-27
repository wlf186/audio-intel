from datetime import date
from types import SimpleNamespace
import json
from pathlib import Path
import subprocess

import pytest
import yaml

from scripts import audit_dependencies, ci_tests, lock_dependencies
from scripts import release_checks as checks, release_ci as ci, release_preflight as pre

SHA = 'b' * 40
ROOT = Path(__file__).resolve().parents[1]


def success():
    def job(name, step):
        return dict(name=name, status='completed', conclusion='success',
                    steps=[dict(name=step, conclusion='success')])
    runs = {}
    for platform in ['linux', 'windows']:
        jobs = [job('backend' if platform == 'linux' else 'backend (all)', 'Backend checks'),
                job('browser', 'Browser checks'), job(platform, 'Require every check to pass')]
        if platform == 'linux':
            jobs.append(job('security / audit', 'Audit every locked environment and tool'))
        else:
            jobs[-1]['steps'].append(dict(name='Verify exact pytest coverage', conclusion='success'))
        runs[platform] = dict(status='completed', jobs=jobs, head_branch='main', event='push', conclusion='success', html_url=platform,
                              created_at='2026-12-14T09:00:00Z')
    return runs


@pytest.fixture
def tag(monkeypatch):
    for k, v in dict(GITHUB_SHA=SHA, GITHUB_EVENT_NAME='push', GITHUB_REF_TYPE='tag',
                     GITHUB_REF_NAME='v1.2.3', RELEASE_FORCE_FULL_CI='false').items():
        monkeypatch.setenv(k, v)
    # Avoid comparing two different Windows clocks at the zero-age boundary.
    now = ci.epoch('2026-12-14T09:01:00Z')
    monkeypatch.setattr(ci, 'time', SimpleNamespace(time=lambda: now))
    runs = success()
    monkeypatch.setattr(ci.subprocess, 'check_output', lambda *a, **kw: SHA)
    monkeypatch.setattr(ci, 'api', lambda path: {'object': {'sha': SHA, 'type': 'commit'}})
    monkeypatch.setattr(ci, 'evidence', lambda sha, branch: runs if (sha, branch) == (SHA, 'main') else {})
    return runs


@pytest.mark.parametrize('key,value', [
    ('GITHUB_EVENT_NAME', 'workflow_dispatch'), ('GITHUB_EVENT_NAME', 'pull_request'),
    ('GITHUB_REF_TYPE', 'branch'), ('GITHUB_REF_NAME', 'v1.2.3-beta'),
    ('RELEASE_FORCE_FULL_CI', 'true'), ('RELEASE_FORCE_FULL_CI', ''), ('GITHUB_SHA', 'c'*40)
])
def test_smoke_is_opt_in_and_tag_only(tag, monkeypatch, key, value):
    assert ci.tag_mode() == 'tag'
    monkeypatch.setenv(key, value)
    assert ci.tag_mode() == 'full'


@pytest.mark.parametrize('state', ['cancelled', 'skipped', 'failure', 'timed_out', None])
def test_never_trust_success_summary_alone(tag, state):
    tag['windows']['jobs'][0]['conclusion'] = state
    assert ci.tag_mode() == 'full'


@pytest.mark.parametrize('age,mode', [(-1, 'full'), (0, 'tag'), (86400, 'tag'), (86401, 'full')])
def test_evidence_age_bounds(tag, monkeypatch, age, mode):
    now = ci.epoch(tag['linux']['created_at']) + age
    monkeypatch.setattr(ci, 'time', SimpleNamespace(time=lambda: now))
    assert ci.tag_mode() == mode


def test_missing_or_stale_evidence(tag, monkeypatch):
    job = tag['linux']['jobs'].pop()
    assert ci.tag_mode() == 'full'
    tag['linux']['jobs'].append(job)
    tag['linux']['created_at'] = '2020-01-01T00:00:00Z'
    assert ci.tag_mode() == 'full'
    assert ci.passed(tag)
    monkeypatch.setattr(ci, 'api', lambda p: {'object': {'sha': 'c'*40}})
    assert ci.tag_mode() == 'full'
    def unavailable(path):
        raise RuntimeError('403')
    monkeypatch.setattr(ci, 'api', unavailable)
    assert ci.tag_mode() == 'full'


def test_newest_attempt_wins(monkeypatch):
    monkeypatch.setenv('GITHUB_REPOSITORY', 'example/audio')
    repo = dict(full_name='example/audio')
    base = dict(path='.github/workflows/linux.yml', head_branch='main', event='push', head_sha=SHA,
                repository=repo, head_repository=repo, run_number=1, run_attempt=1, created_at='',
                updated_at='', status='completed', conclusion='success', html_url='', id=1)
    rows = [dict(base, run_number=3, event='pull_request'), dict(base, head_branch='dev', run_number=4),
            dict(base, run_number=2, id=2, run_attempt=2, conclusion='failure'),
            dict(base, run_number=2, id=2), base]
    monkeypatch.setattr(ci, 'pages', lambda path, key, **kw: rows if key == 'workflow_runs' else [])
    assert ci.evidence(SHA, 'main')['linux']['conclusion'] == 'failure'


def test_report_and_retry_accounting():
    stamp = '2026-12-14T09:'
    job = dict(name='backend', created_at=stamp+'00:00Z', started_at=stamp+'00:02Z',
               completed_at=stamp+'00:12Z', steps=[])
    run = dict(id=1, jobs=[job], created_at=stamp+'00:00Z', head_branch='main', run_attempt=1, conclusion='failure')
    rec = dict(sha=SHA, version='1', runs={'1/1': run, '1/2': dict(run, run_attempt=2)})
    report = checks.summary(rec)
    assert report['runner_seconds'] == 10 and report['queue_seconds'] == 2
    assert report['by_ref_seconds']['main'] == 12
    assert report['recovery']
    records = [dict(total_seconds=i, recovery=False) for i in range(1, 11)]
    assert checks.history(records)['normal'] == dict(count=10, median=5.5, p90=9)


def test_shards_equal_control_and_validate_actual_execution():
    weights = json.loads((ROOT/'scripts/windows_test_seconds.json').read_text())
    files = {p.relative_to(ROOT).as_posix() for p in (ROOT/'tests').rglob('test_*.py')}
    groups = ci_tests.partition(files, weights)
    assert groups == ci_tests.partition(set(reversed(sorted(files))), weights)
    assert groups['a'] | groups['b'] == files
    assert not groups['a'] & groups['b']
    reports = [dict(group=k, collected=sorted(files), selected=sorted(v), finished=sorted(v), skipped=[])
               for k, v in dict(all=files, **groups).items()]
    ci_tests.validate(reports, ci_tests.groups('trial'))
    ci_tests.validate(reports[1:], ci_tests.groups('2'))
    with pytest.raises(ValueError):
        ci_tests.validate(reports[:2], ci_tests.groups('2'))
    reports[1]['skipped'].append('x')
    with pytest.raises(ValueError):
        ci_tests.validate(reports, ci_tests.groups('trial'))
    reports[1]['finished'].pop()
    with pytest.raises(ValueError):
        ci_tests.validate(reports[1:], ci_tests.groups('2'))


def test_risk_and_regression_union():
    assert pre.selection(['docs/UPGRADE.md', 'frontend/src/a.css'], set())['risk'] == 'normal'
    assert pre.selection(['unknown'], set())['full']
    assert pre.selection(['frontend/package.json'], set())['risk'] == 'high'
    result = pre.selection(['asr/pipeline.py', 'frontend/src/pages/TtsPage.tsx'], set())
    assert result['risk'] == 'high'
    assert result['full'] and result['route'] == 'full'
    mapped = pre.selection(['frontend/src/pages/AsrPage.tsx', 'frontend/src/pages/TtsPage.tsx'], set())
    assert mapped['route'] == 'quick' and not mapped['full']
    assert {'tts-workspace.spec.ts', 'asr-workspace.spec.ts', 'document-interactions.spec.ts'} <= set(mapped['browser'])
    assert pre.selection(['audio_intel/db.py'], set())['full']


@pytest.mark.parametrize('platform', ['linux', 'windows'])
def test_workflow_fast_path_and_disabled_retries(platform):
    workflow = yaml.safe_load((ROOT/f'.github/workflows/{platform}.yml').read_text())
    assert workflow['permissions'] == {'contents': 'read', 'actions': 'read'}
    for kind in ('backend', 'browser'):
        steps = workflow['jobs'][kind]['steps']
        mode = next(step for step in steps if step.get('name', '').startswith('Select tag'))
        assert mode['if'] == "github.event_name == 'push' && github.ref_type == 'tag'"
        assert mode['env']['RELEASE_FORCE_FULL_CI'] == '${{ vars.RELEASE_FORCE_FULL_CI }}'
        assert any('scripts/ci_tests.py '+kind in step.get('run', '') for step in steps)
    if platform == 'windows':
        assert not workflow['jobs']['backend']['strategy']['fail-fast']
        assert 'ci_tests.py merge' in workflow['jobs']['windows']['steps'][-1]['run']
    assert 'retries:0' in (ROOT/'frontend/playwright.config.ts').read_text()


def test_audit_warning_thresholds_and_yanked_package(monkeypatch, tmp_path):
    for days, expected in [(15, None), (14, 14), (8, 14), (7, 7), (3, 3), (0, 3)]:
        alerts = audit_dependencies.review_alerts([{'review_after': '2026-12-16'}], date(2026,12,16-days))
        assert (f'{expected}-day' in alerts[0] if expected else not alerts)
    monkeypatch.setattr(subprocess, 'run', lambda *a, **kw: subprocess.CompletedProcess([],0,stderr=b'warning: pkg is yanked'))
    with pytest.raises(SystemExit, match='Withdrawn'):
        lock_dependencies.compile_lock('api','req','linux',tmp_path/'api')


def test_failure_classification():
    assert ci.failure_kind('Error: page.goto: net::ERR_NO_BUFFER_SPACE') == 'infrastructure'
    assert ci.failure_kind('Error: expect(locator) ERR_NO_BUFFER_SPACE') == 'code-or-test'
    assert ci.failure_kind('HTTP 403') == 'permissions'
    assert ci.failure_kind('audit') == 'dependency'
    assert ci.failure_kind('timeout') == 'investigate'


def test_tag_must_peel_to_candidate(tag, monkeypatch):
    refs = {'git/ref/tags/v1.2.3': {'type': 'tag', 'sha': 'abc'},
            'git/tags/abc': {'type': 'commit', 'sha': SHA}, 'git/ref/heads/main': {'sha': SHA}}
    monkeypatch.setattr(ci, 'api', lambda p: {'object': refs[p]})
    assert ci.tag_mode() == 'tag'
    refs['git/tags/abc']['sha'] = 'a' * 40
    assert ci.tag_mode() == 'full'


def test_two_windows_trials_include_browser(monkeypatch):
    start = '2026-12-14T09:00:00Z'
    run = dict(event='workflow_dispatch', path='.github/workflows/windows.yml', conclusion='success',
               run_attempt=1, head_sha=SHA, created_at=start)
    monkeypatch.setattr(ci, 'api', lambda path: run)
    jobs = [dict(name=name, conclusion='success', started_at=start, completed_at=f'2026-12-14T09:{minute:02d}:00Z', steps=[])
            for name, minute in [('backend (all)', 15), ('backend (a)', 9), ('backend (b)', 10),
                                 ('browser', 13), ('windows', 16)]]
    jobs[-1]['steps'].append(dict(name='Verify exact pytest coverage', conclusion='success'))
    monkeypatch.setattr(ci, 'pages', lambda *a, **kw: jobs)
    assert all(t['qualified'] for t in ci.compare_trials([1, 2]))
    assert ci.compare_trials([1, 2])[0]['extra_runner_seconds'] == 240
    del jobs[0]['started_at']
    assert not any(t['qualified'] for t in ci.compare_trials([1, 2]))
    jobs[0]['started_at'] = start
    jobs[3]['completed_at'] = '2026-12-14T09:14:00Z'
    assert not any(t['qualified'] for t in ci.compare_trials([1, 2]))
    jobs[-1]['steps'].clear()
    with pytest.raises(ValueError):
        ci.compare_trials([1, 2])


def test_resume_preserves_failure_without_old_gates(tmp_path, monkeypatch):
    monkeypatch.setattr(checks, 'HISTORY', tmp_path)
    old = dict(sha=SHA, started=1, version='1', runs={'1/1': {}}, retries=[1], stages={'checked': 2})
    checks.save(tmp_path / (SHA + '.json'), old)
    new = dict(sha='a'*40, started=3, version='1', runs={}, stages={})
    checks.resume(new, SHA)
    assert new['started'] == 1 and new['runs'] == old['runs'] and new['retries'] == [1]
    assert not new['stages']
    new['version'] = '2'
    with pytest.raises(ValueError):
        checks.resume(new, SHA)


def test_retry_requires_positive_diagnosis(monkeypatch):
    writes = []
    monkeypatch.setattr(ci, 'api', lambda path, rerun: writes.append((path, rerun)))
    result = subprocess.CompletedProcess([], 0, stdout=b'AssertionError ERR_NO_BUFFER_SPACE')
    monkeypatch.setattr(subprocess, 'run', lambda *args, **kwargs: result)
    with pytest.raises(RuntimeError):
        ci.rerun_infrastructure(dict(id=123))
    assert not writes
    result.stdout = b'net::ERR_NO_BUFFER_SPACE'
    ci.rerun_infrastructure(dict(id=123))
    assert writes == [('actions/jobs/123/rerun', True)]


def test_delivery_counts_only_matching_pushes_and_bounds_history(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(checks, 'HISTORY', tmp_path)
    start = '2026-12-15T09:00:'
    step = dict(name='Backend checks', started_at=start+'03Z', completed_at=start+'12Z')
    job = dict(name='backend', created_at=start+'00Z', started_at=start+'02Z',
               completed_at=start+'13Z', steps=[step])
    main = dict(id=1, event='push', head_branch='main', created_at=start+'00Z',
                updated_at=start+'14Z', run_attempt=1, conclusion='success', jobs=[job])
    for i in range(11):
        sha = f'{i:040x}'
        push = dict(main, head_sha=sha)
        record = dict(sha=sha, runs={'main': push, 'tag': dict(push, id=2, head_branch='v1.0.0'),
                                     'trial': dict(push, id=3, event='workflow_dispatch'),
                                     'other': dict(push, id=4, head_sha='unrelated')})
        checks.track_delivery(record, 'direct')
    checks.track_delivery(record, 'direct')
    rows = json.loads((tmp_path/'deliveries.json').read_text())
    assert len(rows) == 10 and rows[0]['sha'] == f'{1:040x}'
    assert rows[-1]['runner_seconds'] == 11 and rows[-1]['queue_seconds'] == 2
    assert rows[-1]['total_seconds'] == 14 and rows[-1]['backend_runner_seconds'] == 9
    assert 'p90' in capsys.readouterr().out


@pytest.mark.parametrize('platform', ['linux', 'windows'])
def test_browser_trials_and_summary_require_complete_coverage(monkeypatch, platform):
    from datetime import datetime, timedelta, timezone

    origin = datetime(2026, 12, 26, tzinfo=timezone.utc)

    def stamp(seconds):
        return (origin + timedelta(seconds=seconds)).isoformat()

    runs = success()
    jobs = runs[platform]['jobs']
    browser = next(job for job in jobs if job['name'] == 'browser')
    jobs.remove(browser)
    jobs.extend(dict(browser, name=f'browser ({group})') for group in 'ab')
    assert not ci.passed(runs)
    gate = next(job for job in jobs if job['name'] == platform)
    gate['steps'].append(dict(name='Verify exact browser coverage', conclusion='success'))
    assert ci.passed(runs)
    b = jobs.pop()
    assert not ci.passed(runs)
    jobs.extend([b, browser])
    assert not ci.passed(runs)  # A comparison cannot serve as main or tag evidence.
    durations = {'browser': 900, 'browser (a)': 460, 'browser (b)': 480, platform: 940}

    def lookup(path):
        start = int(path.split('/')[2])*1000
        return dict(event='workflow_dispatch', path=f'.github/workflows/{platform}.yml',
                    conclusion='success', run_attempt=1, head_sha=SHA, head_branch='ci/trial',
                    created_at=stamp(start), updated_at=stamp(start+945))

    def pages(path, *args, **kwargs):
        start = int(path.split('/')[2])*1000
        return [dict(j, started_at=stamp(start+10), completed_at=stamp(start+durations.get(j['name'], 680)))
                for j in jobs]

    monkeypatch.setattr(ci, 'api', lookup)
    monkeypatch.setattr(ci, 'pages', pages)
    results = ci.compare_browser_trials(platform, [1, 2])
    assert all(t['saved_seconds'] == 220 and t['extra_runner_seconds'] == 30 and t['qualified'] for t in results)
    durations['browser (a)'] = 781
    assert not ci.compare_browser_trials(platform, [1, 2])[0]['qualified']
    for ids in ([1, 1], [2, 1]):
        with pytest.raises(ValueError):
            ci.compare_browser_trials(platform, ids)
    monkeypatch.setattr(ci, 'api', lambda path: dict(lookup(path), run_attempt=2))
    with pytest.raises(ValueError):
        ci.compare_browser_trials(platform, [1, 2])
    monkeypatch.setattr(ci, 'api', lookup)
    gate['steps'].pop()
    with pytest.raises(ValueError, match='evidence'):
        ci.compare_browser_trials(platform, [1, 2])


def test_scheduled_audit_advisory_never_substitutes_for_candidate(monkeypatch):
    monkeypatch.setattr(ci, 'api', lambda path: {'workflow_runs': []})
    assert pre.latest_security_audit()['result'] == 'unavailable'
    row = dict(head_sha=SHA, created_at='2026-12-25T00:00:00Z', html_url='url', conclusion='failure')
    monkeypatch.setattr(ci, 'api', lambda path: {'workflow_runs': [row]})
    assert pre.latest_security_audit()['result'] == 'failure'
    monkeypatch.setattr(pre.time, 'time', lambda: ci.epoch(row['created_at']) + 36*3600 + 1)
    assert pre.latest_security_audit()['stale']
    monkeypatch.setattr(pre, 'git', lambda *args: '')
    monkeypatch.setattr(pre, 'changes', lambda base: ['requirements-lock/linux/api.txt'])
    plan = pre.risk('origin/main')
    assert plan['full'] and plan['changed_inputs'] == ['requirements-lock/linux/api.txt']


def test_windows_weights_from_github_reports(monkeypatch, tmp_path, capsys):
    from io import BytesIO
    from zipfile import ZipFile
    from scripts import update_windows_test_weights as weights

    monkeypatch.setattr(weights, 'ROOT', tmp_path)
    for directory in ['tests', 'frontend/e2e', 'scripts']:
        (tmp_path/directory).mkdir(parents=True)
    for name in ['tests/test_a.py', 'tests/test_b.py', 'tests/test_new.py', 'frontend/e2e/book.spec.ts']:
        (tmp_path/name).touch()
    backend = tmp_path/'scripts/windows_test_seconds.json'
    browser = tmp_path/'scripts/browser_test_seconds.json'
    backend.write_text('{"tests/test_deleted.py":1,"tests/test_a.py":20}', encoding='utf-8')
    browser.write_text('{"linux":{"book.spec.ts":7},"windows":{}}', encoding='utf-8')
    repo = dict(full_name='fixture')
    run = dict(path='.github/workflows/windows.yml', conclusion='success', run_attempt=1,
               head_branch='main', repository=repo, head_repository=repo)
    monkeypatch.setattr(ci, 'api', lambda path: run)
    data = {}
    suite = ['tests/test_a.py::test_a', 'tests/test_b.py::test_b']

    def reports(path, key):
        number = int(path.split('/')[2])
        items = []
        for pos, name in enumerate(['backend-a', 'backend-b', 'browser-all']):
            buffer = BytesIO()
            with ZipFile(buffer, 'w') as archive:
                if pos < 2:
                    group = name[-1]
                    case = [suite[pos]]
                    inventory = dict(group=group, selected=case, finished=case, skipped=[], collected=suite)
                    archive.writestr(f'inventory-{group}.json', json.dumps(inventory))
                    archive.writestr('backend.xml', f'<testsuite><testcase classname="tests.test_{group}.TestSuite" '
                                     f'time="{number}"/></testsuite>')
                else:
                    archive.writestr('browser.xml', '<testsuite><testcase classname="book.spec.ts"><skipped/>'
                                     '</testcase><testcase classname="book.spec.ts" time="2.5"/></testsuite>')
            data[pos] = buffer.getvalue()
            items.append(dict(id=pos, size_in_bytes=len(data[pos]), expired=False, name=f'windows-{name}-reports'))
        return items

    monkeypatch.setattr(ci, 'pages', reports)
    monkeypatch.setattr(ci, 'api_bytes', lambda path: data[int(path.split('/')[2])])
    args = ['2', '100', '3']
    weights.main(args)
    info = json.loads(capsys.readouterr().out)['backend']
    assert info['insufficient_samples'] == ['tests/test_new.py']
    assert info['removed'] == ['tests/test_deleted.py']
    assert info['outliers'] == {'tests/test_a.py': [20, 3]}
    assert 'deleted' in backend.read_text(encoding='utf-8')
    weights.main([*args, '--write'])
    assert json.loads(backend.read_text(encoding='utf-8')) == {'tests/test_a.py': 3, 'tests/test_b.py': 3}
    assert json.loads(browser.read_text(encoding='utf-8')) == {
        'linux': {'book.spec.ts': 7}, 'windows': {'book.spec.ts': 2.5}}
    for field, value in [('conclusion', 'failure'), ('run_attempt', 2), ('head_branch', 'ci/quick/test')]:
        with monkeypatch.context() as patch:
            patch.setitem(run, field, value)
            with pytest.raises(ValueError, match='full Windows'):
                weights.main([*args, '--write'])


@pytest.mark.parametrize('seconds', ['NaN', '-3', 'inf'])
def test_bad_junit_weight_is_rejected(seconds):
    from scripts.update_windows_test_weights import junit
    with pytest.raises(ValueError, match='Invalid JUnit'):
        junit(f'<testsuite><testcase classname="a.spec.ts" time="{seconds}"/></testsuite>'.encode(), 'browser')
