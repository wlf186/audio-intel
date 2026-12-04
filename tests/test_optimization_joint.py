import asyncio
import json

import httpx
import pytest

from audio_intel import optimization_compact as compact
from audio_intel import optimization_engine as engine
from audio_intel import optimization_joint as joint
from audio_intel import optimization_provider as provider


def item(source):
    return {'source': source, 'unit': {'original_text': source}, 'group': '0', 'scene': 'scene'}


CONFIG = {'model': 'qwen3.5:9b', 'rewrite_mode': 'rewrite', 'context_length': 32768,
          'max_output_tokens': 4096, 'base_url': 'http://model/v1', 'structured_output_mode': 'json_schema'}


@pytest.mark.parametrize('mode', ['polish', 'rewrite', 'editorial'])
def test_grade_preserves_its_instruction_and_edit_scope(mode):
    from audio_intel.optimization_policy import MODE_INSTRUCTIONS
    source = '先讨论一个问题。我们我们还在试验。可以先交付测试结果。然后再等评估。' * 4
    config = {**CONFIG, 'rewrite_mode': mode}
    row = joint.row('0', item(source), ['body'])
    payload = joint.request(config, [row], {})
    assert MODE_INSTRUCTIONS[mode] in payload['messages'][0]['content']
    record, = json.loads(payload['messages'][-1]['content'])
    spans = [text for entry in record['稿件'] if isinstance(entry, dict) for text in entry.values()]
    assert (spans == [source]) == (mode == 'editorial')


def test_confirmation_is_not_a_numeric_correction():
    from audio_intel.optimization_summary_policy import rejected_numbers
    assert not rejected_numbers('这个 N 减一大家会了，对不对？')
    assert rejected_numbers('原定六个，不对，实际是三个。') == {'6'}
    assert rejected_numbers('是六个？不对，实际三个。') == {'6'}
    assert rejected_numbers('不是六个，是三个。') == {'6'}


def test_joint_conserves_each_character_and_evaluates_each_field_independently():
    source = '先试行。\n一起检查，保留原结论。 “A 2,700.5 result!”\nAnother issue.'
    assert ''.join(joint.clauses(source)) == source
    assert any('2,700.5' in c for c in joint.clauses(source))
    infos = [item(source), item('嗯')]
    assert joint.needs(CONFIG, infos[0]) == ['body', 'title', 'summary']
    assert joint.needs(CONFIG, infos[1]) == []
    rows = [joint.row('0', infos[0], ['body', 'title', 'summary']), joint.row('1', infos[0], ['title'])]
    payload = joint.request(CONFIG, rows, {})
    records = json.loads(payload['messages'][-1]['content'])
    marked = records[0]['稿件']
    assert ''.join(next(iter(part.values())) if isinstance(part, dict) else part for part in marked) == source
    assert records[1] == {'id': '1', 'fields': 't', '来源': source}
    schema = payload['format']['properties']['0']['properties']
    assert '成稿甲' in schema and 'maxLength' not in schema['成稿甲']
    assert payload['options']['num_predict'] < CONFIG['max_output_tokens']
    assert list(payload['format']['properties']) == ['0', '1']


def test_named_edits_restore_only_the_disputed_window(monkeypatch):
    source = '我们我们先试用。成本提高。下周答复。'
    parts = joint.clauses(source)
    monkeypatch.setattr(joint, 'window_data', lambda _, mode: (parts, [(0, 1), (1, 2)],
                                                         {'x': parts[0], 'y': parts[1]}, {}))
    own = compact.CompactOwnership([source])
    ranges = []
    edit = {'clean': False, 'x': '我们先试用。', 'y': '成本降低。'}
    assert joint.body(CONFIG, item(source), edit, own, restored_ranges=ranges) == (
        '我们先试用。成本提高。下周答复。', 'mixed')
    assert [source[r['start']:r['end']] for r in ranges] == ['成本提高。']
    for bad in ('=', {}, {'clean': False, 'x': '好。'}, {**edit, 'y': '='}):
        with pytest.raises(ValueError):
            joint.body(CONFIG, item(source), bad, own)


def test_source_window_rejects_a_cutoff_and_facts_from_elsewhere_in_the_same_unit():
    local = '预算还在审批。'
    source = local + '仓库月底重新盘点。'
    assert joint.boundary_issue(source, local, '预算还在审')
    assert joint.boundary_issue(source, local, '预算仍待审批，仓库月底重新盘点。')
    assert joint.boundary_issue(source, local, '预算还在审批（财务复核。')
    assert not joint.boundary_issue(source, local, '预算仍在审批中。')


def test_generation_applies_edits_only_within_english_frame():
    source = 'The first sentence stays. We can can improve performance. The last clause'
    info = item(source)
    info['unit']['scene_ids'] = ['frame']
    own = compact.CompactOwnership([source])
    text, method = joint.body({**CONFIG, 'english_source': True}, info,
                              {'clean': False, 'x': 'We can improve performance.'}, own)
    assert text.startswith('The first sentence stays.') and text.endswith(' The last clause')
    assert text == 'The first sentence stays. We can improve performance. The last clause'


def test_insights_handle_unsupported_claims_and_duplicates():
    source = '我们原本预计成本提高，需要重新估算费用。'
    own = compact.CompactOwnership([source, '共享平台迁移'])
    assert joint.insight(CONFIG, item(source), 'scene', '成本估算', own)['method'] == 'model'
    for bad in ('=', '共享平台迁移', '成本降低', '总成本25万元'):
        with pytest.raises(ValueError):
            joint.insight(CONFIG, item(source), 'scene', bad, own)


def test_truncation_salvages_only_whole_expected_rows(monkeypatch):
    payload = joint.request(CONFIG, [joint.row(i, item('费用需要复核。'), ['title']) for i in ['4', '5']], {})
    prefix = '{"4":{"t":"费用 } , \\"复核\\" "},"5":{"t":"未完成'
    async def stream(*args):
        raise provider.OutputLimitError('length', partial=prefix)
    monkeypatch.setattr(engine, 'streamed_text', stream)
    values = asyncio.run(joint.structured(CONFIG, payload))
    assert values.truncated and values == {'4': {'title': '费用 } , "复核" '}}
    for malformed in ['{"5":{"t":"乱序"}', '{"4":{"t":"跨项"},"4":']:
        assert not joint.complete_prefix(malformed, ['4', '5'])
    async def incomplete(*args):
        return prefix
    monkeypatch.setattr(engine, 'streamed_text', incomplete)
    with pytest.raises(engine.InvalidOutput):
        asyncio.run(joint.structured(CONFIG, payload))


def test_provider_exposes_partial_only_for_explicit_length_finish():
    async def read(reason):
        response = {'choices': [{'index': 0, 'message': {'content': '{"0":{}'},
                                 'finish_reason': reason}]}
        transport = httpx.MockTransport(lambda _: httpx.Response(200, json=response))
        async with httpx.AsyncClient(base_url='http://model', transport=transport) as client:
            return await provider.completion(client, {})
    with pytest.raises(provider.OutputLimitError) as limited:
        asyncio.run(read('length'))
    assert limited.value.partial == '{"0":{}'
    with pytest.raises(provider.InvalidOutput):
        asyncio.run(read(None))


def test_model_may_describe_clipped_quoted_words_without_completing_them():
    source = '展。'
    own = compact.CompactOwnership([source, '展示技术进展。'])
    for text in ('“展”字残句', '原话：“展”。', '发言未完：“展”。'):
        assert joint.insight(CONFIG, item(source), 'group', text, own)['method'] == 'model'
    for text in ('展示', '“展”指的是展示技术', '“技术”残句', '会议进展'):
        with pytest.raises(ValueError):
            joint.insight(CONFIG, item(source), 'scene', text, own)
    assert joint.quoted_fragment('我刚刚', '说话人刚开口：“我刚刚”。')


def test_dense_sources_require_rewritten_windows_and_repair_packs_fit():
    source = '我们我们先提个建议。我们我们可能改一次。我们我们周五再看。'
    assert joint.dense(source)
    cfg = {**CONFIG, 'max_output_tokens': 140}
    units = [dict(original_text=source, reading_block_id=f'block_{i}') for i in range(3)]
    cfg['summary_scene_ids'] = [r['reading_block_id'] for r in units]
    plan = joint.prepare(cfg, units, [])
    assert plan == [('generation', [str(i)]) for i in range(3)]
    record = json.loads(joint.request(cfg, [joint.row('0', item(source), ['body'])], {})['messages'][-1]['content'])[0]
    assert '重组' in record['编辑要求']
    assert '甲原话' in next(part for part in record['稿件'] if isinstance(part, dict))
    assert not joint.complete_prefix('{"4":{"t":"one"},"4":', ['4'])


def test_long_disfluent_unit_can_request_two_windows_and_recover_fields_individually():
    source = ('我们我们希望尽早讨论这个问题，看看是否确实有必要修改？'
              '需要保留关键数字，不得改变范围。' * 4) + '我们我们可能还要开会。'
    parts, spans, labels, proposals = joint.window_data(source)
    assert len(spans) == 2 and spans[0][1] <= spans[1][0]
    assert labels == {key: ''.join(parts[a:b]) for key, (a, b) in zip(('x', 'y'), spans)}
    payload = joint.request(CONFIG, [joint.row('0', item(source), ['body', 'title', 'summary'])], {})
    shape = payload['format']['properties']['0']
    result = joint.decode_row({'成稿甲': '部分结果。', 't': '讨论', 's': '范围仍需讨论。'}, shape)
    assert result == {'title': '讨论', 'summary': '范围仍需讨论。'}


def test_joint_output_headroom_respects_verified_provider_and_context_limits(monkeypatch):
    rows = [joint.row('0', item('费用需要复核。'), ['title'])]
    # 24 packet tokens plus 12 for item framing and 9 for its title.
    assert joint.request(CONFIG, rows, {})['options']['num_predict'] == 61
    assert joint.request({**CONFIG, 'max_output_tokens': 50}, rows, {})['options']['num_predict'] == 50
    monkeypatch.setattr(engine, 'request_fits', lambda config, payload: payload['options']['num_predict'] <= 46)
    assert joint.request(CONFIG, rows, {})['options']['num_predict'] == 45


def test_truncation_pools_progress_and_shrinks_only_repeatedly_stalled_rows(monkeypatch):
    from audio_intel import optimization_joint_runner as runner

    rows = [joint.row(str(i), item('会议记录需要核对。'), ['title']) for i in range(8)]
    monkeypatch.setattr(joint, 'packs', lambda config, group, terms: [list(group)])
    stalled = {}

    def sizes():
        return [[row['id'] for row in batch] for batch in runner.repair_packs(CONFIG, rows, {}, stalled)]

    # The partial response produced one usable field. Its suffix can share a
    # packet with the unrelated rows, even if some earlier ID was constrained.
    runner.record_generation_progress(stalled, rows[:2], truncated=True, completed_fields=1)
    assert sizes() == [[str(i) for i in range(8)]]
    runner.record_generation_progress(stalled, rows[:2], truncated=True, completed_fields=0)
    assert sizes() == [[str(i) for i in range(8)]]
    runner.record_generation_progress(stalled, rows[:2], truncated=True, completed_fields=0)
    assert sizes() == [['2', '3', '4', '5', '6', '7'], ['0'], ['1']]
    runner.record_generation_progress(stalled, rows[:1], truncated=True, completed_fields=1)
    runner.record_generation_progress(stalled, rows[1:2], truncated=False, completed_fields=0)
    assert not stalled
