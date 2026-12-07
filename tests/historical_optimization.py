"""Frozen pre-chapter writer for tests that require authentic historical records.

The service no longer creates these records. Tests of historical exports, retries,
and migrations use the former writer to populate their isolated SQLite database.
Current submission, chapter generation and recovery tests use the service itself.
"""
import asyncio
import json

import httpx
import pytest

from audio_intel import db, optimization_api as routes, optimization_engine as engine
from audio_intel import optimization_batch as batching, optimization_budget as calls
from audio_intel import optimization_packet_policy as packet_policy, optimization_provider as provider
from audio_intel import optimization_store as store, optimization_summaries as insights, optimization_topics as topics
from audio_intel.optimization_api import error_message, parent
from audio_intel.optimization_packets import Processor as PacketProcessor


class HistoricalWriter(routes.Manager):
    @calls.tracked('generation')
    async def execute(self, run_id: str):
        try:
            run = store.get(run_id)
            profile, hotwords = run['config'], run['hotwords']
            await self.retry_io(lambda: self.check_model(profile))
            job = parent(run['job_id'])
            if engine.source_hash(job['result'], source_assignment_version=run['config'].get('source_assignment_version', 1)) != run['source_hash']:
                raise ValueError('原文已变化，请重新生成 / Source changed; regenerate')
            await engine.ensure_context(profile, load=True)
            if profile.get('reading_plan_version') == 2 and not profile.get('reading_plan_ready'):
                from audio_intel.reading_plan import freeze
                await topics.process(run_id, job['result'])
                freeze(run_id, job['result'])
                run = store.get(run_id)
                profile = run['config']
                if profile.get('compact_workflow_version') == 1:
                    with db.connect() as connection:
                        minimum = connection.execute(
                            'SELECT count(*) FROM optimization_packet_nodes WHERE run_id=?', (run_id,)
                        ).fetchone()[0]
                    remaining = run['calls_limit'] - run['calls_used']
                    if minimum > remaining:
                        store.transition(run_id, 'paused', ('running',),
                                         f'阅读片段已确定，至少还需 {minimum} 次调用，剩余 {remaining} 次 / '
                                         f'Frozen reading plan requires {minimum} calls, {remaining} remain')
                        return
            if run['phase'] == 'topics' and profile.get('reading_plan_version') != 2:
                await topics.process(run_id, job['result'])
                if store.publish(run_id): store.clear_export_caches()
                return
            if profile.get('packet_version') == 1:
                if profile.get('joint_workflow_version') in (1, 2):
                    from audio_intel.optimization_joint_runner import execute
                    await execute(self, run_id)
                elif profile.get('compact_workflow_version') == 1:
                    from audio_intel.optimization_compact import execute
                    await execute(self, run_id)
                else:
                    await PacketProcessor(self, run_id).execute()
                if engine.source_hash(parent(run['job_id'])['result'], source_assignment_version=profile.get('source_assignment_version', 1)) != run['source_hash']:
                    raise ValueError('Source changed; regenerate / 原文已变化，请重新生成')
                if profile.get('analyze_topics'):
                    await topics.process(run_id, parent(run['job_id'])['result'])
                if not store.publish(run_id):
                    raise ValueError('Optimization publication checks incomplete')
                store.clear_export_caches()
                return
            units = store.units(run_id)
            for index, unit in enumerate(units):
                if unit['text'] is not None:
                    continue
                chunks = store.parts(run_id, unit['ordinal'])
                pending = [{**p['source'], 'id': str(p['part_ordinal'])} for p in chunks if p['text'] is None]
                for packet in batching.pack(profile, 'generation', pending, hotwords):
                    approved = {}
                    if len(packet) > 1:
                        try:
                            approved = await self.retry_io(lambda: batching.request(profile, 'generation', packet, hotwords), request_limit=1)
                        except (engine.InvalidOutput, engine.ContextWindowError, httpx.HTTPError, TimeoutError):
                            pass
                    # Persist every valid item before repairing any failed item.
                    for part in packet:
                        if part['id'] in approved and not store.checkpoint_part(run_id, unit['ordinal'], int(part['id']), approved[part['id']], 'model'):
                            raise asyncio.CancelledError()
                    for part in packet:
                        if part['id'] in approved:
                            continue
                        batch = [{**part, 'ordinal': unit['ordinal']}]
                        try:
                            output = await self.retry_io(lambda: engine.generate(profile, batch, hotwords, '', '', lambda count: store.activity(run_id, count)), request_limit=(2 if len(packet) > 1 else 3) if profile.get('request_policy_version') == 2 else None)
                            text, method = output[0][1], getattr(output, 'method', 'model')
                        except (engine.InvalidOutput, engine.ReviewFailed, json.JSONDecodeError):
                            text, method = engine.basic_cleanup(part['original_text']), 'basic_cleanup'
                        if not store.checkpoint_part(run_id, unit['ordinal'], int(part['id']), text, method):
                            raise asyncio.CancelledError()
                # Only forced, non-sentence boundaries need a bounded seam pass.
                chunks = store.parts(run_id, unit['ordinal'])
                for i in range(len(chunks) - 1):
                    if chunks[i]['source']['forced_after'] and not chunks[i]['seam_done']:
                        with calls.scope(run_id, 'seam'):
                            texts = await self.retry_io(lambda: engine.repair_seam(profile, chunks[i], chunks[i + 1], hotwords))
                        if not store.checkpoint_seam(run_id, unit['ordinal'], i, texts):
                            raise asyncio.CancelledError()
                        chunks = store.parts(run_id, unit['ordinal'])
                if not store.finish_unit(run_id, unit['ordinal']):
                    raise asyncio.CancelledError()
            if engine.source_hash(parent(run['job_id'])['result'], source_assignment_version=run['config'].get('source_assignment_version', 1)) != run['source_hash']:
                raise ValueError('Source changed; regenerate / 原文已变化，请重新生成')
            await self.finish_review(run_id)
            await insights.process(run_id)
            if profile.get('analyze_topics'):
                await topics.process(run_id, parent(run['job_id'])['result'])
            if store.publish(run_id):
                store.clear_export_caches()
        except calls.BudgetExhausted:
            calls.pause(run_id)
        except asyncio.CancelledError:
            store.transition(run_id, 'paused', ('running', 'pausing'), '已暂停 / Paused')
            raise
        except (engine.ContextWindowError, engine.InvalidOutput) as exc:
            store.transition(run_id, 'paused', ('running',), error_message(exc))
        except (httpx.TransportError, httpx.HTTPStatusError, TimeoutError, provider.ReportedError) as exc:
            store.transition(run_id, 'paused' if provider.retryable_failure(exc) else 'failed', ('running',), error_message(exc))
        except Exception as exc:
            topics.pause(run_id)
            store.transition(run_id, 'failed', ('running',), error_message(exc))

    @calls.tracked('review')
    async def finish_review(self, run_id: str):
        if not store.begin_review(run_id):
            raise asyncio.CancelledError()
        run = store.get(run_id)
        failures = run['review_failures']
        unavailable = {'outcome': 'unavailable', 'details': {'stage': 'review', 'issues': []}}
        for unit in store.units(run_id):
            chunks = store.parts(run_id, unit['ordinal'])
            pending = []
            for index, part in enumerate(chunks):
                if part['review_outcome'] is not None:
                    continue
                left = index - 1 if index and chunks[index - 1]['source']['forced_after'] else index
                right = index + 2 if part['source']['forced_after'] else index + 1
                window = chunks[left:right]
                pending.append({'id': str(index), 'original_text': ''.join(p['source']['original_text'] for p in window),
                                'candidate': '\n\n'.join(p['text'] for p in window if p['text'])})
            for packet in batching.pack(run['config'], 'review', pending, run['hotwords']):
                approved = {}
                if len(packet) > 1 and failures < 3:
                    try:
                        approved = await self.retry_io(lambda: batching.request(run['config'], 'review', packet, run['hotwords']), request_limit=1)
                    except (engine.InvalidOutput, engine.ContextWindowError, httpx.HTTPError, TimeoutError):
                        pass
                for part in packet:
                    if part['id'] in approved and not store.checkpoint_review(run_id, unit['ordinal'], int(part['id']), approved[part['id']]):
                        raise asyncio.CancelledError()
                for part in packet:
                    if part['id'] in approved:
                        continue
                    verdict = unavailable
                    if part['id'] not in approved and failures < 3:
                        try:
                            if run['config'].get('request_policy_version') == 2:
                                verdict = await self.retry_io(lambda: engine.review(run['config'], part['original_text'], part['candidate'], run['hotwords']), request_limit=1 if len(packet) > 1 else 2)
                            else:
                                verdict = await engine.review(run['config'], part['original_text'], part['candidate'], run['hotwords'])
                            failures = store.record_review_connection(run_id, False)
                        except (httpx.HTTPError, TimeoutError):
                            failures = store.record_review_connection(run_id, True)
                        except (engine.InvalidOutput, ValueError):
                            failures = store.record_review_connection(run_id, False)
                    if not store.checkpoint_review(run_id, unit['ordinal'], int(part['id']), verdict):
                        raise asyncio.CancelledError()
        if engine.source_hash(parent(run['job_id'])['result'], source_assignment_version=run['config'].get('source_assignment_version', 1)) != run['source_hash']:
            raise ValueError('Source changed; regenerate / 原文已变化，请重新生成')


def historical_plan(settings: dict, job: dict, mode: str, analyze_topics: bool, limit: int | None) -> tuple[dict, list[str], list[dict]]:
    """Build the same immutable plan for admission, interactive submission and follow-ups."""
    result = job['result']
    config = {**settings, 'prompt_version': engine.PROMPT_VERSION, 'rewrite_mode': mode,
              'summary_version': insights.VERSION, 'analyze_topics': analyze_topics,
              'reading_plan_version': 2 if analyze_topics else 1,
              'request_policy_version': 2 if insights.VERSION == 2 else 1,
              'source_assignment_version': 2, 'budget_policy_version': 1,
              'batch_max_items': settings.get('batch_max_items', batching.DEFAULT_MAX_ITEMS),
              'call_limit_override': limit,
              'summary_scene_ids': [s['id'] for s in (result.get('video') or {}).get('scenes', [])]}
    hotwords = list(dict.fromkeys(term for item in job['request'].get('hotword_lists', []) for term in item.get('terms', [])))
    packet_policy.configure(config)
    if config.get('joint_workflow_version') == packet_policy.JOINT_VERSION:
        duration = result.get('duration') or max((s.get('end') or 0 for s in result.get('segments', [])), default=0)
        config['joint_deadline_seconds'] = max(540, round(duration / 30))
    if config.get('packet_version'):
        units = packet_policy.prepare(config, result, hotwords)
    else:
        units = engine.prepare_units(result)
        engine.validate_budget(config, units, hotwords)
    estimate = calls.estimate(config, units, hotwords, limit=limit,
                              topic_atoms=topics.sources(result) if analyze_topics else None)
    config.update(call_estimate=estimate, max_llm_calls=estimate['max_llm_calls'])
    return config, hotwords, units


@pytest.fixture
def historical_optimization(monkeypatch):
    monkeypatch.setattr(routes, 'Manager', HistoricalWriter)
    monkeypatch.setattr(routes, 'new_run_plan', historical_plan)
