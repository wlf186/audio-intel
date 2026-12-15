"""Select early feedback for a push to ci/quick/**. Unknown changes get full CI."""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
import xml.etree.ElementTree as ET

from scripts.release_preflight import ROOT, SAFE, changes, git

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


def select(files: list[str]) -> dict:
    areas = set()
    for path in files:
        if SAFE.fullmatch(path):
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
        return select(changes(base))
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
