import asyncio
import json

import pytest

from audio_intel import optimization_api as routes
from audio_intel import optimization_budget as calls
from audio_intel import optimization_compact as compact
from audio_intel import optimization_engine as engine
from audio_intel import optimization_packet_policy as policy
from audio_intel import optimization_packet_store as checkpoints
from audio_intel import optimization_provider as provider
from audio_intel import optimization_store as store
from audio_intel import optimization_summaries as insights
from test_optimization import PROFILE, job
from test_voiceprint_groups_exports import local


def test_sparse_edits_are_relative_to_the_immutable_unit():
    assert compact.apply_edit('嗯。预算未批。', ['1:']) == '预算未批。'
    assert compact.apply_edit('Three proposals.', []) == 'Three proposals.'
    assert ''.join(compact.source_spans('A. B。你好！”\n再见！')) == 'A. B。你好！”\n再见！'
    for source, edit in [
        ('还有项目。', ['2:未知']),
        ('费用不变。明天再议。', ['1-2:预算待讨论。', '2:重复']),
        ('内容不能遗失。', ['1:']),
        ('那个那个预算还没批，我们仍在等待进一步通知。', []),
    ]:
        with pytest.raises(ValueError):
            compact.apply_edit(source, edit)


def test_duplicate_rows_are_rejected_without_losing_siblings():
    answer = json.loads('{"0":[],"0":[],"1":[{"a":1,"b":1,"v":"成稿"}],"9":[]}',
                        object_pairs_hook=compact.packets.unique_object)
    assert compact.indexed_rows(answer, {'0', '1', '2'}, 'generation') == {'1': {'v': ['1-1:成稿']}}


def reviewed(values):
    statuses = {'p': 'pass', 'f': 'fact', 'u': 'uncertain'}
    return {key: {'verdict': statuses.get(verdict), 'summary': summary, 'title': title,
                  'source_quote': '', 'candidate_quote': '', 'reason': ''} for key, verdict, summary, title in values}


def test_compact_independent_review_and_partial_checkpoint(local, monkeypatch):
    result = {'segments': [{'id': i, 'start': i, 'end': i + 1, 'speaker': str(i),
                            'text': '那个那个预算还没批，我们仍在等待进一步通知。'} for i in range(2)]}
    profile = {**PROFILE, 'summary_scene_ids': ['block_0', 'block_1'], 'summary_version': 2,
               'rewrite_mode': 'rewrite', 'packet_version': 1, 'budget_policy_version': 1,
               'max_llm_calls': 6, 'call_estimate': {}, 'structured_output_mode': 'json_schema'}
    units = engine.prepare_units(result)
    for i, unit in enumerate(units):
        unit['reading_block_id'] = f'block_{i}'
        unit['_parts'] = [{k: v for k, v in unit.items() if k != '_parts'}]
    monkeypatch.setattr(checkpoints, 'compile_plan', compact.prepare)
    run, _ = store.create(job(result), 'compact', False, profile, engine.source_hash(result), [], units)
    assert store.transition(run, 'running', ('queued',))
    attempts = []
    async def completion(client, body, activity=None):
        sent = json.loads(body['messages'][-1]['content'])
        ids = [row['id'] for row in sent]
        generation = 'need' not in sent[0]
        attempts.append((generation, ids))
        if generation:
            values = {key: [{'a': 1, 'b': 1, 'v': '预算还没批，我们仍在等待进一步通知。'}] for key in ids}
            if len(attempts) == 1:
                values.pop(ids[-1])
            return json.dumps(values, ensure_ascii=False)
        else:
            for row in sent:
                if 'review' in row['need']:
                    candidate = (''.join(part if isinstance(part, str) else part['candidate'] for part in row['parts'])
                                 if 'parts' in row else row.get('candidate', row.get('source')))
                    assert candidate == '预算还没批，我们仍在等待进一步通知。'
            values = [[key, 'p', '预算还没批，我们仍在等待进一步通知。', '预算审批'] for key in ids]
            if len(attempts) == 3:
                values[1][3] = '='
            else:
                assert sent[0]['need'] == ['title']
        return json.dumps(reviewed(values), ensure_ascii=False)
    monkeypatch.setattr(provider, 'completion', completion)
    asyncio.run(compact.execute(routes.Manager(local), run))
    assert store.publish(run)
    assert attempts == [(True, ['0', '1']), (True, ['1']), (False, ['0', '1']), (False, ['1'])]
    usage = calls.usage(run)
    assert usage['calls_used'] == 4 and usage['stages'] == {'generation': 2, 'finalization': 2}
    assert all(u['text'] == '预算还没批，我们仍在等待进一步通知。' and u['review_outcome'] == 'pass' for u in store.units(run))
    saved = insights.read(run)
    assert all(v['state'] == 'ready' for v in [*saved['blocks'].values(), *saved['groups'].values()])
    assert saved['blocks']['block_1']['title'] == '预算审批'
    assert saved['blocks']['block_1']['attempt_count'] == 2
    assert saved['groups']['1']['attempt_count'] == 1


def test_truncated_or_missing_response_never_silently_accepts_units(local, monkeypatch):
    result = {'segments': [{'id': 0, 'start': 0, 'end': 2, 'text': '人口数据目前尚未公布，需要等待进一步统计报告。'}]}
    profile = {**PROFILE, 'rewrite_mode': 'rewrite', 'summary_version': 2,
               'packet_version': 1, 'budget_policy_version': 1, 'max_llm_calls': 2, 'call_estimate': {}}
    units = policy.prepare(profile, result, [])
    profile['packet_joint'] = False
    monkeypatch.setattr(checkpoints, 'compile_plan', compact.prepare)
    run, _ = store.create(job(result), 'compact', False, profile, engine.source_hash(result), [], units)
    assert store.transition(run, 'running', ('queued',))
    async def empty(*args):
        return '{"rows":[]}'
    monkeypatch.setattr(provider, 'completion', empty)
    with pytest.raises(engine.InvalidOutput, match='require repair'):
        asyncio.run(compact.execute(routes.Manager(local), run))
    assert calls.usage(run)['calls_used'] == 1 and store.units(run)[0]['text'] is None
    assert not store.publish(run)


def test_eligible_hotwords_and_fact_evidence():
    terms = ['Atlas', '北京大学', '无关名称', 'Beam', 'Bead']
    index = compact.term_index(terms, {'0': {'source': '我听说北经大学用 Atlaas 和 Beak。'}})
    assert index['0'] == ['Atlas', '北京大学']
    answer = {'0': {'verdict': 'fact', 'source_quote': '尚未批准', 'candidate_quote': '已经批准', 'reason': '改变批准状态'},
              '1': {'verdict': 'uncertain'}}
    values = compact.indexed_rows(answer, {'0', '1'}, 'finalization')
    assert values['0']['source_quote'] == '尚未批准' and values['1']['verdict'] == 'uncertain'


def test_truncated_generation_splits_once_and_preserves_a_review_failure(local, monkeypatch):
    from audio_intel.optimization_provider import OutputLimitError
    result = {'segments': [{'id': i, 'speaker': str(i), 'start': i, 'end': i + 1,
                            'text': '预算可以明天提交吗？希望你能确认后通知我们。'} for i in range(2)]}
    profile = {**PROFILE, 'rewrite_mode': 'rewrite', 'summary_version': 2, 'packet_version': 1,
               'budget_policy_version': 1, 'max_llm_calls': 5, 'call_estimate': {}, 'max_output_tokens': 256}
    units = engine.prepare_units(result)
    monkeypatch.setattr(checkpoints, 'compile_plan', compact.prepare)
    run, _ = store.create(job(result), 'compact', False, profile, engine.source_hash(result), [], units)
    store.transition(run, 'running', ('queued',))
    calls_seen = []
    async def completion(client, body, activity=None):
        assert body['max_tokens'] == 256
        rows = json.loads(body['messages'][-1]['content'])
        ids = [r['id'] for r in rows]
        calls_seen.append(ids)
        if len(calls_seen) == 1:
            raise OutputLimitError('truncated')
        if 'need' not in rows[0]:
            assert len(ids) == 1
            return json.dumps({ids[0]: []})
        return json.dumps(reviewed([[key, '', '询问预算提交时间。', ''] for key in ids]))
    monkeypatch.setattr(provider, 'completion', completion)
    with pytest.raises(engine.InvalidOutput, match='incomplete'):
        asyncio.run(compact.execute(routes.Manager(local), run))
    assert calls_seen[:3] == [['0', '1'], ['0'], ['1']]
    assert not store.publish(run)
    assert calls.usage(run)['calls_used'] == 5
    assert all(item['review_outcome'] == 'pending' for item in store.units(run))
    assert all(value['attempt_count'] == 1 for value in insights.read(run)['groups'].values())


def test_concurrent_failure_drains_paid_sibling_and_stops_new_dispatch():
    async def verify():
        started, stopping = asyncio.Event(), asyncio.Event()
        stopped = []
        async def process(node):
            if node == 0:
                await started.wait()
                stopping.set()
                raise RuntimeError('stopped')
            started.set()
            await stopping.wait()
            await asyncio.sleep(0)
            stopped.append(node)
        with pytest.raises(RuntimeError, match='stopped'):
            await compact.ordered_maps([0, 1, 2], 2, process)
        assert stopped == [1]
        assert not [t for t in asyncio.all_tasks() if t != asyncio.current_task() and not t.done()]
    asyncio.run(verify())


def test_unavailable_required_insight_resumes_only_missing_fields(local, monkeypatch):
    from audio_intel import optimization_summary_policy
    result = {'segments': [{'id': 0, 'start': 0, 'end': 2, 'text': '预算仍在审批中，需要等待进一步的反馈和通知。'}]}
    cfg = {**PROFILE, 'rewrite_mode': 'rewrite', 'summary_version': 2, 'packet_version': 1,
           'budget_policy_version': 1, 'max_llm_calls': 5, 'call_estimate': {}}
    units = policy.prepare(cfg, result, [])
    cfg['packet_joint'] = False
    monkeypatch.setattr(checkpoints, 'compile_plan', compact.prepare)
    monkeypatch.setattr(optimization_summary_policy, 'extract_source', lambda *args: [])
    run, _ = store.create(job(result), 'resume-compact', False, cfg, engine.source_hash(result), [], units)
    store.transition(run, 'running', ('queued',))
    ready = False
    needs = []
    async def completion(connection, body, activity=None):
        rows = json.loads(body['messages'][-1]['content'])
        if 'need' not in rows[0]:
            needs.append('generation')
            return '{"0":[]}'
        needs.append(rows[0]['need'])
        return json.dumps(reviewed([['0', 'p', '预算仍在审批中，需要等待进一步的反馈和通知。' if ready else '', '']]))
    monkeypatch.setattr(provider, 'completion', completion)
    with pytest.raises(engine.InvalidOutput, match='incomplete'):
        asyncio.run(compact.execute(routes.Manager(local), run))
    assert not store.publish(run)
    assert insights.read(run)['groups']['0']['state'] == 'pending'
    store.transition(run, 'paused', ('running',))
    store.transition(run, 'running', ('paused',))
    ready = True
    asyncio.run(compact.execute(routes.Manager(local), run))
    assert store.publish(run)
    assert needs == ['generation', ['review', 'summary'], ['summary'], ['summary']]


def test_fixed_review_benchmark_seeds_only_fixed_candidates(local, monkeypatch):
    from scripts.benchmark_optimization_reviews import matrix, trial
    from scripts.evaluate_optimization import load_corpus

    observed = []
    async def completion(connection, body, activity=None):
        rows = json.loads(body['messages'][-1]['content'])
        observed.append(rows)
        if 'need' in rows[0]:
            return json.dumps(reviewed([[i['id'], 'p', '项目计划', '项目计划'] for i in rows]))
        if 'candidate' in rows[0]:
            return json.dumps({i['id']: {'verdict': 'pass', 'source_quote': '', 'candidate_quote': '',
                                         'reason': '', 'summary': '项目计划'} for i in rows})
        return json.dumps({i['id']: '项目计划' for i in rows})
    monkeypatch.setattr(provider, 'completion', completion)
    cfg = {**PROFILE, 'model': 'qwen3.5:9b', 'packet_presence_penalty': 0}
    for name in ('v1', 'compact'):
        result = asyncio.run(trial(cfg, load_corpus()['cases'][:3], name, 1))
        assert result['error_type'] is None and result['cases'] == 3
        assert 'generation' not in result['stages']
        assert sum(sum(values.values()) for values in result['matrix'].values()) == 3
    assert matrix({'0': 'fact'}, {})['fact']['missing'] == 1


def test_source_span_salvage_never_introduces_rejected_fact_or_fabricates_success():
    text = '嗯，我们明天开会。预算还没批。'
    item = {'unit': {'original_text': text}, 'source': text}
    ownership = policy.SourceOwnership([text])
    candidate, method = compact.recover_edit(item, ['1:我们明天开会。', '2:预算增加了100万元。'],
                                             ownership, False)
    assert method == 'mixed' and candidate == '我们明天开会。预算还没批。'
    candidate, method = compact.recover_edit(item, ['2:预算增加了100万元。'], ownership, False)
    assert method == 'basic_cleanup' and '100' not in candidate
    with pytest.raises(ValueError):
        compact.recover_edit(item, ['999:伪造的原文位置。'], ownership, False)


def test_pooled_repairs_preserve_mandatory_review_slots(local, monkeypatch):
    result = {'segments': [{'id': i, 'speaker': str(i), 'start': i, 'end': i + 1, 'text': '请再核对会议时间，并尽快把确认结果通知我们。'}
                           for i in range(6)]}
    cfg = {**PROFILE, 'rewrite_mode': 'rewrite', 'summary_version': 2, 'packet_version': 1,
           'budget_policy_version': 1, 'max_llm_calls': 8, 'call_estimate': {}}
    units = engine.prepare_units(result)
    pairs = [['0', '1'], ['2', '3'], ['4', '5']]
    plan = [(stage, pair) for stage in ('generation', 'finalization') for pair in pairs]
    monkeypatch.setattr(checkpoints, 'compile_plan', lambda *args: plan)
    run, _ = store.create(job(result), 'pool', False, cfg, engine.source_hash(result), [], units)
    store.transition(run, 'running', ('queued',))
    edits, reviews = [], []
    async def completion(connection, body, activity=None):
        rows = json.loads(body['messages'][-1]['content'])
        ids = [r['id'] for r in rows]
        if 'need' not in rows[0]:
            edits.append(ids)
            return json.dumps({k: [] for k in (ids if len(ids) == 3 else ids[:1])})
        reviews.append(ids)
        return json.dumps(reviewed([[k, 'p', '核对会议时间' if len(ids) == 3 or i == 0 else '', '']
                                    for i, k in enumerate(ids)]))
    monkeypatch.setattr(provider, 'completion', completion)
    asyncio.run(compact.execute(routes.Manager(local), run))
    assert store.publish(run)
    assert edits[-1] == reviews[-1] == ['1', '3', '5']
    assert calls.usage(run)['calls_used'] == 8
    from audio_intel import db
    with db.connect() as conn:
        keys = [row[0] for row in conn.execute('SELECT node_key FROM optimization_calls WHERE run_id=?', (run,))]
    assert sum(':repair:' in key for key in keys) == 2


def test_short_foreign_sources_remain_with_their_own_speaker():
    sources = ['大家晚上好。', '看看年底能否交付。', '等一下。', '上述材料仍待确认。']
    guard = compact.CompactOwnership(sources)
    assert guard.error(sources[2], '大家晚上好。')
    assert guard.error(sources[3], '年底能否交付')
    assert guard.error(sources[0], '=')
    assert guard.error(sources[3], '材料仍待确认。') is None
    assert not compact.needs_generation({'unit': {'original_text': sources[2]}, 'source': sources[2]}, False)


def test_shared_comparison_preserves_source_and_candidate_exactly():
    source = '预算仍在审批中，尚未得到最终批准。' * 8
    for candidate in (source, source.replace('尚未', '已经', 1), source[8:], '完全不同'):
        payload = compact.comparison_input({'source': source, 'candidate': candidate,
                                           'changed_excerpts': [], 'highlights_truncated': False})
        if 'parts' in payload:
            original = ''.join(p if isinstance(p, str) else p['source'] for p in payload['parts'])
            edited = ''.join(p if isinstance(p, str) else p['candidate'] for p in payload['parts'])
        else:
            original = payload['source']
            edited = original if payload.get('same') else payload['candidate']
        assert original == source and edited == candidate


@pytest.mark.parametrize(('source', 'candidate'), [
    ('测试发现错误率要下降。', '测试发现错误率不下降。'),
    ('温度继续升高。', '温度持续降低。'),
    ('要不要先准备三份呢？', '不能只准备三份。'),
    ('我已到机场，其他人下午应该会过来吧。', '其他人下午会过来。'),
    ('有人听说这个系统是另外的公司研发的，我也不清楚。', '该系统由另外的公司研发。'),
    ('五十就能，我们再去找设备。', '五十就能找到设备。'),
])
def test_claim_changes_are_grounded_in_specific_source_clauses(source, candidate):
    old, new, reason = compact.conflict(source, candidate)
    assert reason and old in source and new in candidate
    with pytest.raises(ValueError):
        compact.apply_edit(source, ['1:' + candidate])
    item = {'unit': {'original_text': source}, 'source': source}
    text, method = compact.recover_edit(item, ['1:' + candidate], compact.CompactOwnership([source]), False)
    assert method == 'basic_cleanup' and not compact.conflict(source, text)


@pytest.mark.parametrize(('source', 'candidate'), [
    ('准确率要下降，成本要下降。', '准确率下降。'),
    ('准确率上升，错误率下降。', '错误率降低，准确率提高。'),
    ('昨天温度上升，今天温度下降。', '今天温度下降。'),
    ('要不要准备三份？不能只打印四份。', '不能只打印四份。'),
    ('昨天他们应该会过来，今天他们会过来。', '今天他们会过来。'),
    ('有人听说这家公司研发了系统。', '据说这家公司研发了系统。'),
    ('上午开会，下午他们应该会过来。', '今天上午开会。'),
    ('十就能，我们再去找设备。另一套十就能找到设备。', '十就能找到设备。'),
])
def test_unrelated_or_equally_qualified_claims_remain_valid(source, candidate):
    assert compact.conflict(source, candidate) is None
