import json

import pytest
from fastapi.testclient import TestClient

from audio_intel import api, db, optimization_budget as budget, optimization_packet_policy as policy
from audio_intel import optimization_followup as followup, optimization_provider as provider, optimization_store as store
from audio_intel.optimization_policy import MODE_INSTRUCTIONS
from test_optimization import PROFILE, job, url, wait
from test_optimization_joint_runner import window_response
from test_voiceprint_groups_exports import local


JOINT = {**PROFILE, 'model': 'qwen3.5:9b', 'packet_presence_penalty': 0,
         'compact_workflow': True, 'joint_workflow': True, 'structured_output_mode': 'json_schema',
         'rewrite_mode': 'rewrite', 'analyze_topics': True, 'max_output_tokens': 4096}


@pytest.mark.parametrize('override', [
    {'compact_workflow': False}, {'joint_workflow': False}, {'rewrite_mode': 'polish'},
    {'rewrite_mode': 'editorial'}, {'model': 'unverified'}, {'analyze_topics': False},
    {'structured_output_mode': 'json_object'}, {'packet_presence_penalty': None},
])
def test_new_runs_select_joint_v2_across_models_modes_and_options(override):
    profile = {**JOINT, **override, 'joint_workflow_version': 1}
    policy.configure(profile)
    assert profile['joint_workflow_version'] == 2


def test_joint_admission_counts_missing_fields_without_charging_a_completed_body():
    profile = dict(JOINT, reading_plan_ready=True, summary_scene_ids=['block_a'])
    policy.configure(profile)
    assert profile.get('joint_workflow_version') == 2
    source = '财务部门准备了预算草案，下一次会议前还需要大家确认。'
    row = {'original_text': source, 'text': source, 'review_outcome': 'pass', 'reading_block_id': 'block_a'}
    def calculate(cfg, pending):
        return budget.estimate(cfg, [row], [], used=42, limit=45, pending_insights=pending)
    done = calculate(profile, set())
    assert done['minimum_limit'] == 42 and done['breakdown']['generation'] == 0
    for missing in ({('group', '0')}, {('scene', 'block_a')}, {('group', '0'), ('scene', 'block_a')}):
        assert calculate(profile, missing)['minimum_limit'] == 43
    old = dict(profile, joint_workflow_version=1)
    assert done['fingerprint'] != calculate(old, set())['fingerprint']


@pytest.mark.parametrize('scheduled', [False, True])
def test_joint_real_entry_points_publish_and_export(local, monkeypatch, scheduled):
    settings = {k: v for k, v in JOINT.items() if k not in ('analyze_topics', 'rewrite_mode')}
    store.save_settings(settings)
    recording = {'language': 'Chinese', 'duration': 4, 'segments': [
        {'id': n, 'speaker': str(n), 'start': n, 'end': n + 1,
         'text': '预算尚未确认，我们仍需要等待书面通知以后再安排讨论。'} for n in range(2)]}
    identifier = job(recording)
    calls = []

    async def completion(client, body, activity=None):
        fields = body['response_format']['json_schema']['schema']['properties']
        if 'topics' in fields:
            calls.append('topics')
            return json.dumps({'topics': [{'title': '预算讨论', 'summary': '预算尚未确认。'}],
                               'starts': [[1, 1]], 'last_row': 2})
        calls.append('generation')
        assert MODE_INSTRUCTIONS['rewrite'] in body['messages'][0]['content']
        rows = json.loads(body['messages'][-1]['content'])
        return json.dumps({row['id']: window_response(row, '预算讨论', '预算尚未确认。') for row in rows})

    monkeypatch.setattr(provider, 'completion', completion)
    if scheduled:
        with db.connect() as connection:
            followup.schedule(connection, identifier, {'optimization_after_transcription': {
                'analyze_topics': True, 'rewrite_mode': 'rewrite'}})
    with TestClient(api.create_app()) as client:
        if not scheduled:
            response = client.post(url(identifier), json={'analyze_topics': True, 'max_llm_calls': 45},
                                   headers={'Idempotency-Key': 'joint-export'})
            assert response.status_code == 202, response.text
        run = wait(client, identifier, lambda value: bool(value['published']))['published']
        assert store.get(run['id'])['config']['joint_workflow_version'] == 2
        assert calls == ['topics', 'generation'] and run['calls_used'] == 2
        draft = client.get(url(identifier) + '/result', params={'run_id': run['id']}).json()
        insights = client.get(url(identifier) + '/summaries', params={'run_id': run['id']}).json()
        assert draft['complete'] and len(draft['paragraphs']) == 2
        assert all(v['generation_method'] == 'model' for v in [*insights['blocks'].values(), *insights['groups'].values()])
        assert all(row['review_details']['method'] == 'local_check' for row in draft['paragraphs'])
        page = client.post(f'/api/v1/jobs/{identifier}/transcript-export', json={
            'format': 'html', 'text_version': 'optimized', 'organization': 'topic', 'optimization_id': run['id']})
        assert page.status_code == 200 and '预算讨论' in page.text
