import json

import pytest
from fastapi.testclient import TestClient

from audio_intel import api, optimization_engine as engine
from test_optimization import configured, docx_text, job, source, start, url, wait
from test_voiceprint_groups_exports import local


@pytest.mark.parametrize('mode', ['polish', 'rewrite', 'editorial'])
def test_chapter_submission_publication_and_exports(configured, monkeypatch, mode):
    monkeypatch.setenv('AUDIO_INTEL_OPTIMIZATION_CHAPTERS', '1')
    calls = []

    async def generate(config, payload):
        target = json.loads(payload['messages'][1]['content'])['target']
        calls.append(target)
        return {'cuts': [{'at': 0, 'title': '预算讨论', 'topic': '预算'}],
                'edits': [dict(quote=text, text=text.replace('那个', '')) for _, _, text in target[:2]]}

    monkeypatch.setattr(engine, 'structured', generate)
    identifier = job(source(8))
    with TestClient(api.create_app()) as client:
        body = {'rewrite_mode': mode, 'analyze_topics': True}
        created = client.post(url(identifier), json=body, headers={'Idempotency-Key': 'chapter-test-request'})
        assert created.status_code == 202, created.text
        published = wait(client, identifier, lambda s: bool(s['published']))['published']
        params = {'run_id': published['id']}
        result = client.get(url(identifier) + '/result', params=params).json()
        assert len(calls) == 1 and result['chapters'][0]['title'] == '预算讨论'
        assert len(result['paragraphs']) == 8
        topics = client.get(url(identifier) + '/topics', params=params).json()
        assert topics['result']['topics'][0]['ranges'][0]['source_refs'][0]['segment_id'] == 0
        original = client.post(f'/api/v1/jobs/{identifier}/transcript-export', json={
            'format': 'html', 'text_version': 'original', 'organization': 'topic', 'optimization_id': published['id']})
        assert original.status_code == 200 and '预算讨论' in original.text and '那个第7项' in original.text
        for fmt in ['docx', 'html']:
            export = client.post(f'/api/v1/jobs/{identifier}/transcript-export', json={
                'format': fmt, 'text_version': 'comparison', 'optimization_id': published['id']})
            assert export.status_code == 200, export.text[:200]
            content = docx_text(export.content) if fmt == 'docx' else export.text
            assert '预算讨论' in content and '那个第7项' in content and '阅读稿' in content


def test_interrupted_packet_resumes_without_repeating_completed_text(configured, monkeypatch):
    from audio_intel import optimization_store as store
    monkeypatch.setenv('AUDIO_INTEL_OPTIMIZATION_CHAPTERS', '1')
    store.save_settings({**store.settings(), 'max_output_tokens': 160})
    calls = []
    available = False

    async def generate(config, payload):
        data = json.loads(payload['messages'][1]['content'])
        if 'candidates' in data:
            return {'cuts': data['candidates'][:1], 'topics': []}
        target = data['target']
        first = target[0][0]
        calls.append(first)
        if first and not available:
            raise engine.InvalidOutput('truncated')
        return {'cuts': [{'at': first, 'title': '讨论'}], 'topics': [],
                'edits': []}

    monkeypatch.setattr(engine, 'structured', generate)
    identifier = job(source(30))
    with TestClient(api.create_app()) as client:
        assert start(client, identifier).status_code == 202
        paused = wait(client, identifier, lambda s: s['candidate'] and s['candidate']['state'] == 'paused')
        run_id = paused['candidate']['id']
        assert not paused['published'] and paused['candidate']['completed_units'] == 1
        assert client.get(url(identifier)+'/result', params={'run_id': run_id}).status_code == 409
        available = True
        assert client.post(url(identifier)+'/resume', json={'run_id': run_id}).status_code == 200
        assert wait(client, identifier, lambda s: s['published'])['published']['id'] == run_id
        assert calls.count(0) == 1
        result = client.get(url(identifier)+'/result', params={'run_id': run_id}).json()
        assert len(result['chapters']) == 1 and len(result['paragraphs']) == 30


def test_unsafe_edit_rejected_locally_and_chapter_gallery(configured, monkeypatch):
    import io
    from PIL import Image
    from docx import Document

    monkeypatch.setenv('AUDIO_INTEL_OPTIMIZATION_CHAPTERS', '1')
    raw = source(4)
    raw['video'] = {'scenes': [dict(id=str(i), start=i*3, end=i*3+3, image=f'{i}.jpg', frame_time=i*3+1)
                              for i in range(4)], 'export_hidden_scene_ids': ['2']}
    identifier = job(raw)
    frames = configured.jobs_dir/identifier/'output'/'frames'
    frames.mkdir(parents=True)
    for i in range(4):
        Image.new('RGB', (80, 60), (100, i, 50)).save(frames/f'{i}.jpg')
    repaired = []
    async def generate(config, payload):
        data = json.loads(payload['messages'][1]['content'])
        if 'flagged' in data:
            repaired.extend(r['at'] for r in data['flagged'])
            return {'body': {str(r['at']): r['original'] for r in data['flagged']}}
        return {'cuts': [{'at': 0, 'title': '项目讨论'}], 'topics': [],
                'edits': [dict(quote=text, text=text.replace('15', '25') if k == 1 else text.replace('那个', ''))
                          for k, _, text in data['target']]}
    monkeypatch.setattr(engine, 'structured', generate)
    with TestClient(api.create_app()) as client:
        assert start(client, identifier).status_code == 202
        run = wait(client, identifier, lambda s: s['published'])['published']['id']
        assert not repaired
        paragraphs = client.get(url(identifier) + '/result', params={'run_id': run}).json()['paragraphs']
        assert paragraphs[1]['text'] == raw['segments'][1]['text']
        assert paragraphs[0]['text'] != raw['segments'][0]['text']
        endpoint = f'/api/v1/jobs/{identifier}/transcript-export'
        for fmt in ['html','docx']:
            response = client.post(endpoint,json={'format':fmt, 'text_version':'comparison', 'optimization_id':run})
            assert response.status_code == 200
            if fmt == 'html':
                assert response.text.count('data:image/jpeg;base64,') == 3 and '更多画面' in response.text
            else:
                assert len(Document(io.BytesIO(response.content)).inline_shapes) == 3


def test_chapter_checks_foreign_speech_even_when_numbers_and_questions_match():
    from audio_intel.optimization_chapters import attribution_risks

    originals = ['请先确认部署图的版本。', '收到文件后需要通知采购部门更新交付计划和内部登记。', '我下午把材料发给你。']
    turns = [dict(at=0, text='需要通知采购部门更新交付计划和内部登记。'),
             dict(at=1, text=originals[1]), dict(at=2, text=originals[2])]
    assert attribution_risks(turns, originals) == {0}
    turns[0]['text'] = '请确认部署图版本。'
    assert not attribution_risks(turns, originals)
