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
