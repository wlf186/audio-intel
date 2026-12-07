import io
import json

import pytest
from docx import Document
from fastapi.testclient import TestClient

from audio_intel import api, db, optimization_compact as compact, optimization_followup as followup
from audio_intel import optimization_joint as joint, optimization_packet_store as packets
from audio_intel import optimization_provider as provider, optimization_store as store
from test_optimization import PROFILE, job, url, wait
from test_optimization_joint_runner import window_response
from test_voiceprint_groups_exports import local
from historical_optimization import historical_optimization

pytestmark = pytest.mark.usefixtures('historical_optimization')

@pytest.mark.parametrize('topics_enabled,automatic', [(False, False), (False, True), (True, False)])
def test_production_video_layout_and_exports(local, monkeypatch, topics_enabled, automatic):
    store.save_settings({**PROFILE, 'structured_output_mode': 'json_schema', 'max_output_tokens': 4096})
    utterance = '课程材料尚未确认，需要等待通知以后再安排讨论。'
    recording = {'language': 'Chinese', 'duration': 6, 'segments': [
        {'id': i, 'speaker': 'speaker', 'start': i, 'end': i + 1, 'text': utterance} for i in range(2)],
        'video': {'scenes': [
            {'id': f'scene_{i}', 'start': i, 'end': i + 1, 'image': None} for i in range(3)]}}
    identifier = job(recording)
    endpoint = url(identifier)
    request = {'rewrite_mode': 'polish', 'analyze_topics': topics_enabled}
    stages = []

    async def completion(client, body, activity=None):
        content = body['messages'][-1]['content']
        if 'topics' in body['response_format']['json_schema']['schema']['properties']:
            stages.append('topics')
            return json.dumps({'topics': [{'title': '课程材料', 'summary': '课程材料尚未确认。'}],
                               'starts': [[1, 1]], 'last_row': len(content.splitlines())})
        stages.append('generation')
        return json.dumps({r['id']: window_response(r, '课程材料', '课程材料尚未确认。')
                           for r in json.loads(content)})

    monkeypatch.setattr(provider, 'completion', completion)
    if automatic:
        with db.connect() as connection:
            followup.schedule(connection, identifier, {'optimization_after_transcription': request})
    with TestClient(api.create_app()) as client:
        if not automatic:
            estimate = client.post(endpoint + '/estimate', json=request).json()
            response = client.post(endpoint, json={**request, 'estimate_fingerprint': estimate['fingerprint']},
                                   headers={'Idempotency-Key': 'test-joint-video-layout'})
            assert response.status_code == 202, response.text
        state = wait(client, identifier, lambda v: bool(v['published']) or
                     (v['candidate'] or {}).get('state') in ('paused', 'failed'))
        assert state['published'], state['candidate']
        run_id = state['published']['id']
        run = store.get(run_id)
        assert run['config']['joint_workflow_version'] == 2
        units = store.units(run_id)
        assert stages.count('topics') == int(topics_enabled)
        assert [u['scene_ids'] for u in units] == [['scene_0'], ['scene_1']]
        assert [u['original_text'] for u in units] == [utterance] * 2
        if not topics_enabled:
            assert not run['config'].get('reading_plan_ready')
            assert len(packets.nodes(run_id)) == run['config']['call_estimate']['breakdown']['generation']
            assert [len(store.parts(run_id, u['ordinal'])) for u in units] == [1, 1]
        params = {'run_id': run_id}
        metadata = client.get(endpoint + '/summaries', params=params).json()
        assert {key: val['title'] for key, val in metadata['scenes'].items()} == {
            'scene_0': '课程材料', 'scene_1': '课程材料', 'scene_2': None}
        assert set(metadata['blocks']) == ({u['reading_block_id'] for u in units} if topics_enabled else set())
        draft = client.get(endpoint + '/result', params=params).json()
        assert [scene['title_summary']['title'] for scene in draft['scenes']] == ['课程材料', '课程材料', None]
        assert [len(scene['paragraphs']) for scene in draft['scenes']] == [1, 1, 0]
        if topics_enabled:
            # Exercise the same persisted provenance used when a targeted repair
            # delivers an owned excerpt. Keep all real scene titles generated.
            with db.connect() as connection:
                connection.execute("UPDATE optimization_summaries SET generation_method='source_excerpt' WHERE run_id=? AND kind='scene' AND item_id=?",
                                   (run_id, units[0]['reading_block_id']))
            draft = client.get(endpoint + '/result', params=params).json()
            assert draft['reading_blocks'][0]['title_method'] == 'source_excerpt'
        if not topics_enabled:
            # Auxiliary topic discovery must leave the published chronological
            # partition and real frame IDs intact.
            created = client.post(endpoint + '/topics', json=params, headers={'Idempotency-Key': 'test-extra-topics'})
            assert created.status_code == 202, created.text
            status = wait(client, identifier, lambda v: v['published']['topic_state'] in ('completed', 'paused'))
            assert status['published']['topic_state'] == 'completed'
            assert store.units(run_id) == units
        for order in ('chronological', 'topic'):
            for fmt in ('html', 'docx'):
                policy = {'format': fmt, 'text_version': 'optimized', 'organization': order, 'optimization_id': run_id}
                if order == 'topic':
                    policy['merge_repeated_topics'] = False
                export = client.post(f'/api/v1/jobs/{identifier}/transcript-export', json=policy)
                assert export.status_code == 200, export.text[:120]
                text = (export.text if fmt == 'html' else '\n'.join(p.text for p in Document(io.BytesIO(export.content)).paragraphs))
                assert '课程材料' in text
                if order == 'topic' and topics_enabled:
                    assert 'Source excerpt' in text


def test_large_scene_title_uses_distributed_source_and_fits_context():
    cfg = {**PROFILE, 'joint_workflow_version': 2, 'context_length': 16384, 'max_output_tokens': 4096,
           'summary_scene_ids': ['scene_1'], 'rewrite_mode': 'rewrite'}
    units = [{'original_text': str(index) + '可继续讨论预算的来源和范围。' * 15, 'scene_ids': ['scene_1']}
             for index in range(65)]
    item = compact.catalog(cfg, units)['s:scene_1']
    row = joint.row('s:scene_1', item, ['title'])
    assert item['source'] == '\n'.join(u['original_text'] for u in units)
    sampled = row['source'].splitlines()
    assert sampled[0] == units[0]['original_text'] and sampled[-1] == units[-1]['original_text']
    assert 1 < len(sampled) < len(units)
    assert joint.packs(cfg, [row], {}) == [[row]]


def test_v2_preserves_exact_adjacent_offsets_within_a_single_segment():
    from audio_intel import reading_plan

    source = 'abcdefghij' * 81
    recording = {'segments': [{'id': 1, 'speaker': 'A', 'start': 0, 'end': 1, 'text': source}]}
    historical, = reading_plan.units(recording, {})
    current, = reading_plan.units(recording, {}, preserve_scenes=True)
    span, = current['sources']
    assert current['original_text'] == span['text'] == source[span['start_offset']:span['end_offset']] == source
    assert historical['original_text'] == ' '.join((source[:400], source[400:800], source[800:]))
