from test_optimization import configured
from test_voiceprint_groups_exports import local
from audio_intel import optimization_manuscript as manuscript


def test_chapters_separate_reading_from_call_capacity():
    source = {'segments': [dict(id=i,start=i*30,end=(i+1)*30,speaker='Speaker_0',text='完整句子。'*40) for i in range(120)]}
    profile = dict(model='test',protocol='openai_chat_completions',base_url='http://localhost/v1',
                   rewrite_mode='rewrite',context_length=32768,max_output_tokens=4096,analyze_topics=True)
    units = manuscript.prepare(profile, source, [])
    refs = [ref for unit in units for ref in unit['refs']]
    assert [r['segment_id'] for r in refs] == list(range(120))
    assert len({r['chapter'] for r in refs}) == 3
    assert len(units)>3
    assert manuscript.wording('这次有81起故障。', '这次有80起故障。')[0] == '这次有81起故障。'
    assert manuscript.wording('你的材料发我。','我马上发给你。')[1]=='source_restored'


def test_provider_stops_after_introduction():
    intro = '这段开场说明了课程将讨论的问题以及主要目标。'
    tail = '接下来讲解更重要的案例。' * 25
    assert manuscript.wording(intro+tail, intro) == (intro+'\n\n'+tail, 'mixed')


def test_unclear_chapter_publishes_once_and_keeps_original(configured, monkeypatch):
    from fastapi.testclient import TestClient
    from audio_intel import api, optimization_engine as engine
    from test_optimization import job, source, start, url, wait
    calls = []
    async def bad_response(config, payload):
        calls.append(payload)
        raise engine.InvalidOutput('Invalid JSON')
    monkeypatch.setattr(engine, 'structured', bad_response)
    raw = source(8)
    identifier = job(raw)
    with TestClient(api.create_app()) as client:
        assert start(client, identifier).status_code == 202
        draft = wait(client, identifier, lambda status: status['published'])['published']
        result = client.get(url(identifier)+'/result', params={'run_id':draft['id']}).json()
        assert len(calls) == 1
        assert len(result['chapters']) == result['basic_cleanup_units'] == 1
        paragraph = result['paragraphs'][0]
        assert paragraph['speaker'] is None
        assert all(s['text'] in paragraph['text'] for s in raw['segments'])
        assert paragraph['review_details']['method'] == 'source_restored'


def test_manuscript_budget_steps():
    from audio_intel.optimization_budget import manuscript_limit
    for chars, cap in [(3364,3),(6999,3),(7000,4),(49000,10),(57103,10),(60001,10),(67000,11),(100000,15)]:
        assert manuscript_limit(chars) == cap


def test_transient_outage_resumes_with_last_call(configured, monkeypatch):
    import httpx
    from fastapi.testclient import TestClient
    from audio_intel import api, optimization_engine as engine, optimization_budget as budget
    from test_optimization import job, source, start, url, wait
    attempts = []
    async def respond(config, payload):
        call = budget.reserve()
        attempts.append(call)
        if len(attempts) <= 2:
            error = httpx.ConnectError('offline')
            budget.finish(call, error)
            raise error
        budget.finish(call, None)
        return {'0': {'title': '预算', 'text': '周五先测试。'}}
    monkeypatch.setattr(engine, 'structured', respond)
    identifier = job(source(2))
    with TestClient(api.create_app()) as client:
        plan = client.post(url(identifier)+'/estimate', json={'max_llm_calls': 45}).json()
        assert plan['estimated_calls'] == 1 and plan['hard_limit'] == plan['max_llm_calls'] == 3
        assert start(client, identifier).status_code == 202
        paused = wait(client, identifier, lambda s: (s['candidate'] or {}).get('state') == 'paused')['candidate']
        assert paused['calls_used'] == 2
        r = client.post(url(identifier)+'/resume', json={'run_id': paused['id'], 'max_llm_calls': 45},
                        headers={'Idempotency-Key': 'manuscript-resume-one'})
        assert r.status_code == 200, r.text
        result = wait(client, identifier, lambda s: s['published'])['published']
        assert result['calls_used'] == result['calls_limit'] == len(attempts) == 3


def test_equivalent_spoken_numbers_do_not_discard_a_whole_chapter():
    assert not manuscript.questionable('四十九点八赫兹，百分之九十。', '49.8 赫兹，90%。')
    assert not manuscript.questionable('十秒降到零點二秒。', '0.2秒。')
    assert manuscript.questionable('八十一起故障。', '80起故障。')


def test_exhausted_outage_offers_regeneration(configured):
    from fastapi.testclient import TestClient
    from audio_intel import api, db, optimization_api as routes, optimization_engine as engine, optimization_store as store
    from test_optimization import job, source, url
    raw = source(2)
    identifier = job(raw)
    config, terms, units = routes.new_run_plan(store.settings(), db.get_job(identifier), 'rewrite', False, None)
    run, _ = store.create(identifier, 'exhausted-run-key', False, config, engine.source_hash(raw), terms, units)
    with db.connect() as c:
        c.execute("UPDATE transcript_optimizations SET state='failed',calls_used=calls_limit WHERE id=?", (run,))
    with TestClient(api.create_app()) as client:
        assert client.get(url(identifier)).json()['candidate']['requires_regeneration']
        assert client.post(url(identifier)+'/resume',json={'run_id':run}).status_code == 409
        assert client.post(url(identifier),json={'regenerate':True},headers={'Idempotency-Key':'fresh-run-key'}).status_code == 202


def test_slow_provider_overlaps_two_batches_and_preserves_source_order(configured, monkeypatch):
    import asyncio
    import json
    from fastapi.testclient import TestClient
    from audio_intel import api, optimization_engine as engine, optimization_budget as budget, optimization_store as store
    from test_optimization import job, source, start, url, wait
    assert manuscript.parallel_width(3, 90) == manuscript.parallel_width(9, 5) == 1
    assert manuscript.parallel_width(9, 30) == 2
    monkeypatch.setattr(manuscript, 'parallel_width', lambda *_: 2)
    raw = source(60)
    for row in raw['segments']:
        row['text'] *= 10
    store.save_settings({**store.settings(), 'max_output_tokens': 2048})
    active = peak = 0
    async def respond(config, payload):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        receipt = budget.reserve()
        try:
            targets = json.loads(payload['messages'][1]['content'])['chapters']
            await asyncio.sleep(.01)
            return {key: dict(title='预算', text=text) for key, text in targets.items()}
        finally:
            budget.finish(receipt,None)
            active -= 1
    monkeypatch.setattr(engine, 'structured', respond)
    identifier = job(raw)
    with TestClient(api.create_app()) as client:
        assert start(client, identifier).status_code == 202
        run = wait(client, identifier, lambda s: s['published'])['published']
        assert peak == 2 and run['calls_used'] <= run['calls_limit']
        result = client.get(url(identifier)+'/result',params={'run_id':run['id']}).json()
        assert [r['segment_id'] for p in result['paragraphs'] for r in p['sources']] == list(range(60))


def test_single_unavailable_middle_batch_keeps_paid_edits(configured, monkeypatch):
    import httpx
    import json
    from fastapi.testclient import TestClient
    from audio_intel import api, optimization_engine as engine, optimization_budget as budget, optimization_store as store
    from test_optimization import job, source, url, wait
    raw = source(18)
    for row in raw['segments']:
        row['text'] *= 12
    store.save_settings({**store.settings(), 'max_output_tokens': 1600})
    receipts = []
    async def respond(config, payload):
        call = budget.reserve()
        receipts.append(call)
        if len(receipts) == 2:
            error = httpx.ReadTimeout('one slow batch')
            budget.finish(call,error)
            raise error
        budget.finish(call,None)
        targets = json.loads(payload['messages'][1]['content'])['chapters']
        return {key:dict(title='预算',text=text) for key,text in targets.items()}
    monkeypatch.setattr(engine,'structured',respond)
    identifier = job(raw)
    with TestClient(api.create_app()) as client:
        assert client.post(url(identifier),json={'max_llm_calls':3},headers={'Idempotency-Key':'single-outage-key'}).status_code==202
        run=wait(client,identifier,lambda s:s['published'])['published']
        result=client.get(url(identifier)+'/result',params={'run_id':run['id']}).json()
        assert run['calls_used']==len(receipts)==3
        assert [p['generation_method'] for p in result['paragraphs']][:3]==['model','basic_cleanup','model']
