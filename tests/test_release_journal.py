"""Release evidence survives overlapping checks, resumes and partial GitHub reruns."""
from concurrent.futures import ThreadPoolExecutor
import json
import subprocess
from threading import Barrier

import pytest

from scripts import release_checks as checks, release_ci as ci


SHA = 'a' * 40
OLD = 'b' * 40


def journal(sha=SHA):
    return dict(sha=sha, version='1.2.3', started=1, stages={}, runs={})


def stamp(second):
    return f'2026-12-26T10:00:{second:02d}Z'


def job(name, identifier, start, end, conclusion='success'):
    return dict(name=name, id=identifier, created_at=stamp(start-1), started_at=stamp(start),
                completed_at=stamp(end), status='completed', conclusion=conclusion,
                steps=[dict(name='Browser checks', started_at=stamp(start), completed_at=stamp(end),
                            status='completed', conclusion=conclusion)])


def run(identifier, jobs, *, sha=SHA, attempt=1, conclusion='success', created=0):
    return dict(id=identifier, jobs=jobs, head_sha=sha, head_branch='main', run_attempt=attempt,
                status='in_progress' if conclusion is None else 'completed',
                created_at=stamp(created), conclusion=conclusion,
                html_url=f'https://github.com/example/test/actions/runs/{identifier}')


def test_concurrent_journal_preserves_watcher_preflight_and_mark(tmp_path):
    path = tmp_path / 'release.json'
    start = Barrier(3)

    def write(field):
        record = journal()
        start.wait(timeout=10)
        with checks.journal(path, record):
            if field == 'preflight':
                record['preflight'] = {'build': 1}
                record['stages']['checked'] = 2
            elif field == 'watch':
                record['runs']['1/1'] = run(1, [])
            else:
                record['stages']['published'] = 3

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(write, ['preflight', 'watch', 'publish']))
    saved = json.loads(path.read_text(encoding='utf-8'))
    assert saved['preflight'] == {'build': 1}
    assert saved['stages'] == {'checked': 2, 'published': 3}
    assert saved['runs'] == {'1/1': run(1, [])}
    with pytest.raises(ValueError, match='identity'):
        with checks.journal(path, journal(OLD)):
            pytest.fail('Different SHA must not contend for the same journal')
    with pytest.raises(RuntimeError):
        with checks.journal(path, journal()) as current:
            current['stages'].clear()
            raise RuntimeError('interrupted')
    assert saved == json.loads(path.read_text(encoding='utf-8'))
    assert not list(tmp_path.glob('*.tmp'))


def test_timing_deduplicates_carried_jobs_and_merges_only_overlapping_intervals():
    backend = job('backend (a)', 10, 2, 5)
    first = run(1, [backend, job('browser (b)', 11, 2, 9, 'failure')], conclusion='failure')
    # Even successful jobs can acquire a different ID and created_at on a partial rerun.
    carried = dict(backend, id=12, created_at=stamp(20))
    retry = run(1, [carried, job('browser (b)', 13, 21, 25)], attempt=2)
    second = run(2, [job('browser', 14, 4, 12)], created=3)
    previous = run(3, [job('browser', 15, 42, 48)], created=40, sha=OLD)
    totals = ci.timing({'1/2': retry, '1/1': first, '2/1': second, '3/1': previous})
    assert totals['runner_seconds'] == 3 + 7 + 4 + 8 + 6
    assert totals['queue_seconds'] == 5
    assert totals['active_ci_seconds'] == totals['by_ref_seconds']['main'] == 12 + 5 + 8
    assert totals['by_sha_seconds'] == {SHA: 17, OLD: 8}
    again = next(row for row in totals['attempts'] if row['attempt'] == 2)
    assert again['wall_seconds'] == 5 and again['runner_seconds'] == 4
    assert again['last_job'] == 'browser (b)'


def test_resumed_report_includes_late_failure_but_not_previous_gate(tmp_path, monkeypatch):
    monkeypatch.setattr(checks, 'HISTORY', tmp_path)
    path = tmp_path / f'{OLD}.json'
    old = journal(OLD)
    old['runs']['1/1'] = run(1, [], sha=OLD, conclusion=None)
    checks.save(path, old)
    record = journal()
    checks.resume(record, OLD)
    old['runs']['1/1'] = run(1, [job('browser', 1, 4, 8, 'failure')], sha=OLD, conclusion='failure')
    old['failures'] = {'1/1/1': {'kind': 'infrastructure'}}
    old['stages']['checked'] = 1000
    checks.save(path, old)
    report = checks.summary(record)
    assert report['recovery'] and report['active_ci_seconds'] == 8
    assert report['failures'] == old['failures']
    assert not report['stages'] and not report['checks']
    assert record['runs']['1/1']['conclusion'] is None


def test_job_notice_is_immediate_redacted_and_watches_both_platforms(tmp_path, monkeypatch, capsys):
    path = tmp_path / 'release.json'
    early = run(1, [job('browser (a)', 101, 2, 8, 'failure')], conclusion=None)
    failed = dict(early, status='completed', conclusion='failure')
    pending = run(2, [], conclusion=None)
    done = run(2, [job('browser', 201, 2, 18)])
    sequence = iter([(early, pending), (failed, pending), (failed, done)])
    secret = 'SENSITIVE-LOG-ENTRY'
    calls = []

    def evidence(*args, **kwargs):
        linux, windows = next(sequence)
        if linux is failed:
            assert '1/1/101' in json.loads(path.read_text(encoding='utf-8'))['failures']
        return {'linux': linux, 'windows': windows}

    def logs(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=f'{secret} AssertionError ERR_NO_BUFFER_SPACE'.encode())

    monkeypatch.setattr(ci, 'evidence', evidence)
    monkeypatch.setattr(ci, 'poll_seconds', lambda *args: 0)
    monkeypatch.setattr(ci.subprocess, 'run', logs)
    with pytest.raises(ValueError, match='Inspect'):
        checks.watch('main', SHA, journal(), path, True, 'push')
    record = path.read_text(encoding='utf-8')
    assert json.loads(record)['runs']['2/1'] == done
    out, err = capsys.readouterr()
    assert secret not in record + out + err
    assert json.loads(err)['kind'] == 'code-or-test'
    assert len(calls) == 1 and calls[0][-1].endswith('/101/logs')


def test_infrastructure_retry_records_single_request_and_tolerates_api_lag(tmp_path, monkeypatch):
    failed = run(1, [job('browser', 51, 1, 10, 'failure')], conclusion='failure')
    success = run(1, [job('browser', 52, 12, 20)], attempt=2)
    other = run(2, [job('browser', 21, 1, 10)])
    sequence = iter([failed, failed, success])
    monkeypatch.setattr(ci, 'evidence', lambda *a, **kw: dict(linux=next(sequence), windows=other))
    monkeypatch.setattr(ci, 'poll_seconds', lambda *args: 0)
    monkeypatch.setattr(ci, 'passed', lambda runs: runs['linux'] == success)
    monkeypatch.setattr(ci, 'diagnose', lambda job: 'infrastructure')
    writes = []
    monkeypatch.setattr(ci, 'api', lambda path, rerun: writes.append((path, rerun)))
    record = journal()
    checks.watch('main', SHA, record, tmp_path / 'release.json', True, 'push')
    assert writes == [('actions/jobs/51/rerun', True)]
    assert record['retries'] == [1]
    assert set(record['runs']) == {'1/1', '1/2', '2/1'}


def test_report_rolls_up_ten_releases_with_missing_historical_metrics(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(checks, 'HISTORY', tmp_path)
    monkeypatch.setattr(checks, 'git', lambda *args: SHA)
    monkeypatch.setattr(checks, 'version', lambda: '1.2.3')
    monkeypatch.setattr(checks.sys, 'argv', ['release_checks.py', 'report'])
    for i in range(11):
        row = dict(sha=f'{i:040x}', total_seconds=10+i, recovery=i > 8, stages={'published': i})
        if i > 8:
            row.update(active_ci_seconds=i, failures={'1/1/1': {'kind': 'dependency'}})
        checks.save(tmp_path / 'completed' / f'{i}.json', row)
    checks.main()
    report = json.loads(capsys.readouterr().out)
    assert report['last_ten']['normal']['count'] == 8
    assert report['analysis']['active_ci_seconds'] == {'recovery': {'count': 2, 'median': 9.5, 'p90': 10}}
    assert report['analysis']['failure_counts'] == {'dependency': 2}


def test_multiple_failures_never_trigger_an_infrastructure_retry(monkeypatch, tmp_path):
    failed = {'linux': run(1, [job('browser', 10, 1, 8, 'failure')], conclusion='failure'),
              'windows': run(2, [job('browser (a)', 20, 2, 9, 'failure')], conclusion='failure')}
    monkeypatch.setattr(ci, 'evidence', lambda *a, **kw: failed)
    monkeypatch.setattr(ci, 'diagnose', lambda job: 'infrastructure')
    monkeypatch.setattr(ci, 'api', lambda *a, **kw: pytest.fail('multiple failures'))
    with pytest.raises(ValueError, match='Inspect'):
        checks.watch('main', SHA, journal(), tmp_path / 'release.json', True, 'push')


def test_unreadable_logs_and_windows_test_failures_are_not_retried(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired('gh', 15)

    monkeypatch.setattr(ci.subprocess, 'run', timeout)
    assert ci.diagnose({'id': 111}) == 'unavailable'
    assert ci.failure_kind(r'FAILED tests\test_api_supervisor.py Permission denied') == 'code-or-test'
    assert ci.failure_kind('ERR_NO_BUFFER_SPACE 10 failed') == 'code-or-test'


def test_late_diagnostic_preserves_original_notice_time(monkeypatch):
    early = run(1, [job('backend', 104, 2, 8, 'failure')], conclusion=None)
    diagnoses = iter(('unavailable', 'dependency'))
    monkeypatch.setattr(ci, 'diagnose', lambda job: next(diagnoses))
    first = checks.notify_failures({}, {'linux': early})
    completed = dict(early, status='completed', conclusion='failure')
    updated = checks.notify_failures({'failures': first}, {'linux': completed})
    assert updated['1/1/104'] == dict(first['1/1/104'], kind='dependency')
