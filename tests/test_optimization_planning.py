"""Admission, execution packets and model negotiation must agree for a new run."""
import json

import pytest

from audio_intel import optimization_api as routes, optimization_budget as budget
from audio_intel import optimization_packet_store as checkpoints, optimization_provider as provider
from test_optimization import PROFILE
from test_voiceprint_groups_exports import local


def recording():
    return {'request': {}, 'result': {
        'language': 'Chinese', 'duration': 180,
        'segments': [{'id': i, 'start': i * 3, 'end': i * 3 + 2, 'speaker': str(i % 2),
                      'text': '这个方案还在讨论，需要再核对数据，再决定下一步的安排。' * 3}
                     for i in range(60)]}}


@pytest.mark.parametrize('topics', [False, True])
@pytest.mark.parametrize('mode', ['polish', 'rewrite', 'editorial'])
def test_estimates_and_initial_packet_boundaries_follow_capacity_not_model(mode, topics):
    plans = []
    for model, wire in [('qwen3.5:9b', 'json_schema'), ('arbitrary-name', 'prompt'), ('qwen3.5:0.8b', 'json_object')]:
        profile = {**PROFILE, 'model': model, 'structured_output_mode': wire, 'max_output_tokens': 4096}
        config, terms, units = routes.new_run_plan(profile, recording(), mode, topics, None)
        estimate = config['call_estimate']
        plans.append((estimate['breakdown'], estimate['recommended_limit'], [u['refs'] for u in units]))
        assert 'joint_workflow_version' not in profile
    assert plans[0] == plans[1] == plans[2]
    small, terms, units = routes.new_run_plan(
        {**PROFILE, 'context_length': 16384, 'max_output_tokens': 1024}, recording(), mode, topics, 80)
    assert small['call_estimate']['breakdown']['generation'] > plans[0][0]['generation']
    assert small['max_llm_calls'] == small['call_estimate']['hard_limit']
    assert len(units) > len(plans[0][2])


def test_capacity_reserves_prompt_or_native_schema_without_changing_wire():
    payload = {'messages': [{'role': 'system', 'content': 'Return JSON.'}], 'options': {'num_predict': 256},
               'format': {'type': 'object', 'properties': {'result': {'type': 'string', 'description': 'detail' * 500}}}}
    configs = [{**PROFILE, 'joint_workflow_version': 2, 'structured_output_mode': fmt}
               for fmt in ('json_schema', 'json_object', 'prompt')]
    for size in (4096, 8192):
        fits = [provider.fits({**cfg, 'context_length': size}, payload) for cfg in configs]
        assert fits == [size == 8192] * 3
    bodies = [provider.request_body(cfg, payload) for cfg in configs]
    assert bodies[0]['response_format']['type'] == 'json_schema'
    assert bodies[1]['response_format'] == {'type': 'json_object'}
    assert 'response_format' not in bodies[2]
    assert json.dumps(payload['format'], ensure_ascii=False) in bodies[2]['messages'][0]['content']


def test_changing_model_invalidates_preflight_identity_but_not_the_estimate():
    configs = [routes.new_run_plan({**PROFILE, 'model': name}, recording(), 'rewrite', True, None)[0]
               for name in ('a', 'b')]
    first, second = (dict(c['call_estimate']) for c in configs)
    assert first.pop('fingerprint') != second.pop('fingerprint')
    assert first == second


def test_resume_keeps_the_length_based_ceiling(local):
    from audio_intel import db, optimization_store as store
    from test_optimization import job
    clip = recording()
    config, hotwords, units = routes.new_run_plan(PROFILE, clip, 'polish', False, 60)
    run, _ = store.create(job(clip['result']), 'raise-production-budget', False, config, 'source', hotwords, units)
    with db.connect() as conn:
        budget.raise_limit(conn, run, 100)
    assert store.get(run)['calls_limit'] == config['call_estimate']['hard_limit']
    remaining = budget.estimate(config, [dict(u, text='done') for u in units], hotwords, used=1, limit=45)
    assert remaining['minimum_limit'] == 1 and remaining['recommended_limit'] == config['max_llm_calls']
