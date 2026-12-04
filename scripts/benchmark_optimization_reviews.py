#!/usr/bin/env python3
"""Measure packet-v1, compact and selective joint reviews on identical fixed synthetic candidates.

Loads the verified provider configuration from a read-only SQLite connection. The
production processors review fixed candidates in a fresh temporary database.
Keeps only source fingerprints, per-case verdicts, retries, coverage and timing
in the report. Run the script from the checkout whose code should be measured.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time

ROOT = Path.cwd()
sys.path.insert(0, str(ROOT))
from scripts.evaluate_optimization import load_corpus


def fingerprints() -> dict:
    files = sorted((ROOT / 'audio_intel').glob('*.py'))
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in files}


def matrix(expected: dict[str, str], outcomes: dict[str, str]) -> dict:
    labels = ('pass', 'fact', 'uncertain', 'unavailable', 'missing')
    counts = Counter((gold, outcomes.get(key, 'missing')) for key, gold in expected.items())
    return {gold: {label: counts[gold, label] for label in labels} for gold in ('pass', 'fact')}


def saved_configuration(path: Path) -> tuple[dict, str]:
    with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as conn:
        profile = json.loads(conn.execute('SELECT value_json FROM optimization_settings').fetchone()[0])
        ref = profile.pop('credential_ref', None)
        key = conn.execute('SELECT api_key FROM optimization_credentials WHERE id=? AND base_url=?',
                           (ref, profile['base_url'])).fetchone()
    if not profile.get('enabled') or profile.get('structured_output_mode') != 'json_schema':
        raise ValueError('The benchmark requires an enabled and verified JSON-schema connection')
    return profile, key[0] if key else ''


async def trial(profile: dict, cases: list[dict], policy_name: str, repeat: int, min_free: int = 0) -> dict:
    from audio_intel import db, optimization_api as routes, optimization_budget as budget
    from audio_intel import optimization_compact as compact, optimization_engine as engine
    from audio_intel import optimization_packet_policy as packet_policy
    from audio_intel import optimization_packet_store as checkpoints, optimization_packets as packets
    from audio_intel import optimization_store as store
    from audio_intel.optimization_sources import source_groups

    units = []
    for n, case in enumerate(cases):
        original = source_groups({'segments': case['source_segments']})
        if len(original) != 1:
            raise ValueError('Corpus input must represent one intact source unit')
        unit = {**original[0], 'id': f'g{n}', 'reading_block_id': f'block_{n}'}
        unit['_parts'] = [{**unit, 'start_offset': 0, 'end_offset': len(unit['original_text']), 'forced_after': False}]
        units.append(unit)
    hotwords = list(dict.fromkeys(t for case in cases for t in case['hotwords']))
    config = {**profile, 'rewrite_mode': 'rewrite', 'prompt_version': engine.PROMPT_VERSION,
              'summary_version': 2, 'source_assignment_version': 2, 'max_llm_calls': 1000,
              'budget_policy_version': 1, 'summary_scene_ids': [u['reading_block_id'] for u in units],
              'packet_joint': False, 'call_estimate': {}}
    config.pop('joint_workflow_version', None)
    config.pop('compact_workflow_version', None)
    config.pop('compact_workflow', None)
    # This challenge injects identical pre-generated candidates into three
    # frozen review algorithms, independent of the normal submission policy.
    packet_policy.configure_legacy(config)
    if config.get('packet_version') != 1:
        raise ValueError('Verified packet-v1 model profile is required for a paired comparison')
    # Seed the same immutable post-freeze source, candidate and pending insight ledger.
    # No topic or generation requests enter this independent-review challenge.
    parent = db.create_job('asr', 'fixed synthetic review challenge', {})
    db.update_job(parent['id'], state='succeeded', result_json={'segments': []})
    run, _ = store.create(parent['id'], 'fixed-review', False, config, 'synthetic-fixed-candidates',
                          hotwords, units, min_free)
    if policy_name == 'compact':
        config.update(compact_workflow_version=1)
        plan = compact.prepare(config, units, hotwords)
        with db.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            conn.execute('UPDATE transcript_optimizations SET config_json=? WHERE id=?', (store.encode(config), run))
            conn.execute('DELETE FROM optimization_packet_nodes WHERE run_id=?', (run,))
            conn.executemany('INSERT INTO optimization_packet_nodes VALUES(?,?,?,?)',
                             [(run, stage, index, store.encode(ids)) for index, (stage, ids) in enumerate(plan)])
            conn.commit()
    store.transition(run, 'running', ('queued',))
    checkpoints.generation(run, [(i, case['review_candidate'], 'model') for i, case in enumerate(cases)])
    manager = routes.Manager(db.settings)
    started = time.monotonic()
    failure = None
    try:
        if policy_name == 'joint':
            from audio_intel import optimization_joint_runner as runner
            checkpoints.begin_workflow_checks(run)
            await runner.review_candidates(manager, run, config, store.units(run), hotwords,
                                           config.get('compact_concurrency', 2),
                                           lambda: budget.COMPACT_CALL_LIMIT - checkpoints.call_count(run))
            if store.get(run)['review_state'] != 'completed':
                raise ValueError('Incomplete fixed candidate review')
        elif policy_name == 'compact':
            await compact.execute(manager, run)
        else:
            await packets.Processor(manager, run).execute()
        if policy_name != 'joint' and not store.publish(run):
            raise ValueError('Incomplete review publication')
    except Exception as exc:
        failure = type(exc).__name__
    elapsed = time.monotonic() - started
    measured = store.units(run)
    outcomes = {c['id']: item['review_outcome'] if item['review_outcome'] not in (None, 'pending') else 'missing'
                for c, item in zip(cases, measured, strict=True)}
    # Compare the judgment on the supplied candidate, before any evidence-based
    # restoration. A restored candidate cannot improve detection by being called
    # a pass on the final, different string.
    raw = {c['id']: (u.get('review_details') or {}).get('candidate_outcome', outcomes[c['id']])
           for c, u in zip(cases, measured, strict=True)}
    provenance = Counter((u.get('review_details') or {}).get('method', 'legacy') for u in measured)
    expected = {case['id']: case['expected_review'] for case in cases}
    independent = {c['id']: (u.get('review_details') or {}).get('independent_verdict')
                   for c, u in zip(cases, measured, strict=True)}
    usage = budget.usage(run)
    return {'policy': policy_name, 'repeat': repeat, 'cases': len(cases), 'error_type': failure,
            'seconds': round(elapsed, 3), 'calls': usage['calls_used'], 'stages': usage['stages'],
            'token_usage': usage['token_usage'], 'matrix': matrix(expected, raw), 'outcomes': raw,
            'final_outcome_matrix': matrix(expected, outcomes), 'methods': dict(provenance),
            'independent_outcomes': independent,
            'independent_matrix': matrix(expected, {k: v for k, v in independent.items() if v is not None}),
            'independent_verdicts': sum(bool((u.get('review_details') or {}).get('independent_model')) for u in measured),
            'restored_candidates': sum(c['review_candidate'] != u['text'] for c, u in zip(cases, measured, strict=True))}


def audit_passes(path: Path) -> dict:
    """Replay the local post-review veto only against recorded accepted decisions."""
    from audio_intel import optimization_joint_claims as claims, optimization_joint_runner as runner
    from audio_intel.optimization_sources import source_groups
    record = json.loads(path.read_text(encoding='utf-8'))
    trials = []
    for row in record['trials']:
        if row['policy'] != 'joint' or row['error_type'] is not None or not record['source_unchanged']:
            raise ValueError('An intact, completed joint fixed-challenge report is required')
        if row['corpus'] not in ('optimization_quality', 'optimization_quality_long'):
            raise ValueError('Unknown challenge corpus')
        file = ROOT / 'tests/fixtures' / (row['corpus'] + '.json')
        if hashlib.sha256(file.read_bytes()).hexdigest() != row['corpus_sha256']:
            raise ValueError('Fixed review corpus changed')
        cases = load_corpus(file)['cases']
        units = [{**source_groups({'segments': c['source_segments']})[0], 'text': c['review_candidate']} for c in cases]
        expected = {c['id']: c['expected_review'] for c in cases}
        outcomes = dict(row['outcomes'])
        if outcomes.keys() != expected.keys():
            raise ValueError('Incomplete recorded outcomes')
        affected = {}
        context = runner.review_context(units)
        for review in runner.review_rows(units, [], context):
            i = int(review['id'])
            key = cases[i]['id']
            if outcomes[key] == 'pass' and (reason := claims.concern(review['original_text'], review['candidate'])):
                checked = runner.resolve_review(review, units[i], {'verdict': 'pass'}, context)
                if checked['details']['method'] != 'source_restored' or claims.concern(review['original_text'], checked['restored_text']):
                    raise ValueError('Local veto did not produce a grounded source restoration')
                outcomes[key] = checked['details']['candidate_outcome']
                affected[key] = reason
        trials.append({'corpus': row['corpus'], 'repeat': row['repeat'], 'cases': len(cases),
                       'prior_matrix': row['matrix'], 'matrix': matrix(expected, outcomes),
                       'vetoed_passes': affected, 'previous_model_calls': row['calls']})
    return {'audit': 'offline_post_review_veto', 'new_model_calls': 0, 'input_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'guard_sha256': hashlib.sha256(Path(claims.__file__).read_bytes()).hexdigest(), 'trials': trials}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group(required=True)
    inputs.add_argument('--configuration-db', type=Path)
    inputs.add_argument('--audit-passes', type=Path, help='Offline replay of a previous real joint-challenge report')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--policy', choices=('both', 'v1', 'compact', 'joint', 'all'), default='both')
    parser.add_argument('--repeats', type=int, default=1)
    args = parser.parse_args()
    if args.repeats < 1 or args.output.exists():
        parser.error('Use a positive repeat count and a new output file')
    if args.audit_passes:
        report = audit_passes(args.audit_passes)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open('x', encoding='utf-8') as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
        return
    original, key = saved_configuration(args.configuration_db)
    policies = {'both': ['v1', 'compact'], 'all': ['v1', 'compact', 'joint']}.get(args.policy, [args.policy])
    before = fingerprints()
    report = {'source_sha256': before, 'benchmark_sha256': hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
              'model': original['model'], 'context_length': original.get('context_length'),
              'max_output_tokens': original.get('max_output_tokens'), 'structured_output_mode': original.get('structured_output_mode'),
              'created_at': datetime.now(timezone.utc).isoformat(), 'trials': []}
    with tempfile.TemporaryDirectory(prefix='audio-intel-review-') as temp:
        os.environ.update(AUDIO_INTEL_LOAD_ENV='0', AUDIO_INTEL_API_KEY='', AUDIO_INTEL_MOCK_MODE='1',
                          AUDIO_INTEL_DATA_DIR=temp + '/data', AUDIO_INTEL_TEMP_DIR=temp + '/tmp',
                          AUDIO_INTEL_RUN_DIR=temp + '/run', AUDIO_INTEL_LOG_DIR=temp + '/logs')
        from audio_intel import db, optimization_store as store
        db.settings.ensure_directories()
        db.init_db()
        def credential(profile):
            if profile['base_url'] != original['base_url']:
                raise ValueError('Benchmark endpoint mismatch')
            return key
        store.credential = credential
        for repeat in range(1, args.repeats + 1):
            for corpus in ('optimization_quality', 'optimization_quality_long'):
                file = ROOT / 'tests/fixtures' / (corpus + '.json')
                # Avoid leaking the fixture's category ordering into one policy's packets.
                cases = sorted(load_corpus(file)['cases'],
                               key=lambda c: hashlib.sha256(('review-v1:' + c['id']).encode()).digest())
                for name in policies:
                    row = asyncio.run(trial(original, cases, name, repeat))
                    row.update(corpus=corpus, corpus_sha256=hashlib.sha256(file.read_bytes()).hexdigest())
                    report['trials'].append(row)
                    print(json.dumps({k: row[k] for k in ('corpus', 'policy', 'repeat', 'cases', 'calls', 'seconds', 'matrix', 'error_type')}), flush=True)
    report['source_unchanged'] = before == fingerprints()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    if not report['source_unchanged']:
        raise RuntimeError('Runtime source changed during measurement')


if __name__ == '__main__':
    main()
