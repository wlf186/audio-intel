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
