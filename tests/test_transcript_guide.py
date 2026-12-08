import io
import json
import time

import pytest

from docx import Document
from fastapi.testclient import TestClient
from PIL import Image

from audio_intel import api, db, optimization_engine as engine, optimization_store as store
from test_optimization import PROFILE, job, source
from test_voiceprint_groups_exports import local


def test_video_guide_generation_replay_and_exports(local, monkeypatch):
    original = source(3)
    scenes = [dict(id=f's{i}', start=i*3, end=i*3+3, image=f'{i}.jpg', frame_time=i*3) for i in range(3)]
    original['video'] = {'scenes': scenes, 'export_hidden_scene_ids': ['s1']}
    identifier = job(original)
    folder = local.jobs_dir / identifier / 'output' / 'frames'
    folder.mkdir(parents=True, exist_ok=True)
    for i in (0, 2):
        Image.new('RGB', (32, 32), ('red','green','blue')[i]).save(folder / f'{i}.jpg')
    store.save_settings(PROFILE)

    async def structured(config, prompt):
        assert [k for k,_ in json.loads(prompt['messages'][1]['content'])['sources']] == ['s0','s1','s2']
        return {'sections': [{'anchor': key, 'title': title, 'summary': 'Mike Smith 确认了时间。',
                              'children': [{'anchor':'s1','title':'Mike Smith 的建议','summary':'落实时间。'}] if key=='s0' else []}
                             for key,title in [('s0','预算'),('s2','结论')]],
                }
    monkeypatch.setattr(engine,'structured',structured)
    root = f'/api/v1/jobs/{identifier}'
    with TestClient(api.create_app()) as client:
        headers = {'Idempotency-Key': 'first'}
        response = client.post(root+'/transcript-guide', headers=headers, json={})
        assert response.status_code == 202, response.text
        assert client.post(root+'/transcript-guide', headers=headers, json={}).status_code == 200
        deadline = time.monotonic()+8
        while time.monotonic()<deadline:
            status = client.get(root+'/transcript-guide').json()
            if status['state'] in ('ready','failed'):
                break
            time.sleep(.02)
        assert status['state'] == 'ready',status
        for view in ('full','overview'):
            for fmt in ('docx','html'):
                body = {'guide_id':status['guide']['id'],'guide_view':view,'format':fmt,'redact':True}
                response = client.post(root+'/transcript-export',json=body)
                assert response.status_code == 200,response.text[:500]
                if fmt == 'html':
                    text = response.content.decode()
                    nav = text.split('<nav id="directory"', 1)[1].split('</nav>', 1)[0]
                    assert nav.count('<a ') == 3 and 'class="level-3"' in nav
                    assert text.count('src="data:image/jpeg') == (2 if view=='full' else 0)
                else:
                    document = Document(io.BytesIO(response.content))
                    text = '\n'.join(p.text for p in document.paragraphs)
                    assert any('的建议' in p.text and p.style.name == 'Heading 2' for p in document.paragraphs)
                    assert len(document.inline_shapes) == (2 if view=='full' else 0)
                assert '确认了时间' in text and 'Mike Smith' not in text
                assert ('阿特拉斯预算' in text) == (view=='full')
        assert db.get_job(identifier)['result'] == original


def test_upgrade_discards_only_existing_drafts_once(local):
    store.save_settings(PROFILE)
    original=source(2)
    identifier=job(original)
    def create(key):
        return store.create(identifier,key,False,PROFILE,engine.source_hash(original),[],engine.prepare_units(original))[0]
    create('old')
    with db.connect() as c:
        c.execute('DROP TABLE transcript_guides')
        c.execute('UPDATE schema_meta SET version=29')
    db.init_db()
    assert store.status(identifier)['candidate'] is None
    assert db.get_job(identifier)['result'] == original and store.settings()['model']==PROFILE['model']
    new=create('new')
    db.init_db()
    assert store.status(identifier)['candidate']['id']==new


def test_modality_checks_validate_media_and_are_bound_to_profile(local, monkeypatch):
    from audio_intel import external_model_probe as probe
    import av
    import base64

    store.save_settings(PROFILE)
    async def completion(client, body):
        content = body['messages'][0]['content']
        parts = content[:-1]
        if parts[0]['type'] == 'video_url':
            data = parts[0]['video_url']['url'].split(',')[1]
            with av.open(io.BytesIO(base64.b64decode(data))) as video:
                assert len(list(video.decode(video=0))) == 4
        else:
            assert all(p['image_url']['url'].startswith('data:image/png;base64,') for p in parts)
        return 'red' if len(parts) == 1 and parts[0]['type']=='image_url' else 'red blue'
    class Colors:
        def sample(self, population, count):
            return ['red','blue'][:count]
    monkeypatch.setattr(probe.secrets,'SystemRandom',Colors)
    monkeypatch.setattr(probe.provider,'completion',completion)
    with TestClient(api.create_app()) as client:
        profile = store.settings()['profile_id']
        root=f'/api/v1/settings/external-models/profiles/{profile}/modalities'
        assert client.get(root).json()=={}
        for kind in ('image','images','video'):
            found=client.post(root+'/'+kind).json()
            assert found['state']=='verified' and found['checked_at']
        assert set(client.get(root).json())=={'image','images','video'}
        store.save_settings({**PROFILE,'model':'replacement'},profile_id=profile)
        assert client.get(root).json()=={}


def test_guide_repairs_invalid_sections_once_and_normalizes_audio_ids(monkeypatch):
    import asyncio
    import pytest
    from audio_intel import transcript_guide as guide

    rows = [('0', 0, '第一段'), ('3', 3, '第二段')]
    replies = [{'sections': [{'anchor': 'missing'}]},
               {'sections': [{'anchor': 0, 'title': '标题', 'summary': '小结'}]}]
    async def structured(config, prompt):
        return replies.pop(0)
    monkeypatch.setattr(engine, 'structured', structured)
    assert asyncio.run(guide.extract_sections(PROFILE, rows))[0]['anchor'] == '0'
    replies.extend([{'sections': []}, {}])
    with pytest.raises(engine.InvalidOutput) as exc:
        asyncio.run(guide.extract_sections(PROFILE, rows))
    assert guide.failure_code(exc.value) == 'output' and not replies


def test_manual_guide_binds_confirmation_and_retains_last_publication(local, monkeypatch):
    original = source(3)
    identifier = job(original)
    store.save_settings(PROFILE)
    config = store.settings()
    path = f'/api/v1/jobs/{identifier}/transcript-guide'
    headers = {'Idempotency-Key': 'confirmed'}
    expected = {k: config[k] for k in ('base_url', 'model')}
    options = {'profile_id': config['profile_id'], 'expected_service': expected}
    replies = [{'sections': [{'anchor': 0, 'title': '预算', 'summary': '周五测试。'}]}, {}, {}]

    async def structured(config, prompt):
        return replies.pop(0)
    monkeypatch.setattr(engine, 'structured', structured)

    def terminal(client):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            status = client.get(path).json()
            if status['state'] in ('ready', 'failed'):
                return status
            time.sleep(.02)
        raise AssertionError('Guide did not finish')

    with TestClient(api.create_app()) as client:
        changed = {**options, 'expected_service': {**expected, 'model': 'other'}}
        assert client.post(path, json=changed, headers=headers).status_code == 409
        assert client.get(path).json()['state'] == 'idle'
        assert client.post(path, json=options, headers=headers).status_code == 202
        ready = terminal(client)
        assert ready['state'] == 'ready' and ready['model'] == config['model']
        assert client.post(path, json=options, headers=headers).status_code == 200
        assert client.post(path, json=changed, headers=headers).status_code == 409
        assert client.post(path, json=options, headers={'Idempotency-Key':'retry'}).status_code == 202
        failed = terminal(client)
        assert failed['state'] == 'ready'
        fallback = failed['guide']
        assert fallback['sections'][0]['method']=='source_excerpt'
        assert fallback['sections'][0]['summary'].rstrip('…') in original['segments'][0]['text']
        options = dict(run_id=failed['activity']['run_id'],max_llm_calls=6,
                       section=dict(guide_id=fallback['id'],anchor='0',level=1))
        replies.extend([{},{}])
        assert client.post(path+'/resume',json=options,headers={'Idempotency-Key':'part-fail'}).status_code==202
        assert terminal(client)['guide']==fallback
        replies.append({'sections':[{'anchor':'0','title':'预算','summary':'周五测试。'}]})
        for expected_code in (202,200):
            assert client.post(path+'/resume',json=options,headers={'Idempotency-Key':'part-ok'}).status_code==expected_code
        updated=terminal(client)['guide']
        assert updated['id']!=fallback['id'] and updated['sections'][0]['method']=='model'
        assert db.get_job(identifier)['result'] == original


@pytest.mark.parametrize('context_failure', [False, True])
def test_guide_budget_pause_resume_and_blank_sources(local, monkeypatch, context_failure):
    from audio_intel import transcript_guide as guide

    original = source(5)
    original['segments'][0]['text'] = ' '
    original['segments'][2]['text'] = '08:16 21:19'
    identifier = job(original)
    store.save_settings(PROFILE)
    path = f'/api/v1/jobs/{identifier}/transcript-guide'
    seen = []

    def fits(config, request):
        rows = json.loads(request['messages'][1]['content'])['sources']
        return len(rows) <= 2

    async def completion(client, request, activity=None):
        rows = json.loads(request['messages'][1]['content'])['sources']
        seen.append([key for key, _ in rows])
        if context_failure and len(seen) == 2:
            raise engine.ContextWindowError('Request exceeds context budget')
        engine.provider.usage_capture.get()['prompt_tokens'] = 11
        return json.dumps({'sections':[{'anchor':rows[0][0], 'title':'预算讨论', 'summary':'周五测试。'}]})

    def wait(client, state):
        for _ in range(250):
            activity = client.get(path+'/activity').json()
            if activity and activity['state'] == state:
                return activity
            time.sleep(.02)
        raise AssertionError(activity)

    monkeypatch.setattr(engine, 'request_fits', fits)
    monkeypatch.setattr(engine.provider, 'completion', completion)
    with TestClient(api.create_app()) as client:
        assert client.post(path+'/estimate', json={}).json() == {'estimated':3, 'recommended':4}
        assert seen == []
        assert client.post(path, headers={'Idempotency-Key':'start'}, json={'max_llm_calls':4 if context_failure else 1}).status_code == 202
        usage = wait(client, 'failed' if context_failure else 'paused')
        assert usage['done'] == 1 and usage['used'] == (2 if context_failure else 1)
        if context_failure:
            with db.connect() as c:
                c.execute('UPDATE transcript_guides SET error=? WHERE job_id=?',
                          (json.dumps({'code':'capacity','message':'Request exceeds context budget'}), identifier))
            assert client.get(path).json()['error_code'] == 'contextWindow'
        options = {'run_id':usage['run_id'], 'max_llm_calls':4 if context_failure else 3}
        headers = {'Idempotency-Key':'raise'}
        assert client.post(path+'/resume', json=options, headers=headers).status_code == 202
        assert client.post(path+'/resume', json=options, headers=headers).status_code == 200
        usage = wait(client, 'ready')
        assert usage['used'] == (4 if context_failure else 3) and usage['input_tokens'] == 33 and usage['output_tokens'] is None
        assert seen == [['1','3']] + ([['4']] if context_failure else []) + [['4'], ['1','4']]
        assert client.get(path).json()['guide']['usage']['state'] == 'ready'
        assert db.get_job(identifier)['result'] == original


def test_early_v31_status_migration_preserves_guide(local):
    from audio_intel import transcript_guide as guides, guide_usage

    original = source(2)
    identifier = job(original)
    other = job(source(1))
    with db.connect() as c:
        c.execute("INSERT INTO transcript_guides(job_id,state,config,used) VALUES(?,'paused','{}',3)", (identifier,))
        usage = guide_usage.activity(identifier)
        usage.pop('elapsed')
        published = {'id':'previous', 'source_hash':store.digest(guides.anchors(original)),
                     'sections':[], 'usage':usage}
        c.execute('UPDATE transcript_guides SET published=? WHERE job_id=?', (json.dumps(published), identifier))
        c.execute("ALTER TABLE transcript_guides DROP COLUMN elapsed")
    for _ in range(2):
        db.init_db()
    with TestClient(api.create_app()) as client:
        path = f'/api/v1/jobs/{identifier}/transcript-guide'
        status = client.get(path).json()
        assert status['state'] == 'paused' and status['guide']['id'] == 'previous'
        assert status['guide']['usage']['elapsed'] is None
        assert client.get(path+'/activity').json()['used'] == 3
        idle = f'/api/v1/jobs/{other}/transcript-guide'
        assert client.get(idle).json()['state'] == 'idle'
        assert client.get(idle+'/activity').json() is None


def test_guide_format_repair_at_context_boundary(monkeypatch):
    import asyncio
    from audio_intel import transcript_guide as guide

    rows = [('0', 0, '合成会议记录。' * 100)]
    config = {**PROFILE, 'context_length':65536}
    request = guide.prompt(config, rows)
    low, high = 0, config['context_length']
    while low < high:
        mid = (low + high) // 2
        if engine.request_fits({**config, 'context_length':mid}, request):
            high = mid
        else:
            low = mid + 1
    config['context_length'] = high
    assert guide.batch_fits(config, rows)
    request['messages'][0]['content'] += ' 上次输出格式有误。'
    assert not engine.request_fits(config, request)
    attempts = []
    async def structured(cfg, body):
        assert engine.request_fits(cfg, body)
        attempts.append(body)
        return {} if len(attempts)==1 else {'sections':[{'anchor':'0','title':'会议','summary':'会议记录。'}]}
    monkeypatch.setattr(engine, 'structured', structured)
    assert asyncio.run(guide.extract_sections(config, rows))[0]['anchor'] == '0'
    assert len(attempts) == 2


def test_salvages_valid_nodes_and_restores_pending_repair(monkeypatch):
    import asyncio
    from audio_intel import transcript_guide as guides
    rows = [(str(i), i, '内容包括报名日期和具体安排。') for i in range(4)]
    leaf = dict(anchor='1',title='报名',summary='确认报名日期。')
    reply = {'sections':[dict(anchor='2',title=' ',summary=''),
                         dict(anchor=0,title='日期',summary='会议讨论报名日期。',children=[leaf,leaf,dict(leaf,anchor='99')])]}
    saved = []
    calls = []
    async def structured(cfg, prompt):
        calls.append(cfg.get('_guide_repair',False))
        if cfg.get('_guide_repair'):
            raise TimeoutError()
        return reply
    monkeypatch.setattr(engine,'structured',structured)
    checkpoint = {}
    stats = {'invalid_nodes':0,'repaired_ranges':0}
    def save():
        saved.append(json.loads(json.dumps(checkpoint)))
    with pytest.raises(TimeoutError):
        asyncio.run(guides.reliable_notes(PROFILE,rows,lambda:2,stats,checkpoint,save))
    assert calls==[False,True]
    checkpoint=saved[-1]
    nodes=asyncio.run(guides.reliable_notes(PROFILE,rows,lambda:0,stats,checkpoint,save))
    assert calls==[False,True] and nodes[0]['title']=='日期'
    assert [n['title'] for n in nodes[0]['children']]==['报名']
    assert nodes[1]['method']=='source_excerpt' and nodes[1]['anchor']=='2'
    assert stats['invalid_nodes']==2


def test_outline_merge_fallback_is_chronological_and_bounded():
    from audio_intel import guide_outline
    notes=[dict(anchor=str(i),start=i,title='议题'+str(i),summary='讨论安排。') for i in range(50)]
    notes[24]['method']='source_excerpt'
    result=guide_outline.assemble(notes,None)
    flat=[n for c in result for n in [c,*c['children']]]
    assert len(result)==9 and all(len(c['children'])<=4 for c in result)
    assert [n['start'] for n in flat]==sorted(set(n['start'] for n in flat))
    assert any(n.get('method')=='source_excerpt' and n['anchor']=='24' for n in flat)
