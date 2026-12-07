"""Durable per-run call limits and deterministic, model-free admission estimates."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
import json
import math
import time
from functools import wraps

from fastapi import HTTPException

from . import db

# Kept for the deprecated field on the connection settings API.
LEGACY_SETTINGS_LIMIT = 100
CALL_BUDGET_CAPABILITY = {'supported': True, 'default_policy': 'per_run_estimate', 'default_limit': None,
                          'counts_failed_attempts': True, 'temporary_override': True}
# Only unrecorded historical runs retain the old estimate fallback.
LEGACY_LIMIT = 300
DEFAULT_OUTPUT = 4096
COMPACT_CALL_LIMIT = 45
_scope: ContextVar[tuple[str, str, str | None] | None] = ContextVar('optimization_call_scope', default=None)


class BudgetExhausted(Exception):
    """Must propagate past model fallback handlers without publishing a draft."""


def migrate(c):
    columns = {r[1] for r in c.execute('PRAGMA table_info(transcript_optimizations)')}
    for name, declaration in {'calls_limit': 'INTEGER', 'calls_used': 'INTEGER NOT NULL DEFAULT 0',
                              'estimate_json': 'TEXT', 'budget_error': 'TEXT'}.items():
        if name not in columns:
            c.execute(f'ALTER TABLE transcript_optimizations ADD COLUMN {name} {declaration}')
    c.execute('''CREATE TABLE IF NOT EXISTS optimization_calls (
        id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES transcript_optimizations(id) ON DELETE CASCADE,
        stage TEXT NOT NULL, state TEXT NOT NULL, error TEXT, created_at TEXT NOT NULL, finished_at TEXT
    )''')
    c.execute('''CREATE TABLE IF NOT EXISTS optimization_budget_retries (
        job_id TEXT NOT NULL, key_hash TEXT NOT NULL, run_id TEXT NOT NULL REFERENCES transcript_optimizations(id) ON DELETE CASCADE,
        max_calls INTEGER, PRIMARY KEY(job_id,key_hash))''')
    c.execute('CREATE INDEX IF NOT EXISTS idx_optimization_calls_run ON optimization_calls(run_id,id)')
    c.execute('UPDATE schema_meta SET version=24 WHERE version<24')


def migrate_usage(c):
    for table, fields in (
        ('transcript_optimizations', {'active_ms': 'INTEGER', 'active_since': 'TEXT',
                                      'timing_partial': 'INTEGER NOT NULL DEFAULT 0'}),
        ('optimization_calls', {'total_tokens': 'INTEGER'}),
    ):
        columns = {row[1] for row in c.execute(f'PRAGMA table_info({table})')}
        for name, declaration in fields.items():
            if name not in columns:
                c.execute(f'ALTER TABLE {table} ADD COLUMN {name} {declaration}')
    c.execute('UPDATE schema_meta SET version=27 WHERE version<27')


def elapsed_ms(start: str, end: str) -> int:
    return max(0, round((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() * 1000))


@contextmanager
def processing_time(run_id: str):
    """One interval per manager dispatch, including published-draft follow-up work."""
    with db.connect() as c:
        c.execute('''UPDATE transcript_optimizations SET active_since=?, timing_partial=(timing_partial OR active_ms IS NULL),
                     active_ms=coalesce(active_ms,0) WHERE id=?''', (db.utcnow(), run_id))
    started = time.monotonic()
    try:
        yield
    finally:
        duration = round((time.monotonic() - started) * 1000)
        with db.connect() as c:
            c.execute('''UPDATE transcript_optimizations SET active_ms=active_ms+?,active_since=NULL,
                         revision=revision+1 WHERE id=? AND active_since IS NOT NULL''', (duration, run_id))


def recover_processing(c):
    """After a crash only charge time up to the last durable sign of work."""
    for row in c.execute('''SELECT id,active_since,updated_at,
                            (SELECT max(coalesce(finished_at,created_at)) FROM optimization_calls
                             WHERE run_id=r.id) AS last_call
                            FROM transcript_optimizations r WHERE active_since IS NOT NULL''').fetchall():
        last = max(row['updated_at'], row['last_call'] or row['active_since'])
        c.execute('''UPDATE transcript_optimizations SET active_ms=active_ms+?,active_since=NULL,
                     timing_partial=1,revision=revision+1 WHERE id=?''',
                  (elapsed_ms(row['active_since'], last), row['id']))
    c.execute("UPDATE optimization_calls SET state='interrupted' WHERE state='started'")


@contextmanager
def scope(run_id: str, stage: str, node_key: str | None = None):
    token = _scope.set((run_id, stage, node_key))
    try:
        yield
    finally:
        _scope.reset(token)


def tracked(stage):
    def decorate(function):
        @wraps(function)
        async def wrapped(self, run_id, *args, **kwargs):
            with scope(run_id, stage):
                return await function(self, run_id, *args, **kwargs)
        return wrapped
    return decorate


def reserve() -> int | None:
    value = _scope.get()
    if value is None:
        return None
    run_id, stage, node_key = value
    with db.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT calls_limit,calls_used,state,summary_state,topic_state FROM transcript_optimizations WHERE id=?', (run_id,)).fetchone()
        if row is None or not (row['state'] == 'running' or row['state'] == 'succeeded' and (row['summary_state'] == 'running' or row['topic_state'] == 'running')):
            import asyncio
            raise asyncio.CancelledError()
        # Legacy runs have no reliable starting count and retain their snapshots.
        if row['calls_limit'] is None:
            return None
        if row['calls_used'] >= row['calls_limit']:
            raise BudgetExhausted('本次调用预算已用完，请调高本次总预算后继续 / Call budget exhausted; raise this run limit and resume')
        c.execute('UPDATE transcript_optimizations SET calls_used=calls_used+1,revision=revision+1,updated_at=? WHERE id=?', (db.utcnow(), run_id))
        if node_key is None:
            call_id = c.execute("INSERT INTO optimization_calls(run_id,stage,state,created_at) VALUES(?,?,'started',?)", (run_id, stage, db.utcnow())).lastrowid
        else:
            call_id = c.execute("INSERT INTO optimization_calls(run_id,stage,node_key,state,created_at) VALUES(?,?,?,'started',?)", (run_id, stage, node_key, db.utcnow())).lastrowid
        c.commit()
    return call_id


def finish(call_id: int | None, error: BaseException | None, usage: dict | None = None):
    if call_id is not None:
        with db.connect() as c:
            c.execute('UPDATE optimization_calls SET state=?,error=?,finished_at=?,prompt_tokens=?,completion_tokens=?,total_tokens=?,request_bytes=?,response_bytes=? WHERE id=?',
                      ('completed' if error is None else 'interrupted' if isinstance(error, BaseException) and not isinstance(error, Exception) else 'failed',
                       type(error).__name__ if error else None, db.utcnow(), *((usage or {}).get(k) for k in ('prompt_tokens','completion_tokens','total_tokens','request_bytes','response_bytes')), call_id))


def pause(run_id: str):
    with db.connect() as c:
        row = c.execute("""UPDATE transcript_optimizations SET budget_error='exhausted',
            error=CASE WHEN json_extract(config_json,'$.compact_workflow_version')=1
                            AND coalesce(json_extract(config_json,'$.joint_workflow_version'),0)<2 AND calls_limit>=?
                       THEN ? ELSE ? END,
            state=CASE WHEN published=0 THEN 'paused' ELSE state END,
            summary_state=CASE WHEN summary_state='running' THEN 'paused' ELSE summary_state END,
            topic_state=CASE WHEN topic_state='running' THEN 'paused' ELSE topic_state END,
            revision=revision+1,updated_at=? WHERE id=? RETURNING published""",
                  (COMPACT_CALL_LIMIT, '已达到紧凑流程调用上限 / Compact workflow call limit reached',
                   '本次调用预算已用完，请调整本次预算并继续 / Call budget exhausted; raise this run limit and resume',
                   db.utcnow(), run_id)).fetchone()
    if row and not row['published']:
        from .optimization_rollout import outcome
        outcome(run_id, 'paused')


def usage(run_id: str) -> dict:
    with db.connect() as c:
        c.execute('BEGIN')
        r = c.execute('SELECT calls_limit,calls_used,estimate_json,active_since,active_ms,timing_partial FROM transcript_optimizations WHERE id=?', (run_id,)).fetchone()
        if r is None:
            raise HTTPException(404, 'Optimization not found')
        stages = {stage: count for stage, count in c.execute('SELECT stage,count(*) FROM optimization_calls WHERE run_id=? GROUP BY stage', (run_id,))}
        token_usage = dict(c.execute('''SELECT count(*) AS attempts,count(prompt_tokens) AS input_recorded,
            count(completion_tokens) AS output_recorded,sum(prompt_tokens) AS prompt_tokens,
            sum(completion_tokens) AS completion_tokens,sum(request_bytes) AS request_bytes,sum(response_bytes) AS response_bytes,
            count(coalesce(total_tokens,prompt_tokens+completion_tokens)) AS total_recorded,
            sum(coalesce(total_tokens,prompt_tokens+completion_tokens,prompt_tokens,completion_tokens)) AS total_tokens
            FROM optimization_calls WHERE run_id=?''', (run_id,)).fetchone())
        failures, pending = c.execute("""SELECT count(*) FILTER (WHERE state IN ('failed','interrupted')),
            count(*) FILTER (WHERE state='started') FROM optimization_calls WHERE run_id=?""", (run_id,)).fetchone()
    duration = r['active_ms']
    if r['active_since']:
        duration += elapsed_ms(r['active_since'], db.utcnow())
    return {'run_id': run_id, 'active_duration_ms': duration, 'timing_partial': bool(r['timing_partial']),
            'in_progress_calls': pending, 'token_usage': token_usage, 'recorded': r['calls_limit'] is not None, 'max_llm_calls': r['calls_limit'],
            'calls_used': r['calls_used'] if r['calls_limit'] is not None else None,
            'remaining_calls': max(0, r['calls_limit'] - r['calls_used']) if r['calls_limit'] is not None else None,
            'estimate': json.loads(r['estimate_json']) if r['estimate_json'] else None,
            'stages': stages, 'failed_or_interrupted': failures}


def _legacy_breakdown(config: dict, units: list[dict], hotwords: list[str], pending_insights) -> dict:
    from . import optimization_engine as engine, optimization_batch as batching, optimization_summary_policy as policy
    generation = review = seams = 0
    for unit in units:
        try:
            parts = unit.get('_parts') or engine.prepare_parts(config, unit, hotwords)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        pending = [dict(p.get('source', p), id=str(i)) for i, p in enumerate(parts) if p.get('text') is None]
        generation += len(batching.pack(config, 'generation', pending, hotwords))
        # Review all parts conservatively; unchanged drafts later skip review.
        review += sum(1 for p in parts if p.get('review_outcome') is None)
        seams += sum(bool(p.get('source', p).get('forced_after')) and not p.get('seam_done') for p in parts[:-1])
    groups = [{'id': str(i), 'original_text': u['original_text']} for i, u in enumerate(units) if policy.meaningful(u['original_text']) and (pending_insights is None or ('group', str(i)) in pending_insights)]
    group_calls = len(batching.pack(config, 'group', groups, [])) if config.get('summary_version') else 0
    scenes = []
    for scene in config.get('summary_scene_ids', []):
        source = '\n'.join(u['original_text'] for u in units if scene in u.get('scene_ids', []))
        if policy.meaningful(source) and (pending_insights is None or ('scene', str(scene)) in pending_insights):
            scenes.append({'id': scene, 'original_text': source})
    # Upper-bound reduction tree using full source and bounded intermediate notes.
    scene_calls = 0
    for scene in scenes:
        source = scene['original_text']
        for _ in range(8):
            if engine.request_fits(config, policy.request(config, source, 'scene')):
                break
            count = math.ceil(len(source) / 800)  # splitter uses 800..1600 source characters
            scene_calls += count
            reduced = '文' * (count * 102)
            if len(reduced) >= len(source):
                break
            source = reduced
        scene_calls += 1
    breakdown = {'generation': generation, 'review': review, 'seam': seams, 'group': group_calls, 'scene': scene_calls}
    return breakdown


def _joint_breakdown(config, units, hotwords, pending_insights, run_id):
    from .optimization_joint_runner import estimate_pending_generation, review_packs
    from .optimization_packet_store import joint_history
    ready = config.get('reading_plan_ready') or (
        config.get('joint_workflow_version') == 2 and not config.get('analyze_topics'))
    if not ready:
        if config.get('joint_workflow_version') == 2:
            from .reading_plan import title_ids
            ids = title_ids(config, units)
        else:
            ids = [u['reading_block_id'] for u in units if u.get('reading_block_id')]
        config = {**config, 'summary_scene_ids': ids}
    attempted, errors = joint_history(run_id) if run_id and ready else (set(), {})
    generation = estimate_pending_generation(config, units, hotwords, pending_insights, attempted, previous_errors=errors)
    return {'generation': generation,
            'review': len(review_packs(config, units, hotwords)) if any(u.get('text') is not None for u in units) else 0}


def manuscript_limit(characters: int) -> int:
    if characters <= 60000:
        return min(10, 3 + characters // 7000)
    return 10 + (characters - 60000) // 7000


def estimate(config: dict, units: list[dict], hotwords: list[str], *, used: int = 0, limit: int | None = None, pending_insights: set[tuple[str, str]] | None = None, topic_atoms: list[dict] | None = None, topic_run_id: str | None = None) -> dict:
    from . import optimization_engine as engine, optimization_store as store
    from . import optimization_batch as batching, optimization_summary_policy as policy
    breakdown = {}
    if config.get('reading_plan_version') == 3:
        breakdown = {'generation': sum(u.get('text') is None for u in units),
                     'directory': int(config.get('chapter_body_version') != 4 and len(units) > 1 and 'chapter_directory' not in config)}
        topic_atoms = None
    elif config.get('joint_workflow_version') in (1, 2):
        breakdown = _joint_breakdown(config, units, hotwords, pending_insights, topic_run_id)
    elif config.get('packet_version') == 1:
        from . import optimization_packet_policy as packets, optimization_packet_store as packet_store
        breakdown = {key: 0 for key in ('generation', 'finalization', 'joint', 'group', 'scene')}
        body = {str(i): unit for i, unit in enumerate(units)}
        for stage, identifiers in packet_store.compile_plan(config, units, hotwords):
            if stage == 'generation':
                needed = any(body[key].get('text') is None for key in identifiers)
            elif stage in ('finalization', 'joint'):
                needed = any(key in body and body[key].get('review_outcome') in (None, 'pending') for key in identifiers)
                if pending_insights is None:
                    needed = True
                elif stage == 'joint':
                    needed |= bool(pending_insights)
                else:
                    needed |= any(('group', key) in pending_insights for key in identifiers)
                    if config.get('compact_workflow_version') == 1:
                        needed |= any(('scene', body[key].get('reading_block_id') if key in body
                                       else key.removeprefix('s:')) in pending_insights for key in identifiers)
            else:
                kind = 'scene' if stage == 'scene_reduction' else stage
                needed = pending_insights is None or any((kind, key) in pending_insights for key in identifiers)
            if not needed:
                continue
            if stage == 'scene_reduction':
                source = packets.scene_sources(units, identifiers)[0]['original_text']
                count = 1
                for _ in range(8):
                    if engine.request_fits(config, policy.request(config, source, 'scene')):
                        break
                    fragments = math.ceil(len(source) / 800)
                    count += fragments
                    reduced = '文' * (fragments * 102)
                    if len(reduced) >= len(source):
                        break
                    source = reduced
                breakdown['scene'] += count
            else:
                breakdown[stage] += 1
    else:
        breakdown = _legacy_breakdown(config, units, hotwords, pending_insights)
    if topic_atoms is not None:
        from . import optimization_topics
        breakdown['topics'] = optimization_topics.estimate(config, topic_atoms, topic_run_id)
    expected = sum(breakdown.values())
    recovery = math.ceil(expected * .5)
    if config.get('packet_version') == 1:
        # Each generation packet can need its existing second content attempt.
        # Keep additional room for insight/transport recovery without reserving
        # or spending calls, or changing the user's effective limit.
        generation = breakdown['generation']
        recovery = generation + math.ceil((expected - generation) * .5)
    recommended = math.ceil((used + expected + max(5, recovery)) / 10) * 10
    hard_limit = None
    if config.get('chapter_body_version') == 4:
        hard_limit = manuscript_limit(sum(len(u['original_text']) for u in units))
        recommended = hard_limit
        limit = hard_limit if limit is None else min(limit, hard_limit)
        expected = min(expected, max(0, limit - used))
        breakdown['generation'] = expected
    elif config.get('joint_workflow_version') == 2:
        # The reference recording used 45 attempts. Treat that as headroom for
        # a new draft, not a universal cap or an extra 45 calls on each resume.
        recommended = max(COMPACT_CALL_LIMIT, used + expected + max(6, math.ceil(expected / 2)))
        if limit is None:
            limit = recommended
    elif config.get('compact_workflow_version') == 1:
        recommended = min(COMPACT_CALL_LIMIT, used + expected + 6)
        limit = COMPACT_CALL_LIMIT if limit is None else min(limit, COMPACT_CALL_LIMIT)
    elif limit is None:
        limit = recommended
    workflow_options = {name: config[name] for name in ('compact_workflow_version', 'joint_workflow_version')
                            if config.get(name)}
    if config.get('reading_plan_version') == 3:
        workflow_options.update(reading_plan_version=3, refs_hash=store.digest([u['refs'] for u in units]))
    minimum = used + expected
    if config.get('joint_workflow_version') in (1, 2):
        # Disputed source ranges can be restored locally once the review
        # allowance is exhausted. Generation and missing insights are mandatory.
        minimum -= breakdown['review']
        if config.get('joint_deadline_seconds') is not None:
            workflow_options['joint_deadline_seconds'] = config['joint_deadline_seconds']
    return {**({'hard_limit': hard_limit} if hard_limit is not None else {}),
            'estimated_calls': expected, 'used_calls': used, 'minimum_limit': minimum,
            'recommended_limit': recommended, 'max_llm_calls': limit, 'sufficient': limit >= max(recommended, used + expected),
            'can_start': limit >= minimum, 'breakdown': breakdown,
            'fingerprint': store.digest({'configuration': {**{k: config.get(k) for k in ('profile_id', 'base_url', 'model', 'use_proxy', 'context_length', 'max_output_tokens', 'extra_body', 'structured_output_mode', 'rewrite_mode', 'analyze_topics', 'summary_version', 'packet_version', 'packet_joint', 'packet_presence_penalty')}, **workflow_options, **({'english_source': True} if config.get('english_source') else {})}, 'batch_max_items': config.get('batch_max_items', 1), 'hotwords': hotwords, 'sources': [{k: u.get(k) for k in ('original_text', 'speaker', 'sources', 'scene_ids', '_detail_sources')} for u in units]})}


def admit(value: dict):
    if not value['can_start']:
        from .api import ApiProblem
        raise ApiProblem(409, 'optimization_budget_insufficient', '调用预算不足，请调整本次预算 / Insufficient call budget', extras={'estimate': value})


def raise_limit(c, run_id: str, limit: int | None):
    if limit is None:
        return
    row = c.execute("SELECT calls_limit,calls_used,total_chars,json_extract(config_json,'$.chapter_body_version') AS chapter_version,json_extract(config_json,'$.compact_workflow_version') AS compact_version,json_extract(config_json,'$.joint_workflow_version') AS joint_version FROM transcript_optimizations WHERE id=?", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(404, 'Optimization not found')
    if row['chapter_version'] == 4:
        limit = min(limit, manuscript_limit(row['total_chars']))
    if row['compact_version'] == 1 and row['joint_version'] != 2 and limit > COMPACT_CALL_LIMIT:
        raise HTTPException(409, f'本次总预算最多 {COMPACT_CALL_LIMIT} 次 / Compact workflow limit exceeded')
    if row['calls_limit'] is None or limit < max(row['calls_limit'], row['calls_used']):
        raise HTTPException(409, '只能调高本次总预算 / Only an increase to this run limit is allowed')
    c.execute('UPDATE transcript_optimizations SET calls_limit=?,budget_error=NULL,revision=revision+1 WHERE id=?', (limit, run_id))
