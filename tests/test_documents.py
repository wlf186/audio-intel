from __future__ import annotations

import hashlib
import io
import json
import time
import uuid
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from audio_intel.document_text import extract, segment, length_sections, _member
from audio_intel.document_download import zip_stream, mp3_stream, lease, deletion_guard


def test_lossless_fallback_and_boundary_priority():
    text = '甲' * 850 + '\n\n' + '乙' * 147 + '。\n' + '丙' * 2500
    parts = length_sections(text, 1000)
    assert parts[0]['end'] == 852 and parts[0]['basis'] == 'paragraph'
    assert ''.join(text[p['start']:p['end']] for p in parts) == text
    for text in ['无标点' * 3000, ('Sentence.\n' * 1000), ('longword ' * 1500), '🙂e\u0301' * 3000]:
        parts = length_sections(text, 1000)
        assert ''.join(text[p['start']:p['end']] for p in parts) == text
        assert all(0 < p['end'] - p['start'] <= 2000 for p in parts)
        assert all(text[p['end']:p['end'] + 1] != '\u0301' for p in parts)
    assert length_sections('a'*1200, 1000) == [{'start':0,'end':1200,'basis':'remainder'}]
    assert length_sections('a'*2100, 1000)[0]['basis'] == 'forced'


def test_markdown_heading_level_prefix_and_long_chapter(tmp_path):
    source = tmp_path/'test.md'
    source.write_text('# Title\n\n## First\n\n'+ '内容。'*20000 +'\n\n### Subheading\n\n正文\n\n## Second\n\n尾声\n```py\nsecret code\n```\n![image](a.png)', encoding="utf-8")
    doc=extract(source,5000000,1000000)
    auto=segment(doc)
    assert len(auto['sections']) == 2
    assert auto['sections'][0]['title']=='First'
    assert auto['sections'][0]['char_count']>50000
    assert 'Subheading' in doc['text'] and 'secret code' not in doc['text']
    assert doc['warnings']
    length=segment(doc,'length',1000)
    assert len(length['sections'])>20
    assert ''.join(doc['text'][p['start']:p['end']] for p in auto['sections'])==doc['text']
    assert auto['preview_revision'] != length['preview_revision']


def test_epub_same_file_anchors_and_reading_order(tmp_path):
    assert _member('OPS/a.xhtml','#chapter') == ('OPS/a.xhtml','chapter')
    source=tmp_path/'test.epub'
    with zipfile.ZipFile(source,'w') as z:
        z.writestr('META-INF/container.xml','<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OPS/content.opf"/></rootfiles></container>')
        z.writestr('OPS/content.opf','<package xmlns="http://www.idpf.org/2007/opf"><manifest><item id="c" href="a.xhtml"/><item id="n" href="toc.ncx" media-type="application/x-dtbncx+xml"/></manifest><spine><itemref idref="c"/><itemref idref="c"/></spine></package>')
        z.writestr('OPS/a.xhtml','<html><body><p>Preface</p><div id="a">First body</div><div id="b">Second body</div></body></html>')
        z.writestr('OPS/toc.ncx','<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap><navPoint><navLabel><text>Second</text></navLabel><content src="a.xhtml#b"/></navPoint><navPoint><navLabel><text>First</text></navLabel><content src="a.xhtml#a"/></navPoint></navMap></ncx>')
    doc=extract(source,5000000,1000000)
    parts=segment(doc)['sections']
    assert [p['title'] for p in parts][-2:] == ['First','Second']
    assert doc['text'].count('First body') == 1
    assert ''.join(doc['text'][p['start']:p['end']] for p in parts)==doc['text']
    with pytest.raises(ValueError):
        extract(source,5000000,10)
    with pytest.raises(ValueError):
        _member('OPS/a.xhtml','../../etc/passwd')


@pytest.fixture
def document_client(tmp_path,monkeypatch):
    import audio_intel.api as api
    import audio_intel.db as db
    import audio_intel.worker as worker
    import audio_intel.purge as purge
    import tts.pipeline as pipeline
    from audio_intel.config import settings
    local=replace(settings,data_dir=tmp_path/'data',temp_dir=tmp_path/'tmp',mock_mode=True,min_free_disk_bytes=0,enabled_services=frozenset({'tts','asr'}),max_queued_tts=10)
    for module in [api,db,worker,purge,pipeline]:
        monkeypatch.setattr(module,'settings',local)
    with TestClient(api.create_app()) as client:
        yield client,local


def import_document(client,text='# One\n\nHello.\n\n# Two\n\nWorld.'):
    headers={'Idempotency-Key':uuid.uuid4().hex}
    payload={'files':{'file':('test.md',text.encode(),'text/markdown')},'headers':headers}
    response=client.post('/api/v1/tts/document-imports',**payload)
    assert response.status_code==202,response.text
    identifier=response.json()['id']
    replay=client.post('/api/v1/tts/document-imports',**payload)
    assert replay.status_code==200 and replay.json()['id']==identifier
    deadline=time.monotonic()+15
    while time.monotonic()<deadline:
        record=client.get('/api/v1/tts/document-imports/'+identifier).json()
        if record['state']=='ready':break
        assert record['state']!='failed',record
        time.sleep(.05)
    assert record['state']=='ready',record
    preview=client.post(f'/api/v1/tts/document-imports/{identifier}/preview',json={}).json()
    return identifier,preview


def submit_document(client,identifier,preview,**kwargs):
    data={'document_import_id':identifier,'preview_revision':preview['preview_revision'],'section_ids':[s['id'] for s in preview['sections']],'compute_device':'cpu','speaker':'Vivian',**kwargs}
    headers={'Idempotency-Key':uuid.uuid4().hex}
    response=client.post('/api/v1/tts/document-jobs',data=data,headers=headers)
    assert response.status_code==202,response.text
    replay=client.post('/api/v1/tts/document-jobs',data=data,headers=headers)
    assert replay.status_code==200,replay.text
    assert replay.json()['id']==response.json()['id']
    return response.json(),data


def test_reference_sections_skip_audio_and_remain_in_full_book_exports(document_client):
    from audio_intel import db
    from audio_intel.document_narration import KINDS, REFERENCE_KINDS
    from audio_intel.worker import JobContext
    import tts.pipeline as pipeline

    client, config = document_client
    bibliographic_entry = 'A source detail.'
    index_entry = 'Appendix topic, 56'
    text = ('# First\n\nThe first chapter begins with an example for the reader.\n\n'
            '# Second\n\nThe second chapter expands on the previous example.\n\n'
            f'# References\n\n[1] {bibliographic_entry}\n\n[2] Second work.\n\n[3] Third work.\n\n'
            f'# Index\n\n{index_entry}\n\nBooks, 16\n\nChapters, 23\n\nDates, 41\n\nEvents, 70\n')
    identifier, preview = import_document(client, text)
    assert set(preview['narration_options']['skip_kinds']) == set(KINDS)
    playable = [s for s in preview['sections'] if s['speakable']]
    assert [s['title'] for s in playable] == ['First', 'Second']
    assert all(not s['spoken_chars'] for s in preview['sections'][2:])
    restored = client.post(f'/api/v1/tts/document-imports/{identifier}/preview', json={
        'narration_options': {'skip_kinds': list(set(KINDS) - set(REFERENCE_KINDS))}
    }).json()
    assert all(s['speakable'] for s in restored['sections'])

    def complete(sections):
        job, _ = submit_document(client, identifier, preview, section_ids=[s['id'] for s in sections])
        assert job['request']['document']['section_count'] == len(sections)
        root = config.jobs_dir / job['id']
        manifest = json.loads((root/'input/document.json').read_text(encoding='utf-8'))
        assert [s['id'] for s in manifest['sections']] == [s['id'] for s in sections]
        assert set(manifest['plans']) == {s['id'] for s in sections}
        assert bibliographic_entry not in json.dumps(manifest['plans'])
        assert index_entry not in json.dumps(manifest['plans'])
        result = pipeline.process_job(JobContext(db.get_job(job['id']), 'test'))
        db.finish_job(job['id'], 'succeeded', result_json=result)
        assert len(result['artifacts']) == len(sections)
        return f"/api/v1/jobs/{job['id']}/document", manifest

    url, manifest = complete(playable)
    assert [s['title'] for s in manifest['read_only_sections']] == ['References', 'Index']
    estimate = client.get(url+'/estimate').json()
    for mode in ('reader', 'html_complete'):
        response = client.get(url+'/download', params={'mode': mode})
        assert response.status_code == 200
        assert response.text.index('The second chapter') < response.text.index(bibliographic_entry) < response.text.index(index_entry)
        assert response.text.count(' · 仅阅读</a>') == 2
        assert response.text.count('data-src="') == 2
    assert abs(estimate['original_bytes'] - len(response.content)) < 512
    assert estimate['read_only_count'] == 2 and not estimate['has_cover']
    selected = {'section_ids': [playable[-1]['id']]}
    book_url = url + '/download?mode=html_complete'
    subset = client.post(book_url, data=selected)
    assert subset.status_code == 200, subset.text[:300]
    assert subset.text.count('data-src="') == 1 and bibliographic_entry in subset.text
    assert 'The first chapter begins' not in subset.text
    without = {**selected, 'include_read_only': 'false'}
    stripped = client.post(book_url, data=without)
    assert stripped.status_code == 200 and bibliographic_entry not in stripped.text and index_entry not in stripped.text
    assert subset.text.split('data-book="')[1].split('"')[0] != stripped.text.split('data-book="')[1].split('"')[0]
    size = client.post(url+'/estimate', data=without).json()
    assert size['read_only_count'] == 2 and 'chapters_bytes' not in size
    assert abs(size['original_bytes'] - len(stripped.content)) < 512
    assert client.get(book_url).content == response.content

    archived = client.get(url+'/download', params={'mode': 'html_sections'})
    assert abs(estimate['chapters_bytes'] - len(archived.content)) < 4096
    with zipfile.ZipFile(io.BytesIO(archived.content)) as files:
        assert len(files.namelist()) == 3
        reference = files.read('reference-material.html').decode()
        assert bibliographic_entry in reference and index_entry in reference
        assert '<audio' not in reference
    chapter = client.get(url+'/download', params={'mode': 'html_section', 'section_id': playable[-1]['id']})
    assert bibliographic_entry not in chapter.text

    partial, manifest = complete(playable[:1])
    assert 'read_only_sections' not in manifest
    response = client.get(partial+'/download', params={'mode': 'html_complete'})
    assert bibliographic_entry not in response.text and index_entry not in response.text


def test_length_segmentation_preserves_multiple_read_only_sections(monkeypatch):
    from types import SimpleNamespace
    from audio_intel import document_api, document_narration

    body = 'Read this. ' * 91 + '\n\n' + 'More text. ' * 91 + '\n\n'
    references = 'References\n\n' + ('Work reference. ' * 61 + '\n\n') * 3
    source = body + references
    parsed = {'text': source, 'text_hash': hashlib.sha256(source.encode()).hexdigest(),
              'version': 3, 'title': 'Book', 'headings': [],
              'annotations': [document_narration.annotation(len(body), len(source), 'bibliography', 'test')]}
    document_narration.finish_analysis(parsed)
    monkeypatch.setattr(document_api, 'load_document', lambda *_: ({}, parsed))
    config = SimpleNamespace(max_document_chars=10_000, max_document_sections=20)
    preview = document_narration.preview(parsed, 'length', 1000, config.max_document_sections)
    chosen = [s['id'] for s in preview['sections'] if s['speakable']]
    result = document_api.prepare(config, 'book', preview['preview_revision'], chosen, 'length', 1000)
    assert len(result['sections']) == 2
    assert len(result['read_only_sections']) == 3
    assert ''.join(source[s['start']:s['end']] for s in result['read_only_sections']) == references


def test_document_contract_checkpoint_resume_streams_and_purge(document_client,monkeypatch):
    import os
    real_sync = os.fsync
    def writable_sync(fd):
        # Emulate Windows' writable-descriptor requirement on every platform.
        os.write(fd, b'')
        real_sync(fd)
    monkeypatch.setattr(os, 'fsync', writable_sync)
    client,local=document_client
    from audio_intel import db,document_store
    from audio_intel.worker import JobContext
    import tts.pipeline as pipeline
    from tts.document import retry_delay
    identifier,preview=import_document(client)
    job,data=submit_document(client,identifier,preview)
    assert 'text' not in job['request'] and job['request']['document']['section_count']==2
    assert client.post('/api/v1/tts/document-jobs',data={**data,'unexpected':'x'},headers={'Idempotency-Key':uuid.uuid4().hex}).status_code==422
    assert client.post('/api/v1/tts/document-jobs',data={**data,'preview_revision':'stale'},headers={'Idempotency-Key':uuid.uuid4().hex}).status_code==409
    assert client.post('/api/v1/tts/jobs',data={'text':'x'*50001},headers={'Idempotency-Key':uuid.uuid4().hex}).status_code==422
    context=JobContext(db.get_job(job['id']),'test')
    original=pipeline.mock_speech
    calls=0
    def fail_second(text):
        nonlocal calls
        calls+=1
        if text.startswith('Two'):raise MemoryError('test oom')
        return original(text)
    monkeypatch.setattr(pipeline,'mock_speech',fail_second)
    with pytest.raises(MemoryError):pipeline.process_job(context)
    rows=document_store.sections(job['id'])
    assert [p['state'] for p in rows]==['complete','generating']
    audio_url = f"/api/v1/jobs/{job['id']}/document/sections/{rows[0]['id']}/audio"
    assert client.get(audio_url,headers={"Range":"bytes=0-9"}).status_code == 206
    assert client.get(audio_url.replace(rows[0]['id'],rows[1]['id'])).status_code == 404
    first=Path(rows[0]['artifact']['path']);before=(first.stat().st_mtime_ns,first.read_bytes())
    assert not list(context.output_dir.glob('*.partial'))
    assert retry_delay(job,MemoryError())==30
    assert retry_delay(job,MemoryError())==120
    assert retry_delay(job,MemoryError()) is None
    assert retry_delay(job,ValueError()) is None
    monkeypatch.setattr(pipeline,'mock_speech',original)
    result=pipeline.process_job(context)
    assert before==(first.stat().st_mtime_ns,first.read_bytes())
    assert len(result['artifacts'])==2 and all(p.suffix=='.mp3' for p in context.output_dir.iterdir())
    db.finish_job(job['id'],'succeeded',result_json=result)
    from audio_intel.waveforms import cached
    assert all(cached(Path(a['path'])) is not None for a in result['artifacts'])
    files=[(a['name'],Path(a['path'])) for a in result['artifacts']]
    import base64
    endpoint = f"/api/v1/jobs/{job['id']}/document/download"
    whole = client.get(endpoint, params={"mode":"html_complete"})
    assert whole.status_code == 200 and 'data-at="' in whole.text
    import av
    import re
    for mode in ("complete", "html_complete"):
        response = client.get(endpoint, params={"mode":mode, "quality":"compact"})
        assert response.status_code == 200
        assert "-lite." in response.headers["content-disposition"]
        payloads = [response.content] if mode == "complete" else [
            base64.b64decode(block, validate=True) for block in
            re.findall(rb'<script type="application/octet-stream" id="audio\d+">(.*?)</script>', response.content)
        ]
        assert len(payloads) == (1 if mode == "complete" else len(files))
        for payload in payloads:
            with av.open(io.BytesIO(payload)) as audio:
                assert audio.streams.audio[0].bit_rate == 32000
                assert next(audio.decode(audio=0)).samples > 0
    assert client.get(endpoint, params={"mode":"reader", "quality":"compact"}).status_code == 422
    archived = client.get(endpoint, params={"mode":"html_sections"})
    with zipfile.ZipFile(io.BytesIO(archived.content)) as archive:
        for section, (name, path) in zip(result['document']['sections'], files, strict=True):
            single = client.get(endpoint, params={"mode":"html_section","section_id":section["id"]})
            assert single.content == archive.read(Path(name).with_suffix(".html").name)
            encoded = base64.b64encode(path.read_bytes())
            assert encoded in single.content and encoded in whole.content
    online = client.get(endpoint, params={"mode":"reader"})
    assert online.headers['content-disposition'].startswith('inline')
    assert encoded not in online.content
    assert client.get(endpoint, params={"mode":"html_section","section_id":"missing"}).status_code == 404
    streamed=client.get(f"/api/v1/jobs/{job['id']}/document/download?mode=sections")
    assert streamed.status_code==200 and streamed.headers['accept-ranges']=='none'
    with zipfile.ZipFile(io.BytesIO(streamed.content)) as archive:
        assert archive.namelist()==[a[0] for a in files]
        for name,path in files:assert archive.read(name)==path.read_bytes()
    complete=client.get(f"/api/v1/jobs/{job['id']}/document/download?mode=complete")
    assert complete.status_code==200 and complete.headers['x-accel-buffering']=='no'
    import av
    with av.open(io.BytesIO(complete.content)) as audio:
        samples=sum(frame.samples for frame in audio.decode(audio=0))
    assert samples>0
    individual=client.get(f"/api/v1/jobs/{job['id']}/artifacts/{files[0][0]}",headers={'Range':'bytes=0-99'})
    assert individual.status_code==206,individual.text[:200]
    summaries=client.get('/api/v1/jobs').json()['items']
    assert 'result' not in summaries[0] and 'request' not in summaries[0]
    assert client.delete('/api/v1/tts/document-imports/'+identifier).status_code==204
    with lease(job['id'],2):
        assert client.delete('/api/v1/jobs/'+job['id']+'?purge=true').status_code==409
    assert client.delete('/api/v1/jobs/'+job['id']+'?purge=true').status_code==204


def test_download_guards_and_zip_bounded_chunks(tmp_path):
    path=tmp_path/'audio.mp3';path.write_bytes(b'a'*2000000)
    chunks=list(zip_stream([('001.mp3',path)]))
    assert max(map(len,chunks))<270000
    with zipfile.ZipFile(io.BytesIO(b''.join(chunks))) as z:assert z.read('001.mp3')==path.read_bytes()
    with deletion_guard('x') as allowed:
        assert allowed
        with pytest.raises(RuntimeError):
            with lease('x',2):pass
    with lease('x',1):
        with deletion_guard('x') as allowed:assert not allowed
        with pytest.raises(RuntimeError):
            with lease('y',1):pass


def test_zip64_over_four_gib_without_export_file(tmp_path):
    import struct
    path=tmp_path/'sparse.mp3'
    with path.open('wb') as f:f.truncate(2**32+1024)
    total=0;tail=b'';peak=0
    for chunk in zip_stream([('large.mp3',path)]):
        peak=max(peak,len(chunk));total+=len(chunk);tail=(tail+chunk)[-1024:]
    assert total>2**32 and peak<270000
    assert b'PK\x06\x06' in tail and b'PK\x06\x07' in tail
    assert b'large.mp3' in tail


def test_million_characters_bounded_audio_and_resume(document_client,monkeypatch):
    import tracemalloc
    import numpy as np
    from audio_intel import db,document_store
    from audio_intel.worker import JobContext
    import tts.pipeline as pipeline
    from audio_intel.utils import atomic_json
    client,local=document_client
    text='正文测试。'*200000
    parsed={'text':text,'text_hash':hashlib.sha256(text.encode()).hexdigest(),'headings':[]}
    preview=segment(parsed,'length',10000)
    request={'purpose':'tts_document','model':'qwen3-tts-0.6b','voice_mode':'preset','speaker':'Vivian','compute_device':'cpu','language':'Chinese','document':{'text_hash':parsed['text_hash'],'total_chars':len(text),'title':'million'},'accelerate_single_task':False}
    job=db.create_job('tts','million',request)
    root=local.jobs_dir/job['id']/'input';root.mkdir(parents=True)
    (root/'document.txt').write_text(text, encoding="utf-8")
    atomic_json(root/'document.json',{'contract_version':1,'sections':preview['sections']})
    context=JobContext(job,'test')
    monkeypatch.setattr(context,'progress',lambda *a,**k:None)
    calls=0
    def short_mock(text):
        nonlocal calls
        assert len(text)<=300
        calls+=1
        return np.zeros(240,dtype=np.float32),24000
    monkeypatch.setattr(pipeline,'mock_speech',short_mock)
    tracemalloc.start()
    try:
        result=pipeline.process_job(context)
        peak=tracemalloc.get_traced_memory()[1]
    finally:tracemalloc.stop()
    assert peak<80*1024**2
    assert calls>3000 and len(result['artifacts'])==len(preview['sections'])
    assert all(p['state']=='complete' for p in document_store.sections(job['id']))
    assert not list(context.output_dir.glob('*.wav'))


def test_import_failure_conflict_and_auth(document_client):
    client,_=document_client
    key={'Idempotency-Key':uuid.uuid4().hex}
    route='/api/v1/tts/document-imports'
    assert client.post(route,files={'file':('a.txt',b'hello')}).status_code==400
    response=client.post(route,files={'file':('a.txt',b'hello')},headers=key)
    assert response.status_code==202
    assert client.post(route,files={'file':('a.txt',b'changed')},headers=key).status_code==409
    assert client.post(route,files={'file':('a.exe',b'hello')},headers={'Idempotency-Key':uuid.uuid4().hex}).status_code==422
    response=client.post(route,files={'file':('a.pdf',b'not PDF')},headers={'Idempotency-Key':uuid.uuid4().hex})
    identifier=response.json()['id']
    end=time.monotonic()+15
    while time.monotonic()<end:
        state=client.get(route+'/'+identifier).json()
        if state['state']=='failed':break
        time.sleep(.05)
    assert state['state']=='failed' and state['error']
    assert client.post(route+'/'+identifier+'/preview',json={}).status_code==409


def test_document_section_summary_spans_all_completed_sections(document_client):
    from audio_intel import db, document_store

    client, local = document_client
    identifier, preview = import_document(client, '\n'.join(f'# Section {i}\n\nSample text.\n' for i in range(1, 30)))
    job, _ = submit_document(client, identifier, preview)
    job_id = job['id']
    endpoint = f'/api/v1/jobs/{job_id}/document/section-summary'
    assert client.get(endpoint).json() == {
        'total': 29, 'generating_position': None, 'completed': [], 'selected_audio': None, 'missing': [],
    }
    assert db.claim_job('tts', 'summary-test')['id'] == job_id
    sections = preview['sections']
    document_store.ensure_sections(job_id, sections)
    db.update_job_progress(job_id, .23, 'Document synthesis', 'document_synthesis')
    completed = sections[:5] + [sections[20]]
    for section in completed:
        document_store.checkpoint(job_id, section['id'], 'complete', {
            'path': '/private/media.mp3', 'duration': 20.0, 'waveform': [.15, .25],
        })
    document_store.checkpoint(job_id, sections[5]['id'], 'generating')
    cache = local.jobs_dir / job_id / 'document-cache'
    cache.mkdir()
    (cache / (sections[8]['id'] + '.gaps.json')).write_text('[1, 3]', encoding='utf-8')
    result = client.get(endpoint).json()
    assert result['total'] == 29 and result['generating_position'] == 6
    assert [row['position'] for row in result['completed']] == [1, 2, 3, 4, 5, 21]
    assert result['missing'][0]['missing_chunks'] == [1, 3]
    assert result['selected_audio'] == {'id': sections[0]['id'], 'duration': 20.0, 'waveform': [.15, .25]}
    legacy = sections[20]['id']
    document_store.checkpoint(job_id, legacy, 'complete', {'name': 'legacy.mp3'})
    selected = client.get(endpoint, params={'section_id': legacy}).json()
    assert selected['selected_audio'] == {'id': legacy, 'duration': None, 'waveform': None}
    assert client.get('/api/v1/jobs/unknown/document/section-summary').status_code == 404


def test_stale_document_requires_manual_resume(document_client):
    from audio_intel import db,document_store
    client,local=document_client
    identifier,preview=import_document(client)
    job,_=submit_document(client,identifier,preview)
    claimed=db.claim_job('tts','stale')
    assert claimed['id']==job['id']
    document_store.ensure_sections(job['id'],preview['sections'])
    document_store.checkpoint(job['id'],preview['sections'][0]['id'],'complete',{'name':'one.mp3'})
    partial=local.jobs_dir/job['id']/'output/document-test.partial';partial.parent.mkdir(exist_ok=True);partial.write_bytes(b'incomplete')
    assert db.recover_stale('tts')==1
    assert db.get_job(job['id'])['state']=='failed'
    assert not partial.exists()
    assert document_store.sections(job['id'])[0]['state']=='complete'
    assert client.post('/api/v1/jobs/'+job['id']+'/retry').status_code==200
    assert document_store.sections(job['id'])[0]['state']=='complete'


def test_authenticated_document_routes(tmp_path,monkeypatch):
    import audio_intel.api as api
    import audio_intel.db as db
    from audio_intel.config import settings
    local=replace(settings,data_dir=tmp_path/'data',temp_dir=tmp_path/'tmp',api_key='test-document-key',mock_mode=True,min_free_disk_bytes=0)
    monkeypatch.setattr(api,'settings',local);monkeypatch.setattr(db,'settings',local)
    with TestClient(api.create_app()) as client:
        assert client.get('/api/v1/tts/document-imports').status_code==401
        assert client.get('/api/v1/jobs/unknown/document/download?mode=complete').status_code==401
        assert client.get('/api/v1/jobs/unknown/document/section-summary').status_code==401
        headers={'Authorization':'Bearer test-document-key','Idempotency-Key':uuid.uuid4().hex}
        response=client.post('/api/v1/tts/document-imports',headers=headers,files={'file':('auth.txt',b'hello')})
        assert response.status_code==202,response.text
        assert client.get('/api/v1/tts/document-imports',headers={'Authorization':'Bearer test-document-key'}).status_code==200


def test_document_voiceprint_replay_keeps_submitted_snapshot(document_client):
    from audio_intel import db
    client,local=document_client
    identifier,preview=import_document(client)
    person=db.create_voiceprint_person('Document voice')
    source=local.voiceprints_dir/'source.wav';source.parent.mkdir(parents=True,exist_ok=True);source.write_bytes(b'original sample')
    sample=db.create_voiceprint_sample(person['id'],state='ready',audio_path=str(source),transcript='original text',language='Chinese',duration=2)
    data={'document_import_id':identifier,'preview_revision':preview['preview_revision'],'section_ids':[p['id'] for p in preview['sections']],'voice_mode':'voiceprint','voiceprint_sample_id':sample['id'],'compute_device':'cpu'}
    headers={'Idempotency-Key':uuid.uuid4().hex}
    first=client.post('/api/v1/tts/document-jobs',data=data,headers=headers)
    assert first.status_code==202,first.text
    request=first.json()['request'];reference=Path(request['reference_audio_path'])
    assert reference.read_bytes()==b'original sample'
    db.update_voiceprint_sample(sample['id'],transcript='changed text')
    source.write_bytes(b'changed sample')
    replay=client.post('/api/v1/tts/document-jobs',data=data,headers=headers)
    assert replay.status_code==200,replay.text
    assert replay.json()['request']['reference_text']=='original text'
    assert reference.read_bytes()==b'original sample'


def test_document_idempotent_replay_after_import_deletion(document_client):
    client,_=document_client
    identifier,preview=import_document(client)
    data={'document_import_id':identifier,'preview_revision':preview['preview_revision'],'section_ids':[p['id'] for p in preview['sections']],'compute_device':'cpu','speaker':'Vivian'}
    headers={'Idempotency-Key':uuid.uuid4().hex}
    first=client.post('/api/v1/tts/document-jobs',data=data,headers=headers)
    assert first.status_code==202
    assert client.delete('/api/v1/tts/document-imports/'+identifier).status_code==204
    replay=client.post('/api/v1/tts/document-jobs',data=data,headers=headers)
    assert replay.status_code==200 and replay.json()['id']==first.json()['id']
    assert client.post('/api/v1/tts/document-jobs',data={**data,'speaker':'Ryan'},headers=headers).status_code==409


def test_mp3_remux_preserves_order_and_duration(tmp_path):
    import av
    import numpy as np
    files=[]
    rate=24000
    for number,frequency in enumerate((330,880),1):
        path=tmp_path/f'{number}.mp3'
        values=(.2*np.sin(2*np.pi*frequency*np.arange(rate*2)/rate)).astype(np.float32).reshape(1,-1)
        with av.open(str(path),'w',format='mp3') as output:
            stream=output.add_stream('libmp3lame',rate=rate);stream.layout='mono';stream.bit_rate=96000
            for start in range(0,values.shape[1],8192):
                frame=av.AudioFrame.from_ndarray(values[:,start:start+8192],format='fltp',layout='mono');frame.sample_rate=rate
                for packet in stream.encode(frame):output.mux(packet)
            for packet in stream.encode():output.mux(packet)
        files.append((path.name,path))
    with av.open(io.BytesIO(b''.join(mp3_stream(files)))) as source:
        decoded=np.concatenate([frame.to_ndarray().reshape(-1) for frame in source.decode(audio=0)])
    # Nonseekable MP3 retains per-section encoder delay/tail padding. At
    # 24 kHz each MPEG-2 frame has 576 samples; budget three per section.
    assert 0 <= len(decoded)-rate*4 <= len(files)*3*576
    for offset,expected in ((rate//2,330),(rate*5//2,880)):
        spectrum=np.abs(np.fft.rfft(decoded[offset:offset+rate//2]))
        assert abs(np.argmax(spectrum)*2-expected)<10


def test_single_markdown_wrapper_uses_length_fallback(tmp_path):
    source=tmp_path/'single.md'
    source.write_text('# Document title\n\n'+('Plain paragraph.\n\n'*5000), encoding="utf-8")
    doc=extract(source,5000000,1000000)
    preview=segment(doc)
    assert len(preview['sections'])>5
    assert all(p['char_count']<=20000 for p in preview['sections'])
    assert ''.join(doc['text'][p['start']:p['end']] for p in preview['sections'])==doc['text']


@pytest.mark.parametrize('multipart', [False, True])
def test_document_large_selection_and_stable_sections(document_client, multipart):
    client, local = document_client
    from audio_intel import document_store
    identifier, preview = import_document(client, '\n'.join(f'# Chapter {i}\n\nBody {i}.\n' for i in range(2000)))
    assert len(preview['sections']) == 2000
    for count in (1000, 1001, 2000):
        data = {'document_import_id': identifier, 'preview_revision': preview['preview_revision'],
                'section_ids': [s['id'] for s in preview['sections'][:count]], 'compute_device': 'cpu', 'speaker': 'Vivian'}
        kwargs = {'files': [(key, (None, value)) for key, values in data.items() for value in (values if isinstance(values, list) else [values])]} if multipart else {'data': data}
        response = client.post('/api/v1/tts/document-jobs', headers={'Idempotency-Key': uuid.uuid4().hex}, **kwargs)
        assert response.status_code == 202, response.text
        job = response.json()
    endpoint = f"/api/v1/jobs/{job['id']}/document/sections?offset=10&limit=2"
    before = client.get(endpoint).json()
    document_store.ensure_sections(job['id'], preview['sections'])
    after = client.get(endpoint).json()
    assert before['total'] == after['total'] == 2000
    for a, b in zip(before['items'], after['items']):
        assert set(a) == set(b)
        assert {k: v for k, v in a.items() if k != 'updated_at'} == {k: v for k, v in b.items() if k != 'updated_at'}
        assert a['start'] == a['start_offset'] and a['end'] == a['end_offset']
        assert a['char_count'] == a['end'] - a['start']
    data['section_ids'].append(data['section_ids'][0])
    assert client.post('/api/v1/tts/document-jobs', headers={'Idempotency-Key': uuid.uuid4().hex}, data=data).status_code == 422


def test_blank_sections_merge_without_losing_text_or_legacy_ids():
    from audio_intel.document_text import digest
    text = '\n\nFirst\n\n  \nSecond\n  '
    doc = {'version': 2, 'text': text, 'text_hash': 'test', 'headings': [
        {'offset': n, 'level': 1, 'title': title, 'basis': 'bookmark'}
        for n, title in [(0, 'Blank cover'), (2, 'First'), (9, 'Blank page'), (12, 'Second'), (19, 'Blank tail')]
    ], 'page_offsets': [0, 2, 9, 12, 19]}
    result = segment(doc)
    assert len(result['sections']) == 2
    assert all(text[s['start']:s['end']].strip() for s in result['sections'])
    assert ''.join(text[s['start']:s['end']] for s in result['sections']) == text
    assert result['preview_revision'] != digest([2, 'test', 'auto', 10000])
    assert segment({'text': 'hello', 'text_hash': 'old'})['preview_revision'] == digest([1, 'old', 'auto', 10000])
    with pytest.raises(ValueError, match='no speakable'):
        segment({'text': ' \n\n', 'text_hash': 'blank'})


def test_document_upload_stream_limits_disconnect_and_no_spooling(tmp_path):
    import asyncio
    from fastapi import HTTPException
    from starlette.requests import Request, ClientDisconnect
    from audio_intel.document_upload import receive_document
    body = b'--boundary\r\nContent-Disposition: form-data; name="file"; filename="a.txt"\r\n\r\n' + b'x' * 4096 + b'\r\n--boundary--\r\n'

    async def check(limit, disconnect=False):
        position = 0
        async def receive():
            nonlocal position
            if disconnect and position >= 300:
                return {'type': 'http.disconnect'}
            chunk = body[position:position + 100]
            position += len(chunk)
            return {'type': 'http.request', 'body': chunk, 'more_body': position < len(body)}
        request = Request({'type': 'http', 'method': 'POST', 'path': '/', 'headers': [(b'content-type', b'multipart/form-data; boundary=boundary')]}, receive)
        path = tmp_path / uuid.uuid4().hex
        try:
            return await receive_document(request, path, limit)
        finally:
            if path.exists():
                assert path.stat().st_size <= limit
                path.unlink()  # A closed handle is required for this on Windows.
    assert asyncio.run(check(4096))[2] == 4096
    with pytest.raises(HTTPException) as error:
        asyncio.run(check(1000))
    assert error.value.status_code == 413
    with pytest.raises(ClientDisconnect):
        asyncio.run(check(4096, True))


def test_document_admission_before_body_and_reserved_bytes(document_client, monkeypatch):
    client, local = document_client
    from audio_intel import document_upload
    admission = client.app.state.admission
    monkeypatch.setattr(admission, 'disk_free', lambda: local.max_document_bytes + 1)
    decision = client.portal.call(admission.reserve_upload, local.max_document_bytes)
    assert decision.accepted
    calls = []
    original = document_upload.receive_document
    async def spy(*args, **kwargs):
        calls.append(True)
        return await original(*args, **kwargs)
    monkeypatch.setattr(document_upload, 'receive_document', spy)
    try:
        response = client.post('/api/v1/tts/document-imports', headers={'Idempotency-Key': uuid.uuid4().hex}, files={'file': ('test.txt', b'hello')})
        assert response.status_code == 429 and 'Retry-After' in response.headers
        assert not calls
    finally:
        client.portal.call(admission.release_upload, decision.reserved_bytes)
    assert admission.active == 0 and admission._bytes == 0
    assert not list((local.data_dir / 'documents').glob('*'))


def test_import_retry_pagination_storage_and_snapshot_delete_guard(document_client):
    import concurrent.futures
    from audio_intel import document_store, db
    client, local = document_client
    identifier, preview = import_document(client)
    endpoint = '/api/v1/tts/document-imports/' + identifier
    assert client.post(endpoint + '/retry').status_code == 409
    document_store.update_import(identifier, state='failed', error='transient parser failure')
    response = client.post(endpoint + '/retry')
    assert response.status_code == 202, response.text
    deadline = time.monotonic() + 10
    while client.get(endpoint).json()['state'] != 'ready' and time.monotonic() < deadline:
        time.sleep(.05)
    page = client.get('/api/v1/tts/document-imports?offset=0&limit=1').json()
    assert len(page) == 1 and page[0]['storage_bytes'] > page[0]['size_bytes']
    assert client.get('/api/v1/tts/document-imports?offset=1&limit=1').json() == []
    with document_store.import_files(), concurrent.futures.ThreadPoolExecutor() as pool:
        assert pool.submit(client.delete, endpoint).result().status_code == 409
    job, _ = submit_document(client, identifier, preview)
    assert client.delete(endpoint).status_code == 204
    assert client.get(endpoint).status_code == 404
    assert (local.jobs_dir / job['id'] / 'input/document.txt').is_file()
    assert client.get(f"/api/v1/jobs/{job['id']}/document/sections").status_code == 200
    assert client.post(endpoint + '/retry').status_code == 404


def test_document_download_problem_contains_retry_delay(document_client):
    client, local = document_client
    from audio_intel import db
    identifier, preview = import_document(client)
    job, _ = submit_document(client, identifier, preview)
    db.update_job(job['id'], state='succeeded', result={'artifacts': []})
    with lease('other', 1), lease('another', 2):
        response = client.get(f"/api/v1/jobs/{job['id']}/document/download?mode=sections")
    assert response.status_code == 429
    assert response.json()['retry_after_seconds'] == int(response.headers['Retry-After'])


@pytest.mark.parametrize('encoding', ['/UniGB-UTF16-H', '/UniGB-UTF16-V'])
def test_pdf_unigb_utf16_text_is_preserved(tmp_path: Path, encoding: str) -> None:
    from pypdf import PdfWriter
    from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, NumberObject, TextStringObject

    writer = PdfWriter()
    page = writer.add_blank_page(612, 792)
    descendant = DictionaryObject({
        NameObject('/Type'): NameObject('/Font'),
        NameObject('/Subtype'): NameObject('/CIDFontType0'),
        NameObject('/BaseFont'): NameObject('/STSong-Light'),
        NameObject('/CIDSystemInfo'): DictionaryObject({
            NameObject('/Registry'): TextStringObject('Adobe'),
            NameObject('/Ordering'): TextStringObject('GB1'),
            NameObject('/Supplement'): NumberObject(4),
        }),
        NameObject('/DW'): NumberObject(1000),
    })
    # Without a ToUnicode map, the declared CID encoding must decode the text.
    font = DictionaryObject({
        NameObject('/Type'): NameObject('/Font'),
        NameObject('/Subtype'): NameObject('/Type0'),
        NameObject('/BaseFont'): NameObject('/STSong-Light'),
        NameObject('/Encoding'): NameObject(encoding),
        NameObject('/DescendantFonts'): ArrayObject([writer._add_object(descendant)]),
    })
    page[NameObject('/Resources')] = DictionaryObject({
        NameObject('/Font'): DictionaryObject({NameObject('/F1'): writer._add_object(font)}),
    })
    text = '中文转写测试'
    stream = DecodedStreamObject()
    stream.set_data(f'BT /F1 12 Tf 50 700 Td <{text.encode("utf-16-be").hex()}> Tj ET'.encode('ascii'))
    page[NameObject('/Contents')] = writer._add_object(stream)
    path = tmp_path / 'unigb.pdf'
    writer.write(path)

    assert extract(path, 100000, 100000)['text'].strip() == text


def test_pdf_blank_bookmark_does_not_create_an_audio_item(tmp_path):
    from pypdf import PdfWriter
    from pypdf.generic import NameObject, DecodedStreamObject, DictionaryObject
    writer = PdfWriter()
    for i in range(3):
        page = writer.add_blank_page(612, 792)
        if i:
            font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica")})
            page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
            stream = DecodedStreamObject()
            stream.set_data(f'BT /F1 12 Tf 50 700 Td (Body page {i}.) Tj ET'.encode())
            page[NameObject('/Contents')] = writer._add_object(stream)
        writer.add_outline_item(('Blank cover', 'First', 'Second')[i], i)
    path = tmp_path / 'bookmarks.pdf'
    writer.write(path)
    parsed = extract(path, 100000, 100000)
    preview = segment(parsed)
    assert len(preview['sections']) == 2
    assert all(parsed['text'][p['start']:p['end']].strip() for p in preview['sections'])
    assert ''.join(parsed['text'][p['start']:p['end']] for p in preview['sections']) == parsed['text']
    assert not any('OCR' in warning for warning in parsed['warnings'])


def test_pdf_numbered_body_matches_its_drawn_markers(tmp_path):
    from pypdf import PdfWriter
    from pypdf.generic import NameObject, DecodedStreamObject, DictionaryObject

    writer = PdfWriter()
    page = writer.add_blank_page(612, 792)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica"),
                             NameObject("/Encoding"): NameObject("/WinAnsiEncoding")})
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)}),
    })
    stream = DecodedStreamObject()
    rows = [(58, 698, "First entry."), (58, 680, "Second entry."),
            (58, 662, "Third entry."), (58, 630, "OK"),
            (40, 698, "1."), (40, 680, "2."), (40, 662, "3."), (40, 630, "•")]
    stream.set_data("\n".join(f"BT /F1 12 Tf {x} {y} Td <{value.encode('cp1252').hex()}> Tj ET" for x,y,value in rows).encode())
    page[NameObject("/Contents")] = writer._add_object(stream)
    path = tmp_path / "list.pdf"
    writer.write(path)
    parsed = extract(path, 10000, 100000)
    assert parsed["text"].strip().splitlines() == [
        "1. First entry.", "2. Second entry.", "3. Third entry.", "• OK",
    ]
    from audio_intel.document_narration import chunks_for, NarrationOptions
    from audio_intel.tts_text import split_text
    section = {**segment(parsed)['sections'][0], 'end': parsed['text'].index('• OK')}
    assert [chunk['text'] for chunk in chunks_for(parsed, section, NarrationOptions(), split_text)] == [
        "1. First entry.", "2. Second entry.", "3. Third entry.",
    ]


def test_pdf_columns_keep_full_width_footnote_after_both_columns():
    from types import SimpleNamespace
    from audio_intel.document_pdf import repair_order

    page = SimpleNamespace(mediabox=SimpleNamespace(width=600, left=0))
    left = [f"Left column prose line {num}." for num in range(8)]
    right = [f"Right column prose line {num}." for num in range(8)]
    footnote = "A full-width footnote below the two columns."
    rows = []
    length = 0
    for index, (lhs, rhs) in enumerate(zip(left, right)):
        for x, word, width in ((60, lhs, 180), (310, rhs, 190)):
            y = 480 - index * 15
            rows.append(dict(text=word, x=x, y=y, size=12, font='', height=600, bottom=0,
                             start=length, end=length+len(word), bounds=(x,y,x+width,y+12)))
            length += len(word) + 1
    rows.append(dict(text=footnote, x=60, y=360, size=9, font='', height=600, bottom=0,
                     start=length, end=length+len(footnote), bounds=(60,360,500,369)))
    original = '\n'.join(row['text'] for row in rows)
    result, mapped, _, _ = repair_order(
        original, rows, page, column_bounds=lambda body: {row['start']:row['bounds'] for row in body})
    assert result.splitlines() == left + right + [footnote]
    assert all(result[row['start']:row['end']] == row['text'] for row in mapped)


def test_epub_image_snapshot_and_authenticated_exports(document_client, tmp_path):
    from PIL import Image
    from audio_intel import db
    from audio_intel.worker import JobContext
    import tts.pipeline as pipeline

    client, local = document_client
    image = io.BytesIO()
    Image.new('RGB', (100, 80), 'red').save(image, 'PNG')
    source = tmp_path / "illustrated.epub"
    with zipfile.ZipFile(source, 'w') as archive:
        archive.writestr('META-INF/container.xml', '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfile full-path="OPS/content.opf"/></container>')
        archive.writestr('OPS/content.opf', '<package xmlns="http://www.idpf.org/2007/opf"><manifest><item id="c" href="cover.xhtml"/><item id="a" href="a.xhtml"/><item id="b" href="b.xhtml"/></manifest><spine><itemref idref="c"/><itemref idref="a"/><itemref idref="b"/></spine></package>')
        archive.writestr('OPS/cover.xhtml', '<svg:svg><svg:image xlink:href="picture.png"/></svg:svg>')
        archive.writestr('OPS/a.xhtml', '<h1>First</h1><p>Before.</p><img src="picture.png" alt="Visual only"><p>After.<a epub:type="noteref" href="b.xhtml#note">1</a></p>')
        archive.writestr('OPS/b.xhtml', '<h1>Second</h1><p>Read this.</p><aside epub:type="footnote" id="note">A note from the source.</aside><img src="https://invalid.example/no.png">')
        archive.writestr('OPS/picture.png', image.getvalue())
    response = client.post('/api/v1/tts/document-imports', headers={'Idempotency-Key': uuid.uuid4().hex},
                           files={'file': (source.name, source.read_bytes(), 'application/epub+zip')})
    assert response.status_code == 202, response.text
    identifier = response.json()['id']
    for _ in range(200):
        state = client.get(f'/api/v1/tts/document-imports/{identifier}').json()['state']
        if state in ('ready', 'failed'):
            break
        time.sleep(.05)
    assert state == 'ready'
    url = f'/api/v1/tts/document-imports/{identifier}'
    preview = client.post(url+'/preview', json={}).json()
    assert preview['extraction_version'] >= 7 and preview['sections'][0]['content_hash']
    revision = preview['analysis_revision']
    window = client.get(url+'/text', params={'start':0, 'limit':4000, 'semantic':True, 'revision':revision}).json()
    assert len(window['images']) == 2
    assert window['annotations'][0]['target_start'] < window['annotations'][0]['target_end']
    img = client.get(window['images'][0]['url'])
    assert img.status_code == 200 and img.headers['content-type'] == 'image/png'
    assert client.get(window['images'][0]['url'].replace(revision, 'old')).status_code == 409
    assert client.get(url+'/locations', params={'q':'Second', 'kind':'heading', 'revision':revision}).json()['items'][0]['label'] == 'Second'
    assert client.get(url+'/locations', params={'q':'Second', 'revision':'old'}).status_code == 409
    filtered = client.get('/api/v1/tts/document-imports', params={'q':'ILLUSTRATED', 'state':'ready', 'suffix':'.epub', 'limit':1}).json()
    assert [item['id'] for item in filtered] == [identifier]
    job, _ = submit_document(client, identifier, preview)
    root = local.jobs_dir / job['id']
    assert (root / 'input/document-images.zip').is_file()
    assert 'Visual only' not in (root / 'input/document.txt').read_text(encoding='utf-8')
    assert 'Visual only' not in (root / 'input/document.json').read_text(encoding='utf-8')
    assert client.delete(f'/api/v1/tts/document-imports/{identifier}').status_code == 204
    result = pipeline.process_job(JobContext(db.get_job(job['id']), 'test'))
    db.finish_job(job['id'], 'succeeded', result_json=result)
    from scripts.backfill_document_images import backfill
    reading = root / 'reading'
    before = set(reading.iterdir())
    assert backfill(root, 5000, 1024**2, dry_run=True) == 2
    assert set(reading.iterdir()) == before
    assert backfill(root, 5000, 1024**2, include_presentation=True) == 2
    assert (reading / 'document-presentation.json').is_file()
    endpoint = f"/api/v1/jobs/{job['id']}/document/download"
    for mode in ('reader', 'html_complete'):
        html = client.get(endpoint, params={'mode': mode}).text
        assert html.count('<img class="book-image"') == 2
        assert html.index('id="book-cover"') < html.index('<h1>') < html.index('Before.')
        assert html.count('id="book-cover"') == 1
        assert 'rel="icon" type="image/png" sizes="64x64" href="data:image/png;base64,' in html
        assert html.index('Before.') < html.index('alt="Visual only"') < html.index('After.')
        assert 'invalid.example' not in html
    last = result['document']['sections'][-1]['id']
    import av
    for quality in ('original', 'compact'):
        data = {'section_ids': [last]}
        html = client.post(endpoint, params={'mode':'html_complete', 'quality':quality}, data=data)
        assert html.status_code == 200 and 'Before.' not in html.text and 'Read this.' in html.text
        assert html.text.index('id="book-cover"') < html.text.index('<h1>')
        assert html.text.count('<img class="book-image"') == 1
        assert '-selected' in html.headers['content-disposition']
        mp3 = client.post(endpoint, params={'mode':'complete', 'quality':quality}, data=data)
        assert mp3.status_code == 200 and mp3.content.startswith(b'ID3\x03')
        assert mp3.content[10:14] == b'APIC'
        with av.open(io.BytesIO(mp3.content)) as stream:
            assert len(stream.streams.video) == 1
            assert stream.metadata['album'] == job['request']['document']['audio_metadata']['album']
            assert 'track' not in stream.metadata and next(stream.decode(audio=0)).samples > 0
    assert client.get(endpoint, params={'mode':'complete'}).content[10:14] == b'APIC'
    subset_estimate = client.post(endpoint.rsplit('/',1)[0]+'/estimate', data=data).json()
    assert subset_estimate['has_cover']
    assert abs(subset_estimate['original_bytes'] - len(client.post(endpoint, params={'mode':'html_complete'}, data=data).content)) < 512
    response = client.get(endpoint, params={'mode': 'html_section', 'section_id': last})
    assert response.status_code == 200 and 'data:image/' not in response.text
    response = client.get(endpoint, params={'mode': 'html_sections'})
    with zipfile.ZipFile(io.BytesIO(response.content)) as files:
        assert [files.read(name).count(b'data:image/') for name in files.namelist()] == [2, 0]
        first = files.read(files.namelist()[0]).decode()
        assert 'class="note-link"' in first and 'A note from the source.' in first
    english = client.get(endpoint, params={'mode':'html_complete','locale':'en'})
    estimate = client.get(endpoint.rsplit('/',1)[0]+'/estimate', params={'locale':'en'}).json()
    assert '<html lang="en">' in english.text and 'Skip to player' in english.text
    assert abs(estimate['original_bytes']-len(english.content)) < 512
    assert abs(estimate['chapters_bytes']-len(response.content)) < 4096


def test_pdf_formula_keeps_scripts_across_pdfium_line_breaks(tmp_path):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    from audio_intel.audiobook import marked_text
    from audio_intel.document_narration import NarrationOptions, chunks_for

    name = NameObject
    writer = PdfWriter()
    page = writer.add_blank_page(612, 792)
    font = DictionaryObject({name("/Type"): name("/Font"), name("/Subtype"): name("/Type1"),
                             name("/BaseFont"): name("/Helvetica")})
    page[name("/Resources")] = DictionaryObject({name("/Font"): DictionaryObject({name("/F1"): font})})
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 50 700 Td (y = ax) Tj /F1 7 Tf 4 Ts (3) Tj 0 Ts "
                    b"/F1 12 Tf ( + bx) Tj /F1 7 Tf 4 Ts (2) Tj 0 Ts /F1 12 Tf ( + cx + d) Tj ET")
    page[name("/Contents")] = writer._add_object(stream)
    path = tmp_path / "formula.pdf"
    writer.write(path)
    parsed = extract(path, 10_000, 10_000)
    text = parsed["text"]
    styles = [(a["start"], a["end"], a["kind"]) for a in parsed["inline_styles"]]
    assert [(text[a:b], kind) for a,b,kind in styles] == [("3", "sup"), ("2", "sup")]
    assert not any(a["kind"] == "note_reference" for a in parsed["annotations"])
    chunks = chunks_for(parsed, segment(parsed)["sections"][0], NarrationOptions(), lambda value: [value])
    assert [c["text"] for c in chunks] == ["y = ax³ + bx² + cx + d"]
    html = marked_text(text, 0, [chunks[0]["text"]], [(0, 1)], 1, set(), annotations=styles)
    assert html.count("<sup>") == 2
    assert "data-at=" in html


def test_document_auth_before_upload_and_cookie_origin(document_client, monkeypatch):
    import audio_intel.api as api
    from audio_intel import document_upload
    client, local = document_client
    monkeypatch.setattr(api, 'settings', replace(local, api_key='document-secret'))
    calls = []
    original = document_upload.receive_document
    async def spy(*args, **kwargs):
        calls.append(True)
        return await original(*args, **kwargs)
    monkeypatch.setattr(document_upload, 'receive_document', spy)
    endpoint = '/api/v1/tts/document-imports'
    kwargs = {'files': {'file': ('a.md', b'# Title\n\nText')}, 'headers': {'Idempotency-Key': uuid.uuid4().hex}}
    assert client.post(endpoint, **kwargs).status_code == 401 and not calls
    assert client.post('/api/v1/auth/session', headers={'Authorization': 'Bearer document-secret'}).status_code == 204
    kwargs['headers']['Origin'] = 'https://untrusted.example'
    assert client.post(endpoint, **kwargs).status_code == 403 and not calls
    assert client.post('/api/v1/tts/document-jobs', data={'section_ids': ['a'] * 1001}, headers=kwargs['headers']).status_code == 403
    kwargs['headers']['Origin'] = 'http://testserver'
    assert client.post(endpoint, **kwargs).status_code == 202 and calls
    client.cookies.clear()
    kwargs['headers']['Authorization'] = 'Bearer document-secret'
    assert client.post(endpoint, **kwargs).status_code == 200


def test_large_zip_stream_memory_is_bounded(tmp_path):
    import tracemalloc
    source = tmp_path / 'section.mp3'
    source.write_bytes(b'0' * (256 * 1024))
    files = [(f'{i}.mp3', source) for i in range(2000)]
    tracemalloc.start()
    try:
        count = sum(len(chunk) for chunk in zip_stream(files))
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert count > 500 * 1024**2
    assert peak < 16 * 1024**2
    assert list(tmp_path.iterdir()) == [source]


def test_document_openapi_models_and_required_import_key(document_client):
    client, _ = document_client
    schema = client.get('/openapi.json').json()
    upload = schema['paths']['/api/v1/tts/document-imports']['post']
    assert next(p for p in upload['parameters'] if p['name'] == 'Idempotency-Key')['required']
    assert upload['responses']['200']['content']['application/json']['schema']['$ref'].endswith('/DocumentImportResponse')
    for path, method, model in [('/api/v1/tts/document-imports/{identifier}/preview', 'post', 'DocumentPreview'),
                                ('/api/v1/jobs/{job_id}/document/sections', 'get', 'JobDocumentSections')]:
        assert schema['paths'][path][method]['responses']['200']['content']['application/json']['schema']['$ref'].endswith('/'+model)
    assert {'start', 'end', 'char_count', 'start_offset', 'position', 'artifact', 'retries'} <= set(schema['components']['schemas']['JobDocumentSection']['required'])


def test_v10_migration_preserves_historical_jobs_and_queue(tmp_path, monkeypatch):
    from audio_intel import db, api
    local = replace(api.settings, data_dir=tmp_path / "data", temp_dir=tmp_path / "tmp", mock_mode=True, min_free_disk_bytes=0)
    monkeypatch.setattr(db, "settings", local)
    monkeypatch.setattr(api, "settings", local)
    client = TestClient(api.create_app())  # No parser lifespan during the v10 fixture construction.
    headers = {'Idempotency-Key': uuid.uuid4().hex}
    data = {'text': 'Historical text', 'speaker': 'Vivian', 'compute_device': 'cpu'}
    job = client.post('/api/v1/tts/jobs', data=data, headers=headers).json()
    with db.connect() as connection:
        before = tuple(connection.execute('SELECT * FROM jobs WHERE id=?', (job['id'],)).fetchone())
        sequence = tuple(connection.execute('SELECT * FROM queue_sequence').fetchone())
        connection.execute('DROP TABLE document_sections')
        connection.execute('DROP TABLE document_imports')
        connection.execute('UPDATE schema_meta SET version=10')
    db.init_db()
    with db.connect() as connection:
        assert connection.execute('SELECT version FROM schema_meta').fetchone()[0] == 33
        assert tuple(connection.execute('SELECT * FROM jobs WHERE id=?', (job['id'],)).fetchone()) == before
        assert tuple(connection.execute('SELECT * FROM queue_sequence').fetchone()) == sequence
        assert not connection.execute('PRAGMA foreign_key_check').fetchall()
    replay = client.post('/api/v1/tts/jobs', data=data, headers=headers)
    assert replay.status_code == 200 and replay.json()['id'] == job['id']


def test_quality_failure_keeps_completed_sections_without_resource_retry(document_client,monkeypatch):
    from audio_intel import db,document_store
    from audio_intel.worker import JobContext
    import tts.pipeline as pipeline
    from tts.document import retry_delay
    from tts.generation_guard import TtsGenerationGuardError
    client,local=document_client
    identifier,preview=import_document(client)
    job,_=submit_document(client,identifier,preview)
    claimed=db.claim_job('tts','quality-test')
    context=JobContext(claimed,'quality-test')
    original=pipeline.mock_speech
    def fail_second(text,*args):
        if 'World' in text:
            raise TtsGenerationGuardError('quality limit reached')
        return original(text,*args)
    monkeypatch.setattr(pipeline,'mock_speech',fail_second)
    with pytest.raises(TtsGenerationGuardError):
        pipeline.process_job(context)
    first,second=document_store.sections(job['id'])
    assert first['state']=='complete' and Path(first['artifact']['path']).is_file()
    assert second['state']=='pending' and second['artifact'] is None
    assert second['retries']==0
    assert not list(context.output_dir.glob('*.partial'))
    assert retry_delay(claimed,TtsGenerationGuardError('failed')) is None


def test_narration_api_snapshot_options_and_audio_gaps(document_client, monkeypatch):
    from audio_intel import db
    from audio_intel.worker import JobContext
    import tts.pipeline as pipeline
    from audio_intel.document_narration import digest
    client, local = document_client
    identifier, base = import_document(client, '# First\n\n正文[^a]。 First sentence. Next sentence.\n\n[^a]: 不要朗读 85。\n\n# Second\n\n下一章。')
    assert base['annotation_counts']['note_body'] == 1
    root = f'/api/v1/tts/document-imports/{identifier}'
    source = client.get(root+'/text').json()
    assert '[^a]' in source['text'] and source['annotations']
    options = {'skip_enabled': True, 'skip_kinds': ['page_number','note_reference','note_body'], 'natural_pauses': True}
    selected = client.post(root+'/preview', json={'narration_options': options}).json()
    job, payload = submit_document(client, identifier, selected, narration_options=json.dumps(options))
    manifest = json.loads((local.jobs_dir/job['id']/'input/document.json').read_text(encoding='utf-8'))
    assert manifest['contract_version'] == 2 and digest([manifest['plans'],manifest['sections'],manifest['narration_options']]) == manifest['plan_hash']
    assert '不要朗读' in (local.jobs_dir/job['id']/'input/document.txt').read_text(encoding='utf-8')
    assert '不要朗读' not in ''.join(c['text'] for plan in manifest['plans'].values() for c in plan)
    spoken = []
    original = pipeline.mock_speech
    def record(text):
        spoken.append(text)
        return original(text)
    monkeypatch.setattr(pipeline, 'mock_speech', record)
    result = pipeline.process_job(JobContext(db.get_job(job['id']), 'test'))
    assert result['document']['sections'] and all('85' not in t and '[^a]' not in t for t in spoken)
    assert any('First sentence. Next sentence.' in t for t in spoken)
    expected = sum(len(original(t)[0])/24000 for t in spoken)
    pause = sum(c['pause_before_ms'] for plan in manifest['plans'].values() for c in plan)+sum(s.get('trailing_pause_ms',0) for s in manifest['sections'])
    assert result['duration'] == pytest.approx(expected+pause/1000, abs=.002)
    changed = client.post(root+'/preview', json={'narration_options':{**options,'skip_enabled':False}}).json()
    assert changed['sections'][0]['id'] == selected['sections'][0]['id']
    assert changed['preview_revision'] != selected['preview_revision']
    assert client.post('/api/v1/tts/document-jobs',data={**payload,'narration_options':json.dumps({**options,'skip_enabled':False})},headers={'Idempotency-Key':uuid.uuid4().hex}).status_code == 409
    bad = {**options,'analysis_revision':source['analysis_revision'],'overrides':[{'start':0,'end':len(source['text'])+1,'action':'skip'}]}
    assert client.post(root+'/preview',json={'narration_options':bad}).status_code == 422
    bad['analysis_revision']='stale'
    assert client.post(root+'/preview',json={'narration_options':bad}).status_code == 409


def test_reanalysis_replay_and_failure_preserves_last_good_parse(document_client, monkeypatch):
    client, local = document_client
    identifier, preview = import_document(client)
    root = f'/api/v1/tts/document-imports/{identifier}'
    source = local.data_dir/'documents'/identifier/'parsed.json'
    before = source.read_bytes()
    headers={'Idempotency-Key':uuid.uuid4().hex}
    assert client.post(root+'/reanalyze',headers=headers).status_code == 202
    replay=client.post(root+'/reanalyze',headers=headers)
    assert replay.status_code == 200 and replay.headers['Idempotency-Replayed']=='true'
    deadline=time.monotonic()+15
    while time.monotonic()<deadline:
        item=client.get(root).json()
        if item['state']=='ready':break
        time.sleep(.05)
    assert item['state']=='ready'
    # Missing retained source is a visible, non-destructive rejection.
    path=local.data_dir/'documents'/identifier/'source.md'
    path.unlink()
    response=client.post(root+'/reanalyze',headers={'Idempotency-Key':uuid.uuid4().hex})
    assert response.status_code==409
    assert source.read_bytes()==before
    # Invalid retained input fails in the parser child; the previous ready parse survives.
    path.write_bytes(b'\x00invalid')
    assert client.post(root+'/reanalyze',headers={'Idempotency-Key':uuid.uuid4().hex}).status_code==202
    deadline=time.monotonic()+15
    while time.monotonic()<deadline:
        item=client.get(root).json()
        if item['state']=='ready':break
        time.sleep(.05)
    assert item['state']=='ready' and item['metadata']['reanalysis_error']
    assert source.read_bytes()==before
    assert client.get(root+'/text').status_code==200


def test_legacy_snapshot_retains_legacy_chunking_after_library_changes(document_client,monkeypatch):
    from audio_intel import db
    from audio_intel.worker import JobContext
    import tts.pipeline as pipeline
    client,local=document_client
    identifier,_=import_document(client,'# One\n\n第一段。\n\n第二段。\n\n# Two\n\n尾声。')
    parsed_path=local.data_dir/'documents'/identifier/'parsed.json'
    parsed=json.loads(parsed_path.read_text(encoding='utf-8'))
    for field in ('narration_version','analysis_revision','annotations','boundaries'):parsed.pop(field,None)
    parsed['version']=2
    parsed_path.write_text(json.dumps(parsed,ensure_ascii=False),encoding='utf-8')
    preview=client.post(f'/api/v1/tts/document-imports/{identifier}/preview',json={}).json()
    assert preview['analysis_required']
    job,_=submit_document(client,identifier,preview)
    manifest=json.loads((local.jobs_dir/job['id']/'input/document.json').read_text(encoding='utf-8'))
    assert manifest['contract_version']==1 and 'plans' not in manifest
    assert manifest.pop('chunking_version') == 2
    (local.jobs_dir/job['id']/'input/document.json').write_text(json.dumps(manifest),encoding='utf-8')
    # Replacing the mutable library text cannot change this job's saved input.
    parsed['text']='replacement';parsed_path.write_text(json.dumps(parsed),encoding='utf-8')
    seen=[];original=pipeline.mock_speech
    def record(text):seen.append(text);return original(text)
    monkeypatch.setattr(pipeline,'mock_speech',record)
    result=pipeline.process_job(JobContext(db.get_job(job['id']),'test'))
    assert len(seen)==2 and '第一段。第二段。' in seen[0]
    assert result['document']['sections']


def test_import_lookup_uses_content_even_after_rename(document_client):
    client, _ = document_client
    data = b'content fingerprint'
    query = {'size_bytes':len(data), 'sha256':hashlib.sha256(data).hexdigest()}
    url = '/api/v1/tts/document-imports'
    assert client.post(url+'/lookup', json=query).json() is None
    identifier, _ = import_document(client, data.decode())
    assert client.post(url+'/lookup', json=query).json()['id'] == identifier
    duplicate = client.post(url, headers={'Idempotency-Key':uuid.uuid4().hex}, files={'file':('renamed.md',data)})
    assert duplicate.status_code == 409
    assert duplicate.json()['import_id'] == identifier
    assert client.post(url+'/lookup',json={**query,'sha256':'0'*64}).json() is None


def test_document_chunk_cache_detects_damage_and_resumes(tmp_path):
    import numpy as np
    from tts.document_cache import SectionAudio
    path = tmp_path / 'document-cache'
    cache = SectionAudio(path, 'section')
    original = np.array([0.25, -0.75], dtype=np.float32)
    cache.save(3, 'original', original, 24000)
    cache.db.close()
    cache = SectionAudio(path, 'section')
    samples, rate = cache.read(3, 'original')
    assert rate == 24000 and np.array_equal(samples, original)
    assert cache.read(3, 'changed') is None
    with cache.db:
        cache.db.execute("UPDATE audio SET pcm=x'0102' WHERE idx=3")
    assert cache.read(3, 'original') is None
    cache.db.close()


def _flattened_epub(prose, notes, appendix=""):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as archive:
        archive.writestr('META-INF/container.xml', '<container xmlns="urn:test"><rootfile full-path="book.opf"/></container>')
        archive.writestr('book.opf', '<package xmlns="urn:test"><manifest><item id="c" href="book.xhtml"/></manifest>'
                         '<spine><itemref idref="c"/></spine></package>')
        archive.writestr('book.xhtml', '<h1>第一章 出发</h1><p>' + prose + '</p><h1>注释</h1>' +
                         ''.join(f'<p class="note-item">{line}</p>' for line in notes) + appendix)
    return data.getvalue()


@pytest.mark.parametrize('printed', [False, True])
def test_flattened_epub_export_and_preview(document_client, printed):
    from audio_intel import db
    from audio_intel.worker import JobContext
    import tts.pipeline as pipeline

    client, config = document_client
    if printed:
        data = _flattened_epub(
            '前言。1 (endnotes.xhtml#ch01-en1)这里有数据。2 (notes.html#ch01-en2) 人类研究。'
            '3（endnotes.xhtml#ch01-en3） 个性化服务。1年。2人。3 元。1.5%。2+3。3月。'
            '公式 mc<sup>2</sup>。1 (#ch01fn1)</p><p>I (#ch01-fn1) . 星号内容',
            [], '<h2>第 1 章 启程</h2><p>1 (ch01.xhtml#ch01en1) . 来源甲</p>'
            '<p>2 (ch01.xhtml#ch01en2). 来源乙</p><p>3. (ch01.xhtml#ch01en3) 来源丙</p>'
            '<h1>附录</h1><p>保留附录。</p>'
        )
    else:
        data = _flattened_epub(
            '前言。1这里有数据。2 人类研究。3 个性化服务。1年。2人。3 元。1.5%。2+3。3月。'
            '公式 mc<sup>2</sup><sup class="fnref"><a href="#f">*</a></sup>',
            ['1 启程', '1 来源甲', '2 来源乙', '3 来源丙'],
            '<h1>脚注</h1><p id="f">* 星号内容</p>'
        )
    response = client.post('/api/v1/tts/document-imports', headers={'Idempotency-Key':uuid.uuid4().hex},
                           files={'file':('test.epub', data, 'application/epub+zip')})
    assert response.status_code == 202, response.text
    identifier = response.json()['id']
    url = f'/api/v1/tts/document-imports/{identifier}'
    for _ in range(200):
        state = client.get(url).json()
        if state['state'] == 'ready':
            break
        assert state['state'] != 'failed', state
        time.sleep(.05)
    preview = client.post(url+'/preview', json={}).json()
    assert preview['extraction_version'] == 9 and not preview['note_risks']
    assert preview['has_technical_ranges'] == printed
    assert preview['annotation_counts']['note_reference'] == preview['annotation_counts']['note_body'] == 4
    assert [s['speakable'] for s in preview['sections']] == [True, False, printed]
    if printed:
        window = client.get(url+'/text', params={'start':0,'limit':4000,'semantic':True}).json()
        assert len(window['technical_ranges']) == 8
        assert all(window['text'][lo:hi].strip().startswith(('(', '（')) for lo,hi in window['technical_ranges'])
        ref = next(a for a in window['annotations'] if a['kind'] == 'note_reference')
        assert '来源甲' in window['text'][ref['target_start']:ref['target_end']]
        partial = client.get(url+'/text', params={'start':window['technical_ranges'][0][0]+2,'limit':2}).json()
        assert partial['technical_ranges'] == window['technical_ranges'][:1]
    restored = client.post(url+'/preview', json={'narration_options':{'skip_enabled':False}}).json()
    assert all(s['speakable'] for s in restored['sections'])
    schemas = client.get('/openapi.json').json()['components']['schemas']
    assert {'note_risks', 'has_technical_ranges'} <= schemas['DocumentPreview']['properties'].keys()
    assert 'technical_ranges' in schemas['DocumentText']['properties']
    section = preview['sections'][0]['id']
    playable = [s['id'] for s in preview['sections'] if s['speakable']]
    job, _ = submit_document(client, identifier, preview, section_ids=playable)
    manifest = json.loads((config.jobs_dir/job['id']/'input/document.json').read_bytes())
    if printed:
        assert manifest['technical_ranges'] == window['technical_ranges']
        assert [s['title'] for s in manifest['read_only_sections']] == ['注释']
    spoken = ''.join(c['text'] for c in manifest['plans'][section])
    assert not any(v in spoken for v in ('.xhtml', '#ch', '来源甲', '星号内容'))
    assert '前言。这里有数据。' in spoken and '*' not in spoken
    assert '1年。2人。3 元。1.5%。2+3。3月。' in spoken and 'mc2' in spoken
    result = pipeline.process_job(JobContext(db.get_job(job['id']), 'test'))
    db.finish_job(job['id'], 'succeeded', result_json=result)
    download = f"/api/v1/jobs/{job['id']}/document/download"
    for params in ({'mode':'reader'}, {'mode':'html_complete'}, {'mode':'html_complete', 'quality':'compact'},
                   {'mode':'html_section', 'section_id':section}):
        html = client.get(download, params=params)
        assert html.status_code == 200
        assert html.text.count('来源甲') == html.text.count('星号内容') == 1
        if printed:
            assert not any(v in html.text for v in ('endnotes.xhtml#', 'notes.html#', 'ch01.xhtml#', '(#ch01'))
            assert 'data-at=' in html.text
        for item in manifest['annotations']:
            if item['kind'] == 'note_reference':
                dest = item['target_start']
                assert f'href="#note-{dest}"' in html.text and f'id="note-{dest}"' in html.text
    stripped = client.post(download+'?mode=html_complete', data={'section_ids':[section], 'include_read_only':'false'})
    assert stripped.status_code == 200 and '来源甲' not in stripped.text


@pytest.mark.parametrize('prose,labels', [
    ('甲。1乙。1丙。2', [1, 2]),
    ('甲。1乙。3', [1, 3]),
    ('甲。1', [1]),
    ('甲。1年乙。2次', [1, 2]),
    ('甲。1号乙。2页', [1, 2]),
])
def test_flattened_epub_ambiguous_numbers(tmp_path, prose, labels):
    path = tmp_path/'sample.epub'
    path.write_bytes(_flattened_epub(prose, ['1 起点', *(f'{i} 资料' for i in labels)]))
    doc = extract(path, 500000, 1000000)
    assert not any(a['kind'] == 'note_reference' for a in doc['annotations'])


def test_epub_hints_respect_splits_and_overrides(tmp_path):
    from audio_intel.document_narration import NarrationOptions, preview, preview_note_risks

    path = tmp_path/'notes.epub'
    path.write_bytes(_flattened_epub('甲。1乙。2丙。3丁。4戊。5己。5',
                                     ['1 开篇', *(f'{i} 资料' for i in range(1,6))]))
    doc = extract(path, 500000, 1000000)
    result = preview(doc, 'auto', 1000, 100)
    risk, = preview_note_risks(doc, result)
    assert risk['count'] == 6 and doc['text'][risk['offset']] == '1'
    options = NarrationOptions(analysis_revision=doc['analysis_revision'], overrides=[
        {'start':0, 'end':risk['offset']+1, 'action':'speak'},
        {'start':risk['offset']+1, 'end':result['sections'][0]['end'], 'action':'skip'}])
    assert not preview_note_risks(doc, preview(doc, 'auto', 1000, 100, options))
    path.write_bytes(_flattened_epub('正文', ['1 '+'书'*800, '2 '+'报'*800]))
    doc = extract(path, 500000, 1000000)
    hints = preview_note_risks(doc, preview(doc, 'length', 1000, 100))
    assert len(hints) >= 2 and sum(r['chars'] for r in hints) == 1604
    assert not preview_note_risks(doc, preview(doc, 'auto', 1000, 100, NarrationOptions(skip_enabled=False)))


def test_printed_epub_metadata_and_reading_modes(tmp_path):
    from audio_intel.document_narration import NarrationOptions, skipped_ranges, spoken_slice, preview

    digest = 'd' * 64
    path = tmp_path/'converted.epub'
    path.write_bytes(_flattened_epub(
        '示例 SHA-256：' + digest + '。示例 (ch03.xhtml#page_123) 不能删。'
        'a@lab.org (mailto:b@lab.org) 联系 help@lab.org (mailto:help@lab.org)。'
        '普通链接 (mailto:person@lab.org) 和数字 24 1。',
        [], '<h1>译本说明</h1><p>源版本 SHA-256：' + digest + '</p><p>普通说明</p>'
        '<h1>后记</h1><p>尾声。1 (endnotes.xhtml#ch00-en1)</p>'
        '<h1>尾注</h1><h2>后记与附录</h2><p>1 (afterword.xhtml#ch00en1) . 资料</p>'
        '<h1>索引</h1>' + ''.join(f'<p>Entry {i}, {i} (ch03.xhtml#page_{i})</p>' for i in range(8))
        + '<p>另见 (index01.xhtml#idx1_447)</p>'
    ))
    doc = extract(path, 500000, 1000000)
    text = doc['text']

    def speech(options):
        return spoken_slice(text, 0, len(text), skipped_ranges(doc, options), reflow=False)

    assert speech(NarrationOptions(skip_enabled=False)) == text.strip()
    plain = speech(NarrationOptions())
    assert plain.count(digest) == 1 and '源版本' not in plain and '普通说明' in plain
    assert 'help@lab.org' in plain and '(mailto:help' not in plain
    assert '(mailto:b@lab.org)' in plain and '(mailto:person@lab.org)' in plain
    assert '示例 (ch03.xhtml#page_123)' in plain and '24 1' in plain
    assert '资料' not in plain and 'Entry 1' not in plain and 'endnotes.xhtml' not in plain
    with_notes = speech(NarrationOptions(skip_kinds=[]))
    assert '尾声。1' in with_notes and '1. 资料' in with_notes and 'afterword.xhtml' not in with_notes
    assert 'Entry 1, 1' in with_notes and '另见' in with_notes and 'idx1_447' not in with_notes
    assert with_notes.count('#page_') == 1
    start = text.index('源版本')
    options = NarrationOptions(analysis_revision=doc['analysis_revision'], overrides=[
        {'start':start,'end':start+len('源版本 SHA-256：')+64,'action':'speak'}])
    assert speech(options).count(digest) == 2
    assert preview(doc, 'auto', 1000, 100)['annotation_counts']['note_reference'] == 1


def test_epub_literal_examples_and_conflicting_styled_notes(tmp_path):
    from audio_intel.document_narration import NarrationOptions, skipped_ranges, spoken_slice

    path = tmp_path/'examples.epub'
    path.write_bytes(_flattened_epub(
        '<code>a@lab.org (mailto:a@lab.org)</code>。<samp>1 (endnotes.xhtml#ch01-en1)</samp>'
        '例。2 (endnotes.xhtml#ch01-en2)',
        ['1 章名', '1 (ch01.xhtml#ch01en1) . 示例', '2 (ch02.xhtml#ch01en2) . 章号冲突'],
        '<h1>译本说明</h1><p><code>SHA-256: ' + 'd'*64 + '</code></p>'
    ))
    doc = extract(path, 500000, 1000000)
    assert not doc.get('technical_ranges')
    assert not any(a['kind'].startswith('note_') for a in doc['annotations'])
    text = doc['text']
    assert spoken_slice(text, 0, len(text), skipped_ranges(doc, NarrationOptions()), reflow=False) == text.strip()


@pytest.mark.parametrize('prose,entry', [
    ('甲。1 (endnotes.xhtml#ch01-en1)', '2 (ch01.xhtml#ch01en2) . 另一条'),
    ('甲。1 (endnotes.xhtml#ch02-en1)', '1 (ch02.xhtml#ch02en1) . 其他章'),
    ('甲。1 (endnotes.xhtml#ch01-en1)', '1 (ch02.xhtml#ch01en1) . 章号冲突'),
    ('甲。1 (endnotes.xhtml#ch01-en1)', '1 (ch01.xhtml#ch01-en1) . 反向目标错误'),
    ('甲。1 (endnotes.xhtml#ch01-en1)', '1 (ch01.xhtml#ch01en1) . 重复</p><p>1 (ch01.xhtml#ch01en1) . 条目'),
    ('甲。1 (endnotes.xhtml#ch01-en1) 乙。1 (endnotes.xhtml#ch01-en1)', '1 (ch01.xhtml#ch01en1) . 重复引用'),
    ('甲。2 (endnotes.xhtml#ch01-en1)', '1 (ch01.xhtml#ch01en1) . 编号冲突'),
    ('甲。1 (endnotes.xhtml#ch01-en1)', '参见 1 (ch01.xhtml#ch01en1) . 正文'),
    ('甲。1 (endnotes.xhtml#ch01-en1)', '1 (ch01.xhtml#ch01en1)'),
    ('甲。1 (endnotes.xhtml#ch01-en1)', '1 (ch01.xhtml#ch01en1) . 注释<br/>后面另有正文。'),
    ('甲。1 (https://example.com/endnotes.xhtml#ch01-en1)', '1 (ch01.xhtml#ch01en1) . 外链'),
    ('甲。IV (#ch01fn4)</p><p>III (#ch01-fn4) . 示例', '附带材料'),
])
def test_printed_epub_rejects_uncertain_pairs(tmp_path, prose, entry):
    path = tmp_path/'ambiguous.epub'
    path.write_bytes(_flattened_epub(prose, [], f'<p>{entry}</p>'))
    doc = extract(path, 500000, 1000000)
    assert not doc.get('technical_ranges')
    assert not any(a['kind'].startswith('note_') for a in doc['annotations'])


def test_unpaired_printed_epub_hints(tmp_path):
    from audio_intel.document_narration import NarrationOptions, preview, preview_note_risks
    path = tmp_path/'unpaired.epub'
    path.write_bytes(_flattened_epub(''.join(f'正文。{n} (endnotes.xhtml#ch01-en{n})' for n in range(1,7)),
                                     [], '<p>1 (ch01.xhtml#ch01en1) . 正常条目</p><p>保留说明。</p>'))
    doc = extract(path, 500000, 1000000)
    v = preview(doc, 'auto', 1000, 100)
    risk, = preview_note_risks(doc, v)
    assert risk['count'] == 5 and doc['text'][risk['offset']] == '2'
    assert v['sections'][1]['speakable']
    assert not preview_note_risks(doc, preview(doc, 'auto', 1000, 100, NarrationOptions(skip_kinds=['note_body'])))
