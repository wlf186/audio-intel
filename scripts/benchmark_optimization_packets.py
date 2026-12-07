"""Measure one complete expression-optimization workflow from an immutable checkout.

Run this script by absolute path with cwd set to the baseline/candidate checkout.
--case is UTF-8 JSON containing request and result from a completed ASR task.
--legacy selects the retired workflow; --integrated selects its verified packet
profile (JSON schema, presence penalty zero).
--saved-profile instead reuses the verified deployment settings. --max-calls
sets the trial's admission cap. --compact opts that isolated profile into the
candidate workflow. --cold-start checks model residency without unloading it.
--model verifies an alternate model on the same endpoint before timing. To
exercise the production workflow, use --saved-profile without experiment flags.
The normal deployment is read only; credentials stay in memory. Each trial owns
an isolated mock-ASR API/database but sends optimization calls to the configured
real model. Linux /proc/self/io includes API shutdown/WAL checkpoint writes;
fixture setup and report writing are excluded. Quality requires separate review.
--resume continues the same paused run and preserves each original receipt;
the aggregate sums phase writes/time and uses the cumulative call ledger.
"""
import argparse
import asyncio
from collections import Counter
import hashlib
from html import unescape
import json
import os
import re
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

root = Path.cwd()
sys.path.insert(0, str(root))
parser = argparse.ArgumentParser()
parser.add_argument('--case', required=True, type=Path, help='UTF-8 JSON with request/result; private data stays in the trial directory')
parser.add_argument('--mode', default='rewrite', choices=('polish', 'rewrite', 'editorial'))
parser.add_argument('--trial', required=True)
parser.add_argument('--analyze-topics', action='store_true', help='Include full recording topic discovery')
parser.add_argument('--allow-dirty', action='store_true', help='Measure an explicitly labelled working tree, checking all Python source hashes before/after')
parser.add_argument('--usage', action='store_true', help='Request streamed token usage on a provider confirmed to support include_usage')
parser.add_argument('--integrated', action='store_true', help='Use the packet candidate profile; omit for the preserved baseline')
parser.add_argument('--legacy', action='store_true', help='Select the maintenance rollback workflow in this trial only')
parser.add_argument('--chapters', action='store_true', help='Run the chronological chapter workflow on the saved provider')
parser.add_argument('--comparison-context', type=int, help='Limit isolated sample runs to the common input/output context')
parser.add_argument('--comparison-output', type=int, help='Limit isolated sample runs to the common output capacity')
parser.add_argument('--profile-id', help='Verified profile in the read-only configuration database')
parser.add_argument('--saved-profile', action='store_true', help='Replay the saved provider configuration, including packet eligibility and output limit')
parser.add_argument('--model', help='Verify another model on the saved endpoint, inside this isolated trial')
parser.add_argument('--compact', action='store_true', help='Opt into the compact workflow in the isolated saved-profile trial')
parser.add_argument('--joint', action='store_true', help='Evaluate joint prose, title and summary packets with risk-based review in the isolated saved profile')
parser.add_argument('--joint-deadline-seconds', type=int, help='Wall-time budget for optional independent review, measured from fresh submission through resumes')
parser.add_argument('--compact-concurrency', type=int, choices=(1, 2, 3, 4), help='Set compact concurrency for this isolated trial')
parser.add_argument('--max-calls', type=int, default=10000, help='Per-run limit including retries (default 10000)')
parser.add_argument('--cold-start', action='store_true', help='Require an Ollama residency probe showing the configured model is unloaded before submission')
parser.add_argument('--observe-residency', action='store_true', help='Record Ollama model residency immediately before a fresh submission when available')
parser.add_argument('--verify-export', action='store_true', help='Download optimized HTML and verify transcript and directory contents on publication')
parser.add_argument('--resume', action='store_true', help='Continue the same paused trial; retain immutable phase receipts and cumulative usage')
parser.add_argument('--configuration-stdin', action='store_true')
parser.add_argument('--configuration-db', type=Path)
parser.add_argument('--frames-dir', type=Path, help='Existing video frames, hard-linked into the isolated job before timing')
parser.add_argument('--output-root', required=True, type=Path)
args = parser.parse_args()
if args.chapters and (not args.saved_profile or args.compact or args.joint or args.legacy):
    parser.error('--chapters requires --saved-profile and its own workflow')
os.environ['AUDIO_INTEL_OPTIMIZATION_CHAPTERS'] = '1' if args.chapters else '0'
if args.joint:
    if args.mode != 'rewrite' or not args.analyze_topics:
        parser.error('--joint requires --mode rewrite and --analyze-topics')
    args.compact = args.verify_export = args.observe_residency = True
if args.joint_deadline_seconds is not None and (not args.joint or args.joint_deadline_seconds < 1):
    parser.error('--joint-deadline-seconds requires --joint and a positive duration')
if args.saved_profile and (args.integrated or args.usage):
    parser.error('--saved-profile preserves the configured packet and usage policies')
if args.model and (not args.saved_profile or args.resume or args.cold_start):
    parser.error('--model needs a fresh --saved-profile run; verification loads the selected model')
if args.compact and not args.saved_profile:
    parser.error('--compact requires --saved-profile')
if args.compact_concurrency and not args.compact:
    parser.error('--compact-concurrency requires --compact')
if not 1 <= args.max_calls <= 2147483647:
    parser.error('--max-calls must be in the supported per-run range')
if args.cold_start and args.resume:
    parser.error('--cold-start measures a fresh submission')
if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', args.trial):
    parser.error('--trial must be a simple ASCII label, at most 128 characters')
if not sys.platform.startswith('linux'):
    parser.error('Physical-write measurement requires Linux /proc/self/io')
if not args.configuration_stdin and not args.configuration_db:
    parser.error('--configuration-db or --configuration-stdin is required')
args.output_root = args.output_root.resolve()
case = json.loads(args.case.read_text(encoding='utf-8'))
if args.configuration_stdin:
    config = json.load(sys.stdin)
else:
    path = args.configuration_db.resolve()
    connection = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
    config = json.loads(connection.execute('SELECT value_json FROM optimization_settings').fetchone()[0])
    if args.profile_id:
        row = connection.execute('SELECT value_json FROM optimization_profiles WHERE id=? AND archived=0', (args.profile_id,)).fetchone()
        if not row or not json.loads(row[0]).get('verified_at'):
            parser.error('Verified profile not found')
        config = {**json.loads(row[0]), 'enabled':config.get('enabled')}
    key = connection.execute('SELECT api_key FROM optimization_credentials WHERE id=? AND base_url=?', (config.get('credential_ref'), config['base_url'])).fetchone()
    config.pop('credential_ref', None)
    config['_api_key'] = key[0] if key else ''
    connection.close()
if not args.saved_profile:
    config.update(enabled=True, max_llm_calls=10000, max_output_tokens=4096)
else:
    if not config.get('enabled'):
        parser.error('--saved-profile requires an enabled provider')
    advanced = config.get('extra_body', {})
    config.setdefault('max_output_tokens', advanced.get('max_completion_tokens', advanced.get('max_tokens', 4096)))
for cap, key in ((args.comparison_context,'context_length'),(args.comparison_output,'max_output_tokens')):
    if cap is not None:
        if not args.saved_profile or not 1024 <= cap <= config[key]:
            parser.error('Common comparison budgets must fit the verified profile')
        config[key] = cap
if args.usage:
    config['extra_body'] = {**config.get('extra_body', {}), 'stream_options': {'include_usage': True}}
if args.integrated:
    config.update(packet_presence_penalty=0, structured_output_mode='json_schema')
elif not args.saved_profile:
    config.pop('packet_presence_penalty', None)
if args.compact:
    config['compact_workflow'] = True
    if args.compact_concurrency:
        config['compact_concurrency'] = args.compact_concurrency
if args.joint:
    config['joint_workflow'] = True
    if args.joint_deadline_seconds is not None:
        config['joint_deadline_seconds'] = args.joint_deadline_seconds
benchmark_key = config.pop('_api_key', '')
benchmark_url = config['base_url']
folder = args.output_root / 'trials' / args.trial
if not folder.resolve().is_relative_to((args.output_root / 'trials').resolve()):
    parser.error('Trial directory must remain inside the output root')
if any(not (folder / name).resolve().is_relative_to(folder.resolve())
       for name in ('data', 'tmp', 'run', 'logs')):
    parser.error('Trial runtime paths must remain inside the trial directory')
prior = None
phase = 0
if args.resume:
    previous = args.output_root / 'measurements' / (args.trial + '.aggregate.json')
    if not previous.exists():
        previous = previous.with_name(args.trial + '.json')
    prior = json.loads(previous.read_text(encoding='utf-8'))
    assert prior['status'] in ('paused', 'measurement_error') and prior['mode'] == args.mode
    if prior.get('analyze_topics', False) != args.analyze_topics:
        parser.error('Resume requires the same topic setting as the original trial')
    if not prior.get('usage', {}).get('run_id') or 'io_delta' not in prior:
        raise RuntimeError('The previous receipt has no measured persisted run to resume')
    phase = len(list(previous.parent.glob(args.trial + '.resume-*.json'))) + 1
    assert (folder / 'data' / 'audio_intel.sqlite3').exists()
elif (folder / 'data' / 'audio_intel.sqlite3').exists():
    raise RuntimeError('Refusing to overwrite a measured trial; resume must retain its original receipt')
os.environ.update(AUDIO_INTEL_LOAD_ENV='0', AUDIO_INTEL_MOCK_MODE='1', AUDIO_INTEL_API_KEY='',
                  AUDIO_INTEL_DATA_DIR=str(folder / 'data'), AUDIO_INTEL_TEMP_DIR=str(folder / 'tmp'),
                  AUDIO_INTEL_RUN_DIR=str(folder / 'run'), AUDIO_INTEL_LOG_DIR=str(folder / 'logs'),
                  AUDIO_INTEL_MIN_FREE_DISK_BYTES='0')
os.environ['AUDIO_INTEL_OPTIMIZATION_LEGACY_WORKFLOW'] = '1' if args.legacy or not args.saved_profile or args.compact else '0'

def git(*arguments):
    return subprocess.check_output(['git', *arguments], cwd=root, text=True).strip()

def source_hashes():
    return {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
            for name in sorted(str(p.relative_to(root)) for p in (root / 'audio_intel').glob('*.py'))}

software_sha, source_before = git('rev-parse', 'HEAD'), source_hashes()
benchmark_sha256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
dirty = bool(git('status', '--porcelain', '--untracked-files=no'))
if dirty and not args.allow_dirty:
    raise RuntimeError('Benchmark source must be committed and immutable')
if args.resume and (prior['software_sha'] != software_sha or
                    prior.get('source_hashes', source_before) != source_before):
    raise RuntimeError('Resume requires the same immutable source checkout')
from fastapi.testclient import TestClient
from audio_intel import api, db, optimization_store as store, optimization_budget as budget

def memory_credential(profile):
    if profile['base_url'] != benchmark_url:
        raise ValueError('Benchmark credential endpoint mismatch')
    return benchmark_key
store.credential = memory_credential
if args.chapters:
    from audio_intel import optimization_engine
    original_streamed = optimization_engine.streamed_text

    async def capture_streamed(*arguments, **kwargs):
        raw = await original_streamed(*arguments, **kwargs)
        with (folder / 'model-responses.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(raw, ensure_ascii=False)+'\n')
        return raw

    optimization_engine.streamed_text = capture_streamed

def io_counters():
    return {line.split(':')[0]: int(line.split(':')[1]) for line in Path('/proc/self/io').read_text().splitlines()}

class ResumeBudgetInsufficient(Exception):
    """The existing run remains paused at its caller-selected budget."""

def model_residency():
    import httpx
    result = {'state': 'unknown', 'observed_at_unix_ns': time.time_ns(), 'digest': None}
    if not benchmark_url.rstrip('/').endswith('/v1'):
        return {**result, 'reason': 'unsupported_endpoint'}
    endpoint = benchmark_url.rstrip('/')[:-3] + '/api/ps'
    headers = {'Authorization': 'Bearer ' + benchmark_key} if benchmark_key else {}
    try:
        response = httpx.get(endpoint, headers=headers, trust_env=config['use_proxy'], timeout=10)
        response.raise_for_status()
        models = response.json()['models']
        if not isinstance(models, list) or any(not isinstance(m, dict) or not (m.get('name') or m.get('model')) for m in models):
            raise ValueError('Invalid Ollama residency response')
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        return {**result, 'reason': type(exc).__name__}
    digest = config.get('model_digest')
    loaded = next((m for m in models if config['model'] in (m.get('name'), m.get('model'))
                   or (digest and digest == m.get('digest'))), None)
    return {**result, 'state': 'resident' if loaded else 'unloaded', 'digest': loaded.get('digest') if loaded else None}

def verify_export(client, job_id, run_id, draft, topic_layout):
    body = {'format': 'html', 'text_version': 'comparison' if draft.get('reading_plan_version') == 3 else 'optimized', 'optimization_id': run_id, 'redact': False}
    if topic_layout:
        body.update(organization='topic', merge_repeated_topics=False)
    response = client.post(f'/api/v1/jobs/{job_id}/transcript-export', json=body)
    response.raise_for_status()
    page = response.text
    directory = re.search(r'<nav\b[^>]*id="directory"[^>]*>(.*?)</nav>', page, flags=re.S)
    links = re.findall(r'href="#([^"]+)"', directory.group(1)) if directory else []
    anchors = set(re.findall(r'\bid="([^"]+)"', page))
    paragraphs = [p['candidate_text'] if p.get('candidate_text') is not None
                  and (p.get('review_details') or {}).get('method') != 'source_restored' else p['text']
                  for p in draft['paragraphs'] if not p.get('omitted')]
    if 'text/html' not in response.headers.get('content-type', '') or not paragraphs:
        raise ValueError('Expected a nonempty optimized HTML transcript')
    if not links or not set(links).issubset(anchors):
        raise ValueError('HTML transcript directory links have missing destinations')
    if topic_layout and draft.get('reading_plan_version') != 3 and 'data-hierarchical="1"' not in directory.group(0):
        raise ValueError('Expected the topic-organized transcript directory')
    rendered = [unescape(text) for text in re.findall(r'<p data-copy="primary">(.*?)</p>', page, re.S)]
    if draft.get('reading_plan_version') == 3:
        rendered = [unescape(text) for text in re.findall(r'<span data-copy="draft">(.*?)</span>', page, re.S)]
        original = ''.join(unescape(t) for t in re.findall(r'<span data-copy="original">(.*?)</span>', page, re.S))
        expected = ''.join(s['text'] for s in case['result']['segments'])
        if ''.join(original.split()) != ''.join(expected.split()):
            raise ValueError('Comparison HTML original differs from the ASR transcript')
        video = case['result'].get('video') or {}
        pictures = sum(bool(scene.get('image')) and scene['id'] not in video.get('export_hidden_scene_ids', [])
                       for scene in video.get('scenes', []))
        if page.count('data:image/jpeg;base64,') != pictures:
            raise ValueError('Comparison HTML gallery differs from visible source frames')
    if not any(p.strip() for p in paragraphs) or Counter(rendered) != Counter(paragraphs):
        raise ValueError('Exported paragraphs differ from the published optimization')
    return {'bytes': len(response.content), 'sha256': hashlib.sha256(response.content).hexdigest(),
            'directory_links': len(links), 'verified_paragraphs': len(paragraphs)}

def verify_joint_insights(run_id, insights):
    from audio_intel import optimization_compact as compact, optimization_joint as joint
    config = store.get(run_id)['config']
    items = compact.catalog(config, store.units(run_id))
    checked = {'title': 0, 'summary': 0}
    excerpts = {'title': 0, 'summary': 0}
    for item in items.values():
        fields = joint.needs(config, item)
        for field, kind in [('title', 'scene'), ('summary', 'group')]:
            if field not in fields:
                continue
            bucket = 'groups' if kind == 'group' else 'blocks' if item[kind].startswith('block_') else 'scenes'
            entry = insights[bucket].get(item[kind], {})
            value = entry.get('title' if kind == 'scene' else 'sentences')
            if entry.get('state') != 'ready' or not value:
                raise ValueError(f'Missing {field} for {item[kind]}')
            if entry.get('generation_method') in ('model', 'model_repair'):
                checked[field] += 1
            elif config.get('joint_workflow_version') == 2 and entry.get('generation_method') == 'source_excerpt':
                source = ''.join(c for c in item['source'].casefold() if c.isalnum())
                for line in [value] if isinstance(value, str) else value:
                    for phrase in line.split(' · '):
                        words = ''.join(c for c in phrase.casefold() if c.isalnum())
                        if not words or words not in source:
                            raise ValueError(f'Untraceable source excerpt for {item[kind]}')
                excerpts[field] += 1
            else:
                raise ValueError(f'Unrecognized {field} source for {item[kind]}')
    return checked, excerpts


def verify_source_coverage(draft, source):
    segments = {s['id']: s for s in source['segments']}
    ranges = {key: [] for key in segments}
    for paragraph in draft['paragraphs']:
        if not paragraph['sources']:
            raise ValueError('Optimized paragraph has no source')
        for ref in paragraph['sources']:
            segment = segments[ref['segment_id']]
            start, end = ref['start_offset'], ref['end_offset']
            if (not 0 <= start <= end <= len(segment['text']) or
                    segment['text'][start:end] != ref['text'] or
                    segment.get('speaker') != paragraph.get('speaker')):
                raise ValueError('Invalid source range or speaker attribution')
            ranges[segment['id']].append((start, end))
    for key, spans in ranges.items():
        text = segments[key]['text']
        previous = 0
        for start, end in sorted(spans):
            if start < previous or text[previous:start].strip():
                raise ValueError('Duplicate or missing source text')
            previous = end
        if text[previous:].strip():
            raise ValueError('Missing final source text')
    return {'segments': len(segments), 'nonblank_segments': sum(bool(s['text'].strip()) for s in segments.values())}

def joint_progress(run_id):
    from collections import Counter
    run = store.get(run_id)
    methods, restorations = Counter(), Counter()
    in_time = independently_reviewed = 0
    deadline = run['config'].get('joint_deadline_seconds')
    for unit in store.units(run_id):
        details = unit.get('review_details') or {}
        if unit.get('review_outcome') in (None, 'pending'):
            continue
        method = details.get('method')
        methods[method or 'unspecified'] += 1
        independently_reviewed += method == 'independent_model' or details.get('independent_model') is True
        if method == 'source_restored':
            restorations[details.get('restoration_reason') or 'generation_guard'] += 1
            elapsed = details.get('restored_elapsed_ms')
            in_time += deadline is not None and elapsed is not None and elapsed <= deadline * 1000
    with db.connect() as connection:
        rows = connection.execute("""SELECT kind,state,generation_method,count(*) FROM optimization_summaries
            WHERE run_id=? GROUP BY kind,state,generation_method""", (run_id,)).fetchall()
    return {'total_units': run['total_units'], 'completed_units': run['completed_units'],
            'review_methods': dict(methods), 'independently_reviewed': independently_reviewed,
            'restoration_reasons': dict(restorations), 'restored_by_deadline': in_time if deadline else None,
            'insight_counts': [dict(kind=k, state=s, method=m, count=n) for k, s, m, n in rows]}

result, run_id, before, started = {}, None, None, None
try:
    if args.resume:
        # A recovery is part of the measured task, including startup/WAL work.
        result['submitted_at_unix_ns'] = prior.get('submitted_at_unix_ns')
        started, before = time.monotonic(), io_counters()
    with TestClient(api.create_app()) as client:
        if args.resume:
            run_id = prior['usage']['run_id']
            run = store.get(run_id)
            keys = ['base_url', 'model', 'use_proxy', 'context_length', 'max_output_tokens',
                    'extra_body', 'structured_output_mode', 'packet_presence_penalty']
            keys.extend(k for k in ('compact_workflow', 'compact_concurrency', 'joint_workflow',
                                    'joint_deadline_seconds') if k in config)
            for key in keys:
                assert run['config'].get(key) == config.get(key), key
            assert run['config']['rewrite_mode'] == args.mode
            job = db.get_job(run['job_id'])
            assert job['request'] == case['request'] and job['result'] == case['result'], 'Fixture changed'
            endpoint = f"/api/v1/jobs/{run['job_id']}/transcript-optimization"
            resumed = client.post(endpoint + '/resume', json={'run_id': run_id, 'max_llm_calls': args.max_calls})
            if resumed.status_code == 409:
                try:
                    problem = resumed.json()
                except ValueError:
                    problem = None
                if isinstance(problem, dict) and problem.get('code') == 'optimization_budget_insufficient':
                    raise ResumeBudgetInsufficient(problem)
            resumed.raise_for_status()
        else:
            if args.model:
                from audio_intel import optimization_engine
                config = asyncio.run(optimization_engine.verify({**config, 'model': args.model}))
            store.save_settings(config)
            job = db.create_job('asr', 'isolated-optimization-research', case['request'])
            if args.frames_dir:
                frame_dir = db.settings.jobs_dir / job['id'] / 'output' / 'frames'
                frame_dir.mkdir(parents=True, exist_ok=True)
                for scene in (case['result'].get('video') or {}).get('scenes', []):
                    name = scene.get('image')
                    if not name:
                        continue
                    if Path(name).name != name or (args.frames_dir / name).is_symlink():
                        raise ValueError('Invalid frame fixture')
                    if not (frame_dir / name).exists():
                        os.link(args.frames_dir / name, frame_dir / name)
            db.update_job(job['id'], state='succeeded', result_json=case['result'])
            endpoint = f"/api/v1/jobs/{job['id']}/transcript-optimization"
            if args.cold_start or args.observe_residency:
                observation = result['provider_residency'] = model_residency()
                if args.cold_start and observation['state'] != 'unloaded':
                    reason = 'already resident' if observation['state'] == 'resident' else 'of unknown residency'
                    raise ValueError('Configured model is ' + reason)
                if observation['state'] != 'unknown':
                    result['model_observed_unloaded'] = observation['state'] == 'unloaded'
            result['submitted_at_unix_ns'] = time.time_ns()
            started, before = time.monotonic(), io_counters()
            created = client.post(endpoint, json={'max_llm_calls': args.max_calls, 'rewrite_mode': args.mode, **({'analyze_topics': True} if args.analyze_topics else {})},
                                  headers={'Idempotency-Key': 'research-' + args.trial})
            created.raise_for_status()
            accepted = created.json()
            run_id = (accepted['candidate'] or accepted['published'])['id']
        snapshot = store.get(run_id)['config']
        production_joint = snapshot.get('joint_workflow_version') == 2
        if args.compact or production_joint:
            if snapshot.get('compact_workflow_version') != 1:
                raise ValueError('This run did not select the requested compact workflow')
            result['compact_workflow_version'] = snapshot['compact_workflow_version']
            result['compact_concurrency'] = snapshot.get('compact_concurrency', 2)
            if args.joint or production_joint:
                if not snapshot.get('joint_workflow_version'):
                    raise ValueError('Run did not select joint workflow')
                result['joint_workflow_version'] = snapshot['joint_workflow_version']
                result['effective_review_deadline_seconds'] = snapshot.get('joint_deadline_seconds')
        previous = -1
        while True:
            response = client.get(endpoint)
            response.raise_for_status()
            status = response.json()
            current = next(item for item in (status['candidate'], status['published']) if item and item['id'] == run_id)
            if current['calls_used'] // 20 != previous:
                previous = current['calls_used'] // 20
                print(json.dumps({'trial': args.trial, 'calls': current['calls_used'],
                                  'units': current['completed_units'], 'state': current['state']}), flush=True)
            if current['published'] and current['state'] == 'succeeded':
                result['publish_phase_seconds'] = time.monotonic() - started
                if args.resume and result.get('submitted_at_unix_ns'):
                    result['publish_seconds'] = (time.time_ns() - result['submitted_at_unix_ns']) / 1e9
                else:
                    result['publish_seconds'] = None if args.resume else result['publish_phase_seconds']
                draft = client.get(endpoint + '/result', params={'run_id': run_id})
                draft.raise_for_status()
                items = client.get(endpoint + '/summaries', params={'run_id': run_id})
                items.raise_for_status()
                result.update(status='succeeded', result=draft.json(), insights=items.json())
                if result['result'].get('run_id') != run_id or not result['result'].get('complete') or result['insights'].get('run_id') != run_id:
                    raise RuntimeError('Published draft or summaries did not match the requested run')
                if args.chapters or result['result'].get('reading_plan_version') == 3:
                    if result['result'].get('reading_plan_version') != 3 or not result['result'].get('chapters'):
                        raise RuntimeError('Expected a published chapter manuscript')
                    result['topics'] = result['result']['topics']
                elif args.analyze_topics:
                    topics = client.get(endpoint + '/topics', params={'run_id': run_id})
                    topics.raise_for_status()
                    result['topics'] = topics.json()
                    if result['topics'].get('run_id') != run_id or result['topics'].get('topic_state') != 'completed':
                        raise RuntimeError('Requested topics were not published for this run')
                if args.verify_export:
                    result['html_export'] = verify_export(client, job['id'], run_id, result['result'], args.analyze_topics)
                    if not args.resume:
                        result['export_ready_seconds'] = time.monotonic() - started
                    elif result.get('submitted_at_unix_ns'):
                        result['export_ready_seconds'] = (time.time_ns() - result['submitted_at_unix_ns']) / 1e9
                    if result['result'].get('reading_plan_version') == 3:
                        import io
                        from docx import Document
                        word = client.post(f"/api/v1/jobs/{job['id']}/transcript-export", json={
                            'format': 'docx', 'text_version': 'comparison', 'optimization_id': run_id, 'redact': False})
                        word.raise_for_status()
                        document = Document(io.BytesIO(word.content))
                        titles = [p.text for p in document.paragraphs]
                        if not all(chapter['title'] in titles for chapter in result['result']['chapters']):
                            raise ValueError('Missing Word chapter headings')
                        video = case['result'].get('video') or {}
                        images = sum(bool(s.get('image')) and s['id'] not in video.get('export_hidden_scene_ids', [])
                                     for s in video.get('scenes', []))
                        if len(document.inline_shapes) != images:
                            raise ValueError('Missing Word gallery frames')
                        result['docx_export'] = {'bytes': len(word.content), 'images': images}
                if args.joint or (production_joint and args.verify_export):
                    models, excerpts = verify_joint_insights(run_id, result['insights'])
                    result.update(model_authored_fields=models, source_excerpt_fields=excerpts)
                    result['source_coverage'] = verify_source_coverage(result['result'], case['result'])
                break
            if current['state'] in ('failed', 'paused'):
                result.update(status=current['state'], error=current.get('error'))
                break
            if time.monotonic() - started > 10800:
                raise TimeoutError('complete-workflow measurement deadline exceeded')
            time.sleep(.15)
        result['usage'] = budget.usage(run_id)
        if args.joint or production_joint:
            result['joint_progress'] = joint_progress(run_id)
except ResumeBudgetInsufficient as exc:
    problem = exc.args[0]
    result.update(status='paused', error=problem.get('detail') or problem['code'],
                  resume_http_status=409, resume_error=problem, usage=budget.usage(run_id))
except Exception as exc:
    result.update(status='measurement_error', error=type(exc).__name__ + ': ' + str(exc)[:500])
    if run_id:
        result['usage'] = budget.usage(run_id)
# Include API background work and closing/checkpointing the WAL keeper.
after = io_counters()
result.update(trial=args.trial, mode=args.mode, fixture_digest=case.get('source_digest') or hashlib.sha256(json.dumps(case, ensure_ascii=False, sort_keys=True).encode()).hexdigest(),
              benchmark_sha256=benchmark_sha256,
              software_sha=software_sha, dirty=dirty, analyze_topics=args.analyze_topics, source_hashes=source_before, model=config['model'], quality_assessment='unassessed',
              saved_profile=args.saved_profile, compact=args.compact, joint=args.joint, max_calls=args.max_calls,
              legacy_workflow=(os.environ['AUDIO_INTEL_OPTIMIZATION_LEGACY_WORKFLOW'] == '1'),
              joint_deadline_seconds=args.joint_deadline_seconds,
              cold_start_requested=args.cold_start, model_digest=config.get('model_digest'),
              context_length=config.get('context_length'), max_output_tokens=config['max_output_tokens'],
              structured_output_mode=config.get('structured_output_mode'),
              packet_presence_penalty=config.get('packet_presence_penalty'),
              extra_body=config.get('extra_body', {}), seconds=time.monotonic()-started if started else None)
if before:
    result['io_delta'] = {key: after[key] - before[key] for key in after}
    result['storage_write_bytes'] = result['io_delta']['write_bytes'] - result['io_delta']['cancelled_write_bytes']
import resource
result['peak_rss_bytes'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
result['phase'] = phase
previous_calls = prior['usage']['calls_used'] if prior else 0
result['calls_in_phase'] = result.get('usage', {}).get('calls_used', previous_calls) - previous_calls
if source_hashes() != source_before or git('rev-parse', 'HEAD') != software_sha:
    result['status'] = 'invalid_source_mutation'
output = args.output_root / 'measurements' / (args.trial + ('.resume-' + str(phase) if args.resume else '') + '.json')
output.parent.mkdir(parents=True, exist_ok=True)
assert not output.exists()
output.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
if args.resume and 'io_delta' in result and 'usage' in result:
    aggregate = {**result, 'seconds': prior['seconds'] + result['seconds'],
                 'storage_write_bytes': prior['storage_write_bytes'] + result['storage_write_bytes'],
                 'io_delta': {key: prior['io_delta'].get(key, 0) + value for key, value in result['io_delta'].items()},
                 'phases': prior.get('phases', [args.trial + '.json']) + [output.name],
                 'initial_interruption': prior.get('initial_interruption', prior.get('error')),
                 'measurement_note': 'Cumulative ledger calls; summed active phase times and all physical writes; engineering idle between phases excluded.'}
    aggregate['last_phase_calls'] = aggregate.pop('calls_in_phase')
    assert aggregate['usage']['calls_used'] >= prior['usage']['calls_used']
    output.with_name(args.trial + '.aggregate.json').write_text(json.dumps(aggregate, ensure_ascii=False), encoding='utf-8')
print(json.dumps({'trial': args.trial, 'status': result['status'], 'seconds': result.get('seconds'),
                  'calls': result.get('usage', {}).get('calls_used'), 'write_bytes': result.get('storage_write_bytes')}), flush=True)
sys.exit(0 if result['status'] == 'succeeded' else 1)
