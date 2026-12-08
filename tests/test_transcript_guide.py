import io
import json
import time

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
        return {'sections': [{'anchor': key, 'title': title, 'summary': 'Mike Smith 确认了时间。'}
                             for key,title in [('s0','预算'),('s2','结论')]]}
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
                    assert text.count('src="data:image/jpeg') == (2 if view=='full' else 0)
                else:
                    document = Document(io.BytesIO(response.content))
                    text = '\n'.join(p.text for p in document.paragraphs)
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
