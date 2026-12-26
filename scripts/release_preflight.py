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

from scripts.ci_selection import ROOT, changes, git, select, version_edits

PNPM = ['pnpm@10.34.5', '--dir', 'frontend']


def selection(files: list[str], version_files: set[str]) -> dict[str, Any]:
    plan = select(files, version_files)
    route = plan['route']
    backend = {'tests/test_version.py', 'tests/test_documentation.py', 'tests/test_api_docs.py',
               'tests/test_api_quickstart.py', 'tests/test_dependency_audit.py', 'tests/test_ci_workflows.py'}
    backend.update(plan.get('backend', []))
    browser = set(plan.get('browser', []))
    if any('/i18n/' in path for path in files):
        browser.add('i18n.spec.ts')
    if any(path.endswith('.css') for path in files):
        browser.update({'workbench-layout.spec.ts', 'desktop-reading-layout.spec.ts'})
    full = route == 'full'
    return dict(route=route, risk={'direct': 'normal', 'quick': 'mapped', 'full': 'high'}[route],
                reasons=[plan['reason']] if 'reason' in plan else [], files=files,
                backend=[] if full else sorted(backend), browser=[] if full else sorted(browser), full=full)


def risk(base: str) -> dict[str, Any]:
    if git('status', '--porcelain'):
        raise ValueError('Risk assessment requires a clean candidate')
    files = changes(base)
    versions = version_edits(base, files)
    plan = selection(files, versions)
    plan['base_sha'] = git('rev-parse', '--verify', '--end-of-options', base + '^{commit}')
    plan['changed_inputs'] = [path for path in files if path not in versions and path.startswith((
        'requirements', 'frontend/pnpm-lock', 'frontend/package.json', 'docs/dependency-exceptions',
        'scripts/audit_dependencies', 'scripts/lock_dependencies', 'scripts/bootstrap',
        'audio_intel/model_manifest', '.github/workflows/dependency-'))]
    return plan


def latest_security_audit() -> dict:
    # This is a warning only. Always run the audit against the actual candidate.
    from scripts.release_ci import api, epoch
    try:
        runs = api('actions/workflows/dependency-security.yml/runs?event=schedule&branch=main&per_page=1')['workflow_runs']
        if runs:
            last = runs[0]
            age = time.time() - epoch(last['created_at'])
            return dict(result=last['conclusion'] or last['status'], sha=last['head_sha'],
                        url=last['html_url'], created_at=last['created_at'], stale=not 0 <= age <= 36*3600)
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError):
        pass
    return dict(result='unavailable')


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
                specs = plan['browser']
                if any(not (folder/'frontend/e2e'/name).is_file() for name in specs):
                    raise ValueError('Related browser tests missing')
                if specs:
                    run('related', corepack, *PNPM, 'test:e2e', *specs, '--grep-invert', '@release-smoke')
        finally:
            run('stop', service, 'stop', 'all')
        if git('rev-parse', 'HEAD') != sha or git('status', '--porcelain'):
            raise ValueError('Candidate changed during checks')
    return timings
