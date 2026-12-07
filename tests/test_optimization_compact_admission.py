import asyncio
import io
import json

import pytest
from docx import Document
from fastapi import HTTPException
from fastapi.testclient import TestClient

from audio_intel import api, db, optimization_budget as budget, optimization_store as store
from audio_intel import optimization_engine as engine, optimization_packet_policy as policy
from test_optimization import PROFILE, job, source, url, wait
from test_voiceprint_groups_exports import local
from historical_optimization import historical_optimization

pytestmark = pytest.mark.usefixtures('historical_optimization')

@pytest.fixture(autouse=True)
def legacy_compact_policy(monkeypatch):
    monkeypatch.setenv('AUDIO_INTEL_OPTIMIZATION_LEGACY_WORKFLOW', '1')


def test_candidate_is_gated_on_mode_and_verified_profile():
    settings = dict(model='qwen3.5:9b', packet_presence_penalty=0, compact_workflow=True,
                    rewrite_mode='rewrite', analyze_topics=True, structured_output_mode='json_schema')
    for overrides in ({'compact_workflow': False}, {'model': 'other'}, {'analyze_topics': False},
                      {'rewrite_mode': 'polish'}, {'structured_output_mode': 'json_object'}, {}):
        profile = {**settings, **overrides}
        policy.configure(profile)
        assert bool(profile.get('compact_workflow_version')) == (not overrides)


def test_compact_estimate_creation_and_pause_share_bounded_immutable_plan(local, monkeypatch):
    store.save_settings({**PROFILE, 'model': 'qwen3.5:9b', 'compact_workflow': True,
                         'structured_output_mode': 'json_schema', 'packet_presence_penalty': 0})

    async def unavailable(config, payload, activity=None):
        receipt = budget.reserve()
        error = engine.InvalidOutput('invalid fixture response')
        budget.finish(receipt, error)
        raise error

    monkeypatch.setattr(engine, 'structured', unavailable)
    identifier = job(source(3))
    endpoint = url(identifier)
    with TestClient(api.create_app()) as client:
        request = {'analyze_topics': True, 'max_llm_calls': 100}
        estimate = client.post(endpoint + '/estimate', json=request).json()
        assert estimate['estimated_calls'] == 3
        assert estimate['max_llm_calls'] == 45
        request['estimate_fingerprint'] = estimate['fingerprint']
        receipt = client.post(endpoint, json=request, headers={'Idempotency-Key': 'compact-estimate'})
        assert receipt.status_code == 202, receipt.text
        run = receipt.json()['candidate']['id']
        wait(client, identifier, lambda status: status['candidate']['state'] == 'paused')
        assert store.get(run)['config']['compact_workflow_version'] == 1
        assert not store.units(run)
        assert store.get(run)['calls_used'] == 3
        remaining = client.post(endpoint + '/estimate', json={'run_id': run}).json()
        assert remaining['max_llm_calls'] == 45 and remaining['used_calls'] == 3
        assert remaining['breakdown']['generation'] == 1
        assert client.post(endpoint, json=request, headers={'Idempotency-Key': 'compact-estimate'}).status_code == 200
        with db.connect() as connection, pytest.raises(HTTPException):
            budget.raise_limit(connection, run, 46)


@pytest.mark.parametrize('scheduled', [False, True])
def test_compact_published_blocks_round_trip_through_exports(local, monkeypatch, scheduled):
    from audio_intel import optimization_provider as provider, optimization_followup as followup

    store.save_settings({**PROFILE, 'model': 'qwen3.5:9b', 'compact_workflow': True,
                         'structured_output_mode': 'json_schema', 'packet_presence_penalty': 0})
    recording = {'language': 'Chinese', 'duration': 4, 'segments': [
        {'id': n, 'speaker': str(n), 'start': n, 'end': n + 1, 'text': '预算尚未确认，我们仍需要等待书面通知以后再安排讨论。'} for n in range(2)]}
    identifier = job(recording)

    from audio_intel import optimization_compact as compact
    if not scheduled:
        # Make the second generation depend on a first-packet review so a
        # regression to a whole-draft barrier fails deterministically.
        monkeypatch.setattr(compact, 'prepare', lambda cfg, units, terms: [
            (stage, [str(i)]) for stage in ('generation', 'finalization') for i in range(len(units))])
    first_review = asyncio.Event()

    async def completion(client, body, activity=None):
        schema = body['response_format']['json_schema']['schema']['properties']
        if 'topics' in schema:
            return json.dumps({'topics': [{'title': '预算讨论', 'summary': '预算尚未确认。'}],
                               'starts': [[1, 1]], 'last_row': 2})
        rows = json.loads(body['messages'][-1]['content'])
        if 'need' in rows[0]:
            first_review.set()
            return json.dumps({r['id']: {'verdict': 'pass', 'source_quote': '', 'candidate_quote': '',
                                          'reason': '', 'summary': '预算尚未确认。', 'title': '预算讨论'} for r in rows})
        if not scheduled and rows[0]['id'] == '1':
            await asyncio.wait_for(first_review.wait(), 2)
        return json.dumps({r['id']: [] for r in rows})

    monkeypatch.setattr(provider, 'completion', completion)
    if scheduled:
        with db.connect() as connection:
            followup.schedule(connection, identifier, {'optimization_after_transcription': {
                'analyze_topics': True, 'rewrite_mode': 'rewrite'}})
    with TestClient(api.create_app()) as client:
        if not scheduled:
            response = client.post(url(identifier), json={'analyze_topics': True},
                                   headers={'Idempotency-Key': 'compact-exports'})
            assert response.status_code == 202
        run = wait(client, identifier, lambda status: bool(status['published']))['published']
        expected_calls = 3 if scheduled else 5
        assert run['calls_used'] == expected_calls and run['reviewed_parts'] == run['total_parts'] == 2
        assert db.get_job(identifier)['result'] == recording
        for version in ('original', 'optimized', 'comparison'):
            for fmt in ('html', 'docx'):
                response = client.post(f'/api/v1/jobs/{identifier}/transcript-export', json={
                    'format': fmt, 'text_version': version, 'organization': 'topic',
                    'merge_repeated_topics': False, 'optimization_id': run['id']})
                assert response.status_code == 200, response.text[:200]
                if fmt == 'html':
                    assert '预算讨论' in response.text
                else:
                    assert any('预算讨论' in p.text for p in Document(io.BytesIO(response.content)).paragraphs)
        assert budget.usage(run['id'])['calls_used'] == expected_calls
