"""Quick feedback is explicitly opt-in and cannot reduce main or release checks."""
import re

import pytest

from scripts import ci_selection as selection


@pytest.mark.parametrize('path', [
    'service.sh', 'audio_intel/api.py', 'scripts/ci_tests.py', '.github/workflows/linux.yml',
    'audio_intel/db.py', 'requirements-api.txt', 'frontend/e2e/fixtures.ts', 'unclassified',
])
def test_mixed_changes_force_full(path):
    assert selection.select(['audio_intel/audiobook.py', path])['route'] == 'full'


def test_module_union_and_filter():
    assert selection.select([])['route'] == 'full'
    assert selection.select(['README.md', 'frontend/src/pages/asr.css'])['route'] == 'direct'
    plan = selection.select(['audio_intel/assets/reader/reader.js', 'audio_intel/audiobook.py'])
    assert plan['route'] == 'quick'
    assert plan['browser'] == ['offline-audiobook.spec.ts', 'offline-transcript.spec.ts']
    assert set(selection.BASE_TESTS) < set(plan['backend'])
    assert 'tests/test_video_transcription.py' in plan['backend']
    grep = re.compile(selection.browser_filter(plan['browser']))
    assert grep.search('other.spec.ts test @release-smoke')
    assert grep.search('offline-audiobook.spec.ts resume')
    assert not grep.search('unrelated-offline-transcript.spec.ts resume')


@pytest.mark.parametrize('event,ref', [
    ('push', 'heads/main'), ('push', 'tags/v1.0.0'), ('push', 'heads/ci/stability/test'),
    ('push', 'heads/ci/topic'), ('pull_request', 'heads/ci/quick/test'),
    ('workflow_dispatch', 'heads/ci/quick/test'), ('schedule', 'heads/ci/quick/test'),
])
def test_gate_is_push_to_quick_branch_only(monkeypatch, event, ref):
    monkeypatch.setenv('GITHUB_EVENT_NAME', event)
    monkeypatch.setenv('GITHUB_REF_TYPE', 'branch' if ref.startswith('heads/') else 'tag')
    monkeypatch.setenv('GITHUB_REF', 'refs/' + ref)
    monkeypatch.setattr(selection, 'candidate', lambda _: pytest.fail('unexpected selection'))
    assert selection.quick() is None


def test_quick_requires_ancestor_and_matching_sha(monkeypatch):
    monkeypatch.setenv('GITHUB_EVENT_NAME', 'push')
    monkeypatch.setenv('GITHUB_REF_TYPE', 'branch')
    monkeypatch.setenv('GITHUB_REF', 'refs/heads/ci/quick/example')
    monkeypatch.setenv('GITHUB_SHA', 'a'*40)
    monkeypatch.setattr(selection, 'git', lambda *_: 'a'*40)

    def diverged(base):
        raise ValueError('diverged')

    monkeypatch.setattr(selection, 'changes', diverged)
    assert selection.quick() is None
    monkeypatch.setattr(selection, 'changes', lambda _: ['frontend/src/pages/TtsPage.tsx'])
    assert 'tts-workspace.spec.ts' in selection.quick()['browser']
    monkeypatch.setenv('GITHUB_SHA', 'b'*40)
    with pytest.raises(ValueError):
        selection.quick()


def test_report_requires_non_skipped_spec(tmp_path):
    report = tmp_path / 'test.xml'
    report.write_text('<testsuite><testcase classname="a"/><testcase classname="b"><skipped/></testcase></testsuite>')
    selection.check_browser_report(report, ['a'])
    with pytest.raises(ValueError):
        selection.check_browser_report(report, ['b'])


def test_partial_files_do_not_inherit_stress_test_cost():
    from scripts.ci_tests import selected_weights
    weights = {'book.py': 168., 'api.py': 68.}
    assert selected_weights(weights, ['tests']) == weights
    assert selected_weights(weights, ['book.py::x', 'book.py::y', 'api.py']) == {
        'book.py': 2., 'api.py': 68.,
    }


def test_release_and_ordinary_routing_use_same_version_diff(monkeypatch):
    from scripts import release_preflight

    files = ['frontend/package.json', 'audio_intel/version.py', 'docs/UPGRADE.md']
    monkeypatch.setattr(selection, 'changes', lambda base: files)
    rows = {'base:frontend/package.json': '{"version":"1.0.0","dependencies":{}}',
            'HEAD:frontend/package.json': '{"version":"1.0.1","dependencies":{}}',
            'base:audio_intel/version.py': 'RELEASE_VERSION = "1.0.0"',
            'HEAD:audio_intel/version.py': 'RELEASE_VERSION = "1.0.1"'}
    monkeypatch.setattr(selection, 'git', lambda _, target: rows[target])

    def check(route):
        assert selection.candidate('base')['route'] == route
        assert release_preflight.selection(files, selection.version_edits('base', files))['route'] == route

    check('direct')
    files.append('audio_intel/assets/audiobook/book.js')
    check('quick')
    rows['HEAD:frontend/package.json'] = '{"version":"1.0.1","dependencies":{"new":"1"}}'
    check('full')
    rows['HEAD:frontend/package.json'] = rows['base:frontend/package.json']
    rows['HEAD:audio_intel/version.py'] += '\nother = True'
    check('full')
