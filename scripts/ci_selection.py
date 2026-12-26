"""Select early feedback for a push to ci/quick/**. Unknown changes get full CI."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
SAFE = re.compile(r'^(?:docs/(?!dependency-exceptions\.json).+\.md|README(?:_CN)?\.md|frontend/src/(?:i18n/locales/(?:en-US|zh-CN)\.json|.+\.css))$')


def git(*args: str) -> str:
    return subprocess.check_output(['git', *args], cwd=ROOT, encoding='utf-8').strip()


def changes(base: str) -> list[str]:
    commit = git('rev-parse', '--verify', '--end-of-options', base + '^{commit}')
    if git('merge-base', commit, 'HEAD') != commit:
        raise ValueError('Base has diverged. Reconcile before release.')
    delta = git('diff', '--no-renames', '--name-only', '-z', commit, 'HEAD')
    return delta.rstrip('\0').split('\0') if delta else []


def version_only(base: str, path: str) -> bool:
    original = git('show', f'{base}:{path}')
    current = git('show', f'HEAD:{path}')
    if path == 'frontend/package.json':
        old, new = json.loads(original), json.loads(current)
        for manifest in (old, new):
            if not re.fullmatch(r'\d+\.\d+\.\d+', str(manifest.pop('version', ''))):
                return False
        return old == new
    pattern = r'(?m)^RELEASE_VERSION = "\d+\.\d+\.\d+"$'
    return (len(re.findall(pattern, original)) == len(re.findall(pattern, current)) == 1
            and re.sub(pattern, '', original) == re.sub(pattern, '', current))


def version_edits(base: str, files: list[str]) -> set[str]:
    return {path for path in files if path in ('frontend/package.json', 'audio_intel/version.py')
            and version_only(base, path)}


# A change must have an explicit owner here. Shared fixtures, workflow edits,
# dependency locks and new unclassified paths all require the full suites.
AREAS = {
    'book': (
        ('tests/test_documents.py::test_reference_sections_skip_audio_and_remain_in_full_book_exports',
         'tests/test_documents.py::test_epub_image_snapshot_and_authenticated_exports',
         'tests/test_document_metadata.py'),
        ('offline-audiobook',)),
    'reader': (
        ('tests/test_transcript_filename.py', 'tests/test_video_transcription.py'),
        ('offline-transcript',)),
    'asr': (
        ('tests/test_asr_playback.py', 'tests/test_asr_resources.py'),
        ('asr-workspace', 'asr-enhancement', 'asr-task-switching', 'transcription-export-groups')),
    'tts': (
        ('tests/test_auth_models.py', 'tests/test_tts_generation_guard.py'),
        ('tts-workspace', 'tts-generation-guard', 'document-interactions')),
}
PATHS = {
    'audio_intel/audiobook.py': 'book',
    'audio_intel/transcript_html.py': 'reader',
    'audio_intel/recording_time.py': 'reader',
    'frontend/src/pages/AsrPage.tsx': 'asr',
    'frontend/src/pages/TtsPage.tsx': 'tts',
    **{f'frontend/e2e/{spec}.spec.ts': area for area, (_, specs) in AREAS.items() for spec in specs},
}
BASE_TESTS = ('tests/test_version.py', 'tests/test_api_docs.py', 'tests/test_ci_workflows.py',
              'tests/test_ci_selection.py')


def select(files: list[str], versions: set[str] | None = None) -> dict:
    areas = set()
    for path in files:
        if SAFE.fullmatch(path) or (versions and path in versions):
            continue
        area = PATHS.get(path)
        if re.fullmatch(r'audio_intel/assets/(audiobook|reader)/[^/]+\.(css|js)', path):
            area = 'book' if '/audiobook/' in path else 'reader'
        if not area:
            return dict(route='full', reason=path)
        areas.add(area)
    if not areas:
        return dict(route='direct' if files else 'full')
    tests = set(BASE_TESTS)
    specs = set()
    for area in areas:
        backend, browser = AREAS[area]
        tests.update(backend)
        specs.update(name + '.spec.ts' for name in browser)
    if 'frontend/src/pages/asr.css' in files:
        specs.add('asr-workspace.spec.ts')
    if any('/i18n/' in path for path in files):
        specs.add('i18n.spec.ts')
    for path in [*(name.split('::')[0] for name in tests), *('frontend/e2e/' + s for s in specs)]:
        if not (ROOT / path).is_file():
            return dict(route='full', reason='missing ' + path)
    return dict(route='quick', backend=sorted(tests), browser=sorted(specs))


def candidate(base: str) -> dict:
    try:
        files = changes(base)
        return select(files, version_edits(base, files))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        return dict(route='full', reason=type(exc).__name__)


def quick() -> dict | None:
    if not (os.getenv('GITHUB_EVENT_NAME') == 'push' and os.getenv('GITHUB_REF_TYPE') == 'branch'
            and os.getenv('GITHUB_REF', '').startswith('refs/heads/ci/quick/')):
        return None
    if git('rev-parse', 'HEAD') != os.getenv('GITHUB_SHA'):
        raise ValueError('Checkout does not match push')
    plan = candidate('refs/remotes/origin/main')
    print('Early CI selection:', plan, flush=True)
    return plan if plan['route'] == 'quick' else None


def browser_filter(specs: list[str]) -> str:
    # Playwright matches the combined project, filename, title and tags.
    return r'@release-smoke|(?:^|[ /\\])(?:' + '|'.join(map(re.escape, specs)) + r')(?= )'


def check_browser_report(report: Path, specs: list[str]) -> None:
    suite = ET.parse(report)
    ran = {Path(case.get('classname', '')).name for case in suite.iter('testcase')
           if case.find('skipped') is None}
    missing = set(specs) - ran
    if missing:
        raise ValueError(f'Missing browser coverage: {sorted(missing)}')
