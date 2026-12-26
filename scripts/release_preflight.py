"""Candidate selection and isolated checks for a clean local commit."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import time
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PNPM = ['pnpm@10.34.5', '--dir', 'frontend']
SAFE = re.compile(r'^(?:docs/(?!dependency-exceptions\.json).+\.md|README(?:_CN)?\.md|frontend/src/(?:i18n/locales/(?:en-US|zh-CN)\.json|.+\.css))$')
# Test selection is independent of merge risk. Unknown runtime changes get full coverage.
AREAS = {
    'document': (['tests/test_documents.py'], ['document', 'tts-workspace']),
    'tts': (['tests/test_auth_models.py', 'tests/test_tts_generation_guard.py', 'tests/test_reference_ranges.py'], ['tts-', 'document', 'app.spec']),
    'asr': (['tests/test_asr_resources.py'], ['asr-', 'app.spec', 'results-timeline']),
    'auth': (['tests/test_auth_models.py'], ['app.spec']),
    'job': (['tests/test_jobs.py', 'tests/test_events.py', 'tests/test_worker.py'], ['app.spec', 'tts-workspace', 'asr-workspace']),
    'worker': (['tests/test_worker.py', 'tests/test_events.py'], ['app.spec']),
    'api': (['tests/test_api.py', 'tests/test_auth_models.py'], ['app.spec']),
    'layout': ([], ['desktop-reading-layout', 'design-system', 'app.spec']),
    'i18n': (['tests/test_documentation.py'], ['i18n', 'app.spec']),
}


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
        old.pop('version')
        new.pop('version')
        return old == new
    pattern = r'(?m)^RELEASE_VERSION = "\d+\.\d+\.\d+"$'
    return re.sub(pattern, '', original) == re.sub(pattern, '', current)


def selection(files: list[str], version_files: set[str]) -> dict[str, Any]:
    high, browser = [], {'@release-smoke'}
    backend = {'tests/test_version.py', 'tests/test_documentation.py', 'tests/test_api_docs.py',
               'tests/test_api_quickstart.py', 'tests/test_dependency_audit.py', 'tests/test_ci_workflows.py'}
    full = False
    for path in files:
        if path in version_files or SAFE.fullmatch(path) and path.endswith('.md'):
            continue
        if not SAFE.fullmatch(path):
            high.append(path)
        if path.startswith(('scripts/release_', '.github/workflows/', 'scripts/ci_tests.', 'scripts/windows_test_')):
            backend.add('tests/test_release_checks.py')
            continue
        if path.startswith('tests/') and path.endswith('.py') and (ROOT / path).is_file():
            backend.add(path)
            continue
        if path.startswith('frontend/e2e/') and path.endswith('.spec.ts') and (ROOT / path).is_file():
            browser.add(Path(path).name)
            continue
        matched = False
        for key, (tests, patterns) in AREAS.items():
            if key in path.lower():
                matched = True
                backend.update(tests)
                browser.update(patterns)
        if not matched or path in ('audio_intel/api.py', 'audio_intel/db.py') or path.startswith('frontend/src/lib/'):
            full = True
    return dict(risk='high' if high else 'normal', reasons=high, files=files,
                backend=[] if full else sorted(backend), browser=[] if full else sorted(browser), full=full)


def risk(base: str) -> dict[str, Any]:
    if git('status', '--porcelain'):
        raise ValueError('Risk assessment requires a clean candidate')
    files = changes(base)
    versions = {p for p in files if p in ('frontend/package.json', 'audio_intel/version.py') and version_only(base, p)}
    return selection(files, versions)


def version() -> str:
    package = json.loads((ROOT/'frontend/package.json').read_text(encoding='utf-8'))
    value = package['version']
    if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', value) or not re.search(
        rf'(?m)^RELEASE_VERSION = "{re.escape(value)}"$', (ROOT/'audio_intel/version.py').read_text(encoding='utf-8')
    ):
        raise ValueError('Inconsistent Python/frontend version')
    return value


def check_candidate(tag: str, backup: str) -> None:
    if tag != 'v' + version() or git('status', '--porcelain'):
        raise ValueError('Require clean candidate and matching version')
    if git('tag', '--list', tag):
        raise ValueError('Tag already exists locally. Inspect publication history.')
    from scripts.release_ci import api
    if any(
        ref['ref'] == 'refs/tags/' + tag for ref in api('git/matching-refs/tags/' + tag)
    ):
        raise ValueError('Remote tag exists. Use documented recovery.')
    notes = (ROOT/'docs/UPGRADE.md').read_text(encoding='utf-8')
    section = next((part for part in notes.split('\n## ') if re.search(rf'{re.escape(tag)}(?![.0-9])', part.split('\n')[0])), '')
    required = {'none': r'无需(?:数据)?迁移|无数据迁移|no (?:data )?migration', 'database': 'SQLite',
                'files': r'文件|files?'}
    if not re.search(required[backup], section, re.I):
        raise ValueError('Check version-specific upgrade notes and declared migration scope')


def isolated_checks(plan: dict[str, Any]) -> dict[str, float]:
    root = ROOT/'tmp'
    root.mkdir(exist_ok=True)
    timings = {}
    with tempfile.TemporaryDirectory(dir=root, prefix='preflight-') as workspace:
        folder = Path(workspace)
        env = {k: v for k, v in os.environ.items() if not k.startswith(('AUDIO_INTEL_', 'GIT_'))
               and k not in ('GHTK_AUIN', 'GH_TOKEN', 'GITHUB_TOKEN', 'PYTHONPATH', 'DOCUMENT_TEST_URL')}
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        url = f'http://127.0.0.1:{port}'
        env.update(AUDIO_INTEL_LOAD_ENV='0', AUDIO_INTEL_MOCK_MODE='1', AUDIO_INTEL_HOST='127.0.0.1',
                   AUDIO_INTEL_PORT=str(port), AUDIO_INTEL_TEST_BASE_URL=url, AUDIO_INTEL_URL=url)
        for key in ('DATA', 'RUN', 'LOG', 'TEMP', 'CACHE', 'MODELS'):
            env[f'AUDIO_INTEL_{key}_DIR'] = str(folder / key.lower())

        def run(label: str, *cmd: str) -> None:
            start = time.monotonic()
            subprocess.run(cmd, cwd=folder, env=env, check=True)
            timings[label] = round(time.monotonic() - start, 2)

        sha = git('rev-parse', 'HEAD')
        run('clone', 'git', 'clone', '--quiet', '--no-checkout', '--local', str(ROOT), '.')
        run('checkout', 'git', 'checkout', '--quiet', '--detach', sha)
        tag = 'v' + version()
        run('temporary-tag', 'git', 'tag', tag, sha)
        env.update(GITHUB_SHA=sha, GITHUB_REF_TYPE='tag', GITHUB_REF_NAME=tag)
        win = os.name == 'nt'
        service = str(folder / ('service.cmd' if win else 'service.sh'))
        py = str(folder / ('.runtime/api/Scripts/python.exe' if win else '.runtime/api/bin/python'))
        run('build', service, 'setup', 'api')
        run('locks', py, 'scripts/lock_dependencies.py', '--check')
        uv = str(folder / ('.runtime/bin/uv.exe' if win else '.runtime/bin/uv'))
        run('audit', uv, 'run', '--no-project', '--python', py, '--with', 'pip-audit==2.10.1',
            'python', 'scripts/audit_dependencies.py')
        run('backend', py, '-m', 'pytest', '-q', *plan['backend'])
        corepack = shutil.which('corepack') or 'corepack'
        run('chromium', corepack, *PNPM, 'exec', 'playwright', 'install', 'chromium')
        try:
            run('start', service, 'start', 'all')
            run('smoke', py, 'scripts/smoke_test.py')
            run('versions', py, 'scripts/release_checks.py', 'live')
            if plan['full']:
                run('browser', corepack, *PNPM, 'test:e2e')
            else:
                run('browser', corepack, *PNPM, 'test:e2e', '--grep', '@release-smoke')
                names = plan['browser']
                specs = [p.name for p in (folder/'frontend/e2e').glob('*.spec.ts') if any(n in p.name for n in names)]
                if not specs and set(names) != {'@release-smoke'}:
                    raise ValueError('Related browser tests did not match any spec')
                if specs:
                    run('related', corepack, *PNPM, 'test:e2e', *sorted(specs), '--grep-invert', '@release-smoke')
        finally:
            run('stop', service, 'stop', 'all')
        if git('rev-parse', 'HEAD') != sha or git('status', '--porcelain'):
            raise ValueError('Candidate changed during checks')
    return timings
