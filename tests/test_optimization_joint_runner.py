import asyncio
import json

import httpx
import pytest

from audio_intel import db, optimization_api as routes, optimization_budget as calls
from audio_intel import optimization_engine as engine, optimization_joint as joint
from audio_intel import optimization_joint_runner as runner, optimization_packet_store as checkpoints
from audio_intel import optimization_provider as provider, optimization_store as store
from audio_intel import optimization_summaries as insights
from test_optimization import PROFILE, job
from test_voiceprint_groups_exports import local
from historical_optimization import historical_optimization

pytestmark = pytest.mark.usefixtures('historical_optimization')


def seeded(monkeypatch, sources, limit=10, *, version=None):
    result = {'segments': [{'id': i, 'start': i, 'end': i + 1, 'speaker': str(i), 'text': source}
                           for i, source in enumerate(sources)]}
    units = engine.prepare_units(result)
    for i, u in enumerate(units):
        u['reading_block_id'] = f'block_{i}'
        u['_parts'] = [{**u, 'start_offset': 0, 'end_offset': len(u['original_text']), 'forced_after': False}]
    config = {**PROFILE, 'rewrite_mode': 'rewrite', 'packet_version': 1, 'summary_version': 2,
              'max_llm_calls': limit, 'budget_policy_version': 1, 'call_estimate': {},
              'structured_output_mode': 'json_schema', 'summary_scene_ids': [u['reading_block_id'] for u in units]}
    if version is not None:
        config['joint_workflow_version'] = version
    monkeypatch.setattr(checkpoints, 'compile_plan', joint.prepare)
    run, _ = store.create(job(result), 'joint-review', False, config, engine.source_hash(result), [], units)
    assert store.transition(run, 'running', ('queued',))
    return run


def window_response(row: dict, title: str, summary: str) -> dict:
    # These fixtures contain clean prose; return the text of each requested
    # window using the actual wire schema. Unrequested fields stay absent.
    values = {}
    for chunk in row.get('稿件', []):
        if isinstance(chunk, dict):
            for label, text in chunk.items():
                values['成稿' + label[0]] = text
    if '去赘底稿' in row:
        values['采用底稿'] = False
    if 't' in row['fields']:
        values['t'] = title
    if 's' in row['fields']:
        values['s'] = summary
    return values


def test_resume_requests_only_missing_model_fields_across_packets(local, monkeypatch):
    run = seeded(monkeypatch, ['预算仍在审批中，需要等待进一步的反馈和通知。',
                               '我们将继续跟进研发进度，待收到新的进展后再通知大家。'], 3)
    seen = []
    ready = False
    async def response(client, payload, activity=None):
        rows = json.loads(payload['messages'][-1]['content'])
        seen.append([(r['id'], r['fields']) for r in rows])
        values = {}
        for r in rows:
            values[r['id']] = (window_response(r, '预算审批进度', '预算仍在审批中。') if r['id'] == '0'
                               else window_response(r, '研发进度跟进', '继续跟进研发进度。'))
            if not ready:
                values[r['id']].pop('s' if r['id'] == '0' else 't')
        return json.dumps(values, ensure_ascii=False)
    monkeypatch.setattr(provider, 'completion', response)
    with pytest.raises(calls.BudgetExhausted):
        asyncio.run(runner.execute(routes.Manager(local), run))
    assert not store.publish(run)
    assert seen == [[('0', 'bts'), ('1', 'bts')], [('0', 's'), ('1', 't')], [('0', 's'), ('1', 't')]]
    assert all(u['text'] == u['original_text'] for u in store.units(run))
    partial = insights.read(run)
    assert partial['groups']['0']['state'] == partial['blocks']['block_1']['state'] == 'pending'
    assert partial['groups']['1']['attempt_count'] == partial['blocks']['block_0']['attempt_count'] == 1
    assert partial['blocks']['block_0']['generation_method'] == 'model'
    calls.pause(run)
    with db.connect() as c:
        calls.raise_limit(c, run, 4)
    store.transition(run, 'running', ('paused',))
    ready = True
    asyncio.run(runner.execute(routes.Manager(local), run))
    assert store.publish(run)
    assert seen[-1] == [('0', 's'), ('1', 't')]
    assert calls.usage(run)['calls_used'] == 4
    assert all(u['review_details']['method'] == 'local_check' for u in store.units(run))


def test_repeated_invalid_field_uses_own_source_and_publishes_on_first_submission(local, monkeypatch):
    source = '如果我们核算后的实际损失只有百分之十呢？'
    run = seeded(monkeypatch, [source], version=2)
    sent = []
    async def response(profile, payload, activity=None):
        row, = json.loads(payload['messages'][-1]['content'])
        sent.append(row['fields'])
        return json.dumps({'0': window_response(row, '损失假设', '损失达到百分之九十。')}, ensure_ascii=False)
    monkeypatch.setattr(provider, 'completion', response)
    asyncio.run(runner.execute(routes.Manager(local), run))
    assert store.publish(run) and sent == ['bts', 's']
    entry = insights.read(run)
    assert entry['blocks']['block_0']['generation_method'] == 'model'
    group = entry['groups']['0']
    assert group['generation_method'] == group['quality_notice'] == 'source_excerpt'
    assert group['sentences'] == [source] and group['attempt_count'] == 2
    assert calls.usage(run)['calls_used'] == 2


def test_unrecognized_responses_cannot_publish_a_source_only_body(local, monkeypatch):
    source = '明天是否继续等待预算审批？开会时间仍待确认。'
    run = seeded(monkeypatch, [source], version=2)
    async def response(profile, payload, activity=None):
        return '{"unrelated":{"not-a-field":"bad"}}'
    monkeypatch.setattr(provider, 'completion', response)
    with pytest.raises(engine.InvalidOutput):
        asyncio.run(runner.execute(routes.Manager(local), run))
    assert store.units(run)[0]['text'] is None
    assert not store.publish(run)


@pytest.mark.parametrize('interrupt', [False, True])
def test_missing_sibling_of_a_valid_packet_recovers_its_own_source(local, monkeypatch, interrupt):
    first = '这个项目需要进一步核实预算之后才能提交审批。'
    second = '是不是还需要确认设备的交付周期和验收条件？'
    run = seeded(monkeypatch, [first, second], version=2)
    sent = []
    async def response(profile, payload, activity=None):
        rows = json.loads(payload['messages'][-1]['content'])
        sent.append([row['id'] for row in rows])
        if interrupt and 2 <= len(sent) <= 4:
            raise httpx.ConnectError('Provider offline')
        return json.dumps({row['id']: window_response(row, '预算审批', first)
                           for row in rows if row['id'] == '0'}, ensure_ascii=False)
    monkeypatch.setattr(provider, 'completion', response)
    if interrupt:
        with pytest.raises(httpx.ConnectError):
            asyncio.run(runner.execute(routes.Manager(local), run))
        calls.pause(run)
        assert store.transition(run, 'running', ('paused',))
    asyncio.run(runner.execute(routes.Manager(local), run))
    assert store.publish(run) and sent[0] == ['0', '1'] and all(ids == ['1'] for ids in sent[1:])
    unit = store.units(run)[1]
    assert unit['text'] == second and unit['review_details']['method'] == 'source_restored'
    assert insights.read(run)['groups']['1']['sentences'] == [second]


def test_provider_outage_while_repairing_does_not_become_a_source_excerpt(local, monkeypatch):
    source = '电子签发的票据要一直保留到验收完成以后。'
    run = seeded(monkeypatch, [source], version=2)
    requests = []
    async def response(profile, payload, activity=None):
        row, = json.loads(payload['messages'][-1]['content'])
        requests.append(row['fields'])
        if len(requests) > 1:
            raise httpx.ConnectError('Provider offline')
        answer = window_response(row, '电子票据', source)
        del answer['s']
        return json.dumps({'0': answer}, ensure_ascii=False)
    monkeypatch.setattr(provider, 'completion', response)
    with pytest.raises(httpx.ConnectError):
        asyncio.run(runner.execute(routes.Manager(local), run))
    entry = insights.read(run)
    assert entry['groups']['0']['state'] == 'pending'
    assert entry['blocks']['block_0']['generation_method'] == 'model'
    assert not store.publish(run)


def mock_http(monkeypatch, handler):
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(engine, 'client', lambda _: httpx.AsyncClient(
        base_url='https://provider.invalid/v1/', transport=transport))
    real_sleep = asyncio.sleep
    async def yield_only(seconds):
        await real_sleep(0)
    monkeypatch.setattr(asyncio, 'sleep', yield_only)


def completion_response(value):
    return httpx.Response(200, json={'choices': [
        {'message': {'content': json.dumps(value, ensure_ascii=False)}, 'finish_reason': 'stop'}]})


@pytest.mark.parametrize('failures,limit,error,used', [
    ([503], 6, None, 2), ([429], 6, None, 2), (['timeout'], 6, None, 2),
    ([503] * 3, 6, httpx.HTTPStatusError, 3), ([401], 6, httpx.HTTPStatusError, 1),
    ([503] * 2, 2, calls.BudgetExhausted, 2)])
def test_generation_transport_retries_count_real_posts(local, monkeypatch, failures, limit, error, used):
    source = '预算审批需要等到预算委员会正式开会之后。'
    run = seeded(monkeypatch, [source], limit, version=2)
    sent = []
    def handler(request):
        assert request.method == 'POST' and request.url.path == '/v1/chat/completions'
        row, = json.loads(json.loads(request.content)['messages'][-1]['content'])
        sent.append(row['fields'])
        if len(sent) <= len(failures):
            status = failures[len(sent) - 1]
            if status == 'timeout':
                raise httpx.ReadTimeout('Read timed out', request=request)
            return httpx.Response(status, json={'error': 'injected response'})
        return completion_response({'0': window_response(row, '预算审批', source)})
    mock_http(monkeypatch, handler)
    if error:
        with pytest.raises(error):
            asyncio.run(runner.execute(routes.Manager(local), run))
        assert store.units(run)[0]['text'] is None
    else:
        asyncio.run(runner.execute(routes.Manager(local), run))
        assert store.publish(run)
    assert sent == ['bts'] * used and calls.usage(run)['stages'] == {'generation': used}


@pytest.mark.parametrize('wire,detail,failures,recovered', [
    ('sse', {'code':503}, 3, False), ('json', {'status_code':'429'}, 1, True),
    ('sse', {'type':'server_error'}, 1, True), ('json', {'status':401}, 1, False),
    ('sse', {'code':'invalid_api_key'}, 1, False), ('sse', {}, 1, False)])
def test_reported_service_error_cannot_publish_missing_metadata(local, monkeypatch, wire, detail, failures, recovered):
    source = '参与本次预算讨论的项目还在等待正式批准。'
    run = seeded(monkeypatch, [source], version=2)
    sent = []
    def handler(request):
        row, = json.loads(json.loads(request.content)['messages'][-1]['content'])
        sent.append(row['fields'])
        value = window_response(row, '预算讨论', source)
        if len(sent) == 1:
            value.pop('s')
        elif len(sent) <= failures+1:
            body = {'error':detail}
            if wire == 'json':
                return httpx.Response(200, json=body)
            return httpx.Response(200, text='data: '+json.dumps(body)+'\n\ndata: [DONE]\n\n',
                                  headers={'content-type':'text/event-stream'})
        return completion_response({'0':value})
    mock_http(monkeypatch, handler)
    asyncio.run(routes.Manager(local).execute(run))
    saved = store.get(run)
    if recovered:
        assert saved['published'] and saved['state'] == 'succeeded'
        assert insights.read(run)['groups']['0']['generation_method'] == 'model_repair'
    else:
        assert saved['state'] == ('paused' if failures == 3 else 'failed')
        assert 'Model service reported an error' in saved['error']
        assert insights.read(run)['groups']['0']['state'] == 'pending'
        assert not saved['published']
    assert sent == ['bts'] + ['s'] * (failures + int(recovered))
    assert calls.usage(run)['stages'] == {'generation':len(sent)}


@pytest.mark.parametrize('wire', ['sse', 'json'])
def test_legacy_snapshots_keep_existing_reported_service_error_semantics(monkeypatch, wire):
    body = {'error':{'code':503}}
    def handler(request):
        if wire == 'json':
            return httpx.Response(200, json=body)
        return httpx.Response(200, text='data: '+json.dumps(body)+'\n\n',
                              headers={'content-type':'text/event-stream'})
    mock_http(monkeypatch, handler)
    with pytest.raises(engine.InvalidOutput, match='Invalid completion'):
        asyncio.run(engine.streamed_text({**PROFILE, 'joint_workflow_version':1}, {'messages':[]}))


@pytest.mark.parametrize('failures,limit,error', [([503], 8, None), ([503]*3, 8, httpx.HTTPStatusError),
                                                 ([401], 8, httpx.HTTPStatusError), ([503], 3, None)])
def test_review_transport_retries_and_concurrent_budget(local, monkeypatch, failures, limit, error):
    sources = ['明天是否继续等待预算审批？开会时间仍待确认。','目前是否继续跟进设备验收？方案仍待确认。']
    run = seeded(monkeypatch, sources, limit, version=2)
    candidates = [text.replace('是否', '').replace('？', '。') for text in sources]
    checkpoints.generation(run, [(i, text, 'model') for i, text in enumerate(candidates)])
    sent = []
    def handler(request):
        rows = json.loads(json.loads(request.content)['messages'][-1]['content'])
        if 'fields' in rows[0]:
            return completion_response({r['id']: window_response(r, '预算审批' if r['id']=='0' else '设备验收',
                                                                  sources[int(r['id'])]) for r in rows})
        row, = rows
        sent.append(row['id'])
        if row['id']=='0' and sent.count('0') <= len(failures):
            return httpx.Response(failures[sent.count('0')-1], json={'error':'injected response'})
        return completion_response({row['id']: {'verdict':'uncertain'}})
    mock_http(monkeypatch, handler)
    monkeypatch.setattr(runner, 'pack_reviews', lambda config, rows, **kwargs: [[row] for row in rows])
    if error:
        with pytest.raises(error):
            asyncio.run(runner.execute(routes.Manager(local), run))
        assert sent.count('0') == len(failures)
    else:
        asyncio.run(runner.execute(routes.Manager(local), run))
        assert store.publish(run) and sent.count('1') == 1
        first = store.units(run)[0]
        assert first['text'] == sources[0]
        assert first['review_details']['restoration_reason'] == ('call_budget' if limit==3 else 'uncertain')
        assert sent.count('0') == (1 if limit==3 else 2)
    assert calls.usage(run)['stages'] == {'generation': 1, 'review':len(sent)}
    assert calls.usage(run)['calls_used'] <= limit


def test_independent_uncertainty_restores_exact_changed_clause_only(local, monkeypatch):
    source = '这次会议就安排在明天的下午。那个那个我们还在准备材料。预算尚未审批。'
    run = seeded(monkeypatch, [source])
    candidate = '这次会议就安排在明天的下午。我们还在准备材料。预算尚未获批。'
    checkpoints.generation(run, [(0, candidate, 'model')])
    sent = []
    async def response(client, payload, activity=None):
        rows = json.loads(payload['messages'][-1]['content'])
        sent.append(rows)
        if 'fields' in rows[0]:
            return '{"0":{"t":"会议安排","s":"预算尚未审批。"}}'
        assert [(r['source'], r['candidate']) for r in rows] == [(source, candidate)]
        return '{"0":{"verdict":"uncertain"}}'
    monkeypatch.setattr(provider, 'completion', response)
    asyncio.run(runner.execute(routes.Manager(local), run))
    assert store.publish(run)
    unit = store.units(run)[0]
    assert unit['text'] == '这次会议就安排在明天的下午。我们还在准备材料。预算尚未审批。'
    assert store.parts(run, 0)[0]['text'] == unit['text']
    assert unit['review_details'].pop('restored_elapsed_ms') >= 0
    assert unit['review_details'] == {'stage': 'review', 'issues': [], 'method': 'source_restored',
        'independent_model': True, 'independent_verdict': 'uncertain', 'candidate_outcome': 'uncertain', 'restoration_reason': 'uncertain',
        'restored_spans': [{'start': source.index('预算'), 'end': len(source)}]}
    assert unit['candidate_text'] is None
    assert calls.usage(run)['stages'] == {'generation': 1, 'review': 1}


def test_budget_exhaustion_reverts_flagged_prose_without_model_review(local, monkeypatch):
    source = '明天是否继续等待预算审批？开会时间仍待确认。'
    run = seeded(monkeypatch, [source], 1)
    checkpoints.generation(run, [(0, '明天继续等待预算审批。开会时间仍待确认。', 'model')])
    async def response(client, payload, activity=None):
        return '{"0":{"t":"预算审批安排","s":"询问是否继续等待预算审批。"}}'
    monkeypatch.setattr(provider, 'completion', response)
    asyncio.run(runner.execute(routes.Manager(local), run))
    unit = store.units(run)[0]
    assert store.publish(run) and unit['text'] == source
    assert unit['review_details']['method'] == 'source_restored'
    assert 'independent_model' not in unit['review_details']
    assert unit['review_details']['restoration_reason'] == 'call_budget'
    assert calls.usage(run)['calls_used'] == 1


@pytest.mark.parametrize('wire_format', ['json_schema', 'json_object', 'prompt'])
def test_review_too_large_for_16k_context_restores_without_request(local, monkeypatch, wire_format):
    source = ('我们预计将在周四结束测试。后续是否发布要等待测试结果。' * 10)[:150]
    candidate = source.replace('预计将在周四', '将在周五')
    run = seeded(monkeypatch, [source], version=2)
    with db.connect() as c:
        c.execute("UPDATE transcript_optimizations SET config_json=json_set(config_json,'$.context_length',16384,'$.max_output_tokens',12288,"
                  "'$.structured_output_mode',?) WHERE id=?", (wire_format, run))
    checkpoints.generation(run, [(0, candidate, 'model')])
    config = store.get(run)['config']
    assert not runner.review_packs(config, store.units(run), [])
    sent = []
    async def response(profile, payload, activity=None):
        rows = json.loads(payload['messages'][-1]['content'])
        sent.append(rows[0]['fields'])
        return '{"0":{"t":"测试安排","s":"讨论测试进度与发布安排。"}}'
    monkeypatch.setattr(provider, 'completion', response)
    asyncio.run(runner.execute(routes.Manager(local), run))
    assert sent == ['ts'] and store.publish(run)
    unit, = store.units(run)
    assert unit['text'] == source
    assert unit['review_details']['restoration_reason'] == 'missing_verdict'
    assert 'configured context' in unit['review_details']['diagnostic']
    assert not unit['review_details'].get('independent_model')


def test_missing_review_rows_are_pooled_and_grounding_is_not_repolled(local, monkeypatch):
    sources = ['早上的项目协调会议预计在周五举行。', '这份预算可能需要周六之前才能获得审批。']
    run = seeded(monkeypatch, sources)
    candidates = [sources[0].replace('预计在', '计划在'), sources[1].replace('可能需要', '也许需要')]
    checkpoints.generation(run, [(i, t, 'model') for i, t in enumerate(candidates)])
    reviews = []
    async def response(client, payload, activity=None):
        rows = json.loads(payload['messages'][-1]['content'])
        if 'fields' in rows[0]:
            return json.dumps({r['id']: {'t': ['协调会议','预算审批'][int(r['id'])],
                's': sources[int(r['id'])]} for r in rows}, ensure_ascii=False)
        reviews.append(sorted(r['id'] for r in rows))
        if len(reviews) == 1:
            return '{"1":{"verdict":"fact","source_quote":"无依据","candidate_quote":"无依据","reason":"test"}}'
        return '{"0":{"verdict":"pass"}}'
    monkeypatch.setattr(provider, 'completion', response)
    asyncio.run(runner.execute(routes.Manager(local), run))
    assert store.publish(run)
    assert reviews == [['0', '1'], ['0']]
    first, second = store.units(run)
    assert first['review_details']['method'] == 'independent_model'
    assert second['review_details']['method'] == 'source_restored' and second['text'] == sources[1]
    assert 'independent_model' not in second['review_details']


def test_fixed_risk_challenge_never_accepts_known_fact_changes_locally():
    from pathlib import Path
    from audio_intel.optimization_sources import source_groups
    from scripts.evaluate_optimization import load_corpus
    for name in ('optimization_quality', 'optimization_quality_long'):
        cases = load_corpus(Path('tests/fixtures') / f'{name}.json')['cases']
        units = [{**source_groups({'segments': c['source_segments']})[0], 'text': c['review_candidate']} for c in cases]
        packs = runner.review_packs(PROFILE, units, [])
        review_ids = {int(r['id']) for pack in packs for r in pack}
        assert all(i in review_ids for i, c in enumerate(cases) if c['expected_review'] == 'fact')
        if name == 'optimization_quality':
            assert len(review_ids) < len(cases)


def test_expired_time_target_completes_mandatory_fields_and_only_skips_optional_review(local, monkeypatch):
    from datetime import datetime, timedelta, timezone
    source = '他们可能周四抵达，之后再确认。'
    run = seeded(monkeypatch, [source], 45)
    with db.connect() as conn:
        conn.execute("""UPDATE transcript_optimizations SET config_json=json_set(config_json,
            '$.joint_deadline_seconds',540), created_at=? WHERE id=?""",
            ((datetime.now(timezone.utc) - timedelta(seconds=550)).isoformat(), run))
    checkpoints.generation(run, [(0, '他们周四抵达，之后再确认。', 'model')])
    sent = []
    async def response(client, payload, activity=None):
        rows = json.loads(payload['messages'][-1]['content'])
        sent.append(rows[0]['fields'])
        return '{"0":{"t":"抵达日期","s":"他们可能周四抵达。"}}'
    monkeypatch.setattr(provider, 'completion', response)
    asyncio.run(runner.execute(routes.Manager(local), run))
    assert sent == ['ts'] and store.publish(run)
    details = store.units(run)[0]['review_details']
    assert details['method'] == 'source_restored' and details['restoration_reason'] == 'deadline'
    assert details['restored_elapsed_ms'] >= 540_000
    assert 'independent_model' not in details and calls.usage(run)['calls_used'] == 1
    assert insights.read(run)['blocks']['block_0']['generation_method'] == 'model'


def test_resume_coalesces_misses_from_many_frozen_packets_into_one_call(local, monkeypatch):
    monkeypatch.setattr(joint, 'prepare', lambda config, units, terms: [
        ('generation', [str(i)]) for i in range(len(units))])
    run = seeded(monkeypatch, ['在继续讨论之前先确认本周设备的验收进度。',
                               '明天还需要再次开会确认软件测试的具体进展。'], 2)
    seen = []
    async def response(client, payload, activity=None):
        rows = json.loads(payload['messages'][-1]['content'])
        seen.append(sorted((r['id'], r['fields']) for r in rows))
        answers = {r['id']: window_response(r, ['设备验收','测试进展'][int(r['id'])],
                                            ['确认设备验收进度。','确认测试进展。'][int(r['id'])]) for r in rows}
        if len(rows) == 1:
            answers[rows[0]['id']].pop('t')
        return json.dumps(answers, ensure_ascii=False)
    monkeypatch.setattr(provider, 'completion', response)
    with pytest.raises(calls.BudgetExhausted):
        asyncio.run(runner.execute(routes.Manager(local), run))
    attempted, errors = checkpoints.joint_history(run)
    assert runner.estimate_pending_generation(store.get(run)['config'], store.units(run), [], checkpoints.pending(run),
                                              attempted, previous_errors=errors) == 1
    calls.pause(run)
    with db.connect() as conn:
        calls.raise_limit(conn, run, 3)
    store.transition(run, 'running', ('paused',))
    asyncio.run(runner.execute(routes.Manager(local), run))
    assert store.publish(run) and seen[-1] == [('0', 't'), ('1', 't')]
    assert calls.usage(run)['calls_used'] == 3


def test_valid_fact_evidence_outside_edits_restores_entire_owned_body(local, monkeypatch):
    source = '档案已经转交。领取材料需要先办手续。'
    candidate = '档案已经转交。领取材料建议先办手续。'
    run = seeded(monkeypatch, [source])
    checkpoints.generation(run, [(0, candidate, 'model')])
    async def response(client, payload, activity=None):
        rows = json.loads(payload['messages'][-1]['content'])
        if 'fields' in rows[0]:
            return '{"0":{"t":"材料领取手续","s":"领取材料需要先办手续。"}}'
        return '{"0":{"verdict":"fact","source_quote":"档案已经转交","candidate_quote":"档案已经转交","reason":"断句后的上下文改变归属"}}'
    monkeypatch.setattr(provider, 'completion', response)
    asyncio.run(runner.execute(routes.Manager(local), run))
    assert store.publish(run)
    u = store.units(run)[0]
    assert u['text'] == source and u['candidate_text'] is None
    assert store.parts(run, 0)[0]['text'] == source
    assert u['review_details']['candidate_outcome'] == 'fact'
    assert u['review_details']['method'] == 'source_restored' and u['review_details']['independent_model']


def test_fixed_joint_challenge_reports_candidate_verdict_before_correction(local, monkeypatch):
    from scripts.benchmark_optimization_reviews import trial
    from scripts.evaluate_optimization import load_corpus
    corpus = {c['id']: c for c in load_corpus()['cases']}
    cases = [corpus['changed_fact_negation'], corpus['acceptable_already_clear']]
    async def response(client, payload, activity=None):
        rows = json.loads(payload['messages'][-1]['content'])
        assert len(rows) == 1 and rows[0]['candidate'] == cases[0]['review_candidate']
        return '{"0":{"verdict":"fact","source_quote":"还没到","candidate_quote":"已经到货","reason":"将尚未到货改成了已经到货"}}'
    monkeypatch.setattr(provider, 'completion', response)
    cfg = {**PROFILE, 'model': 'qwen3.5:9b', 'packet_presence_penalty': 0}
    row = asyncio.run(trial(cfg, cases, 'joint', 1))
    assert row['cases'] == 2 and row['error_type'] is None
    assert row['matrix']['fact']['fact'] == row['final_outcome_matrix']['fact']['pass'] == 1
    assert row['methods'] == {'local_check': 1, 'source_restored': 1}
    assert row['independent_verdicts'] == row['restored_candidates'] == row['calls'] == 1


@pytest.mark.parametrize(('source', 'candidate'), [
    ('那家商店已经营业了吧？', '那家商店营业。'),
    ('南门已经开放了吗？', '南门能开放吗？'),
    ('检查排在下星期四，不是这个星期四。', '如果本周四检查，就直接联系医生。'),
    ('清点入库八十七件，另有四件正在运输。', '清点入库八十余件，另有四件正在运输。'),
])
def test_grounded_rules_veto_a_contradictory_independent_pass(source, candidate):
    unit = {'original_text': source, 'text': candidate}
    context = runner.review_context([unit])
    rows = runner.review_rows([unit], [], context)
    result = runner.resolve_review(rows[0], unit, {'verdict': 'pass'}, context)
    assert result['restored_text'] == source and result['details']['candidate_outcome'] == 'uncertain'
    assert result['details']['diagnostic'] and result['details']['method'] == 'source_restored'


@pytest.mark.parametrize(('source', 'candidate'), [
    ('南门已经开放了吗？', '请确认南门是否开放。'),
    ('北门可以开放吗？', '北门能否开放？'),
    ('本周五不行。下周五安排开庭。', '开庭定在下个星期五。'),
    ('交付七十三套成品，还需约二十套。', '交付73套成品，还需二十余套。'),
    ('实收八十九件，清单写的是八十件。', '清单八十件，实收89件。'),
])
def test_grounded_rules_allow_parallel_events_and_equivalent_queries(source, candidate):
    assert runner.claims.concern(source, candidate) is None


def test_truncated_original_packets_share_one_repair_after_durable_progress(local, monkeypatch):
    sources = ['预算审批', '合同草拟', '设备验收', '会议组织', '仓库盘点', '系统联调', '人员安排', '清单核实']
    original = [[str(i), str(i + 1)] for i in range(0, len(sources), 2)]
    monkeypatch.setattr(joint, 'prepare', lambda *_: [('generation', ids) for ids in original])
    run = seeded(monkeypatch, sources, limit=5)
    requested = []

    async def completion(client, payload, activity=None):
        rows = json.loads(payload['messages'][-1]['content'])
        ids = [row['id'] for row in rows]
        requested.append(ids)
        values = {key: {'t': sources[int(key)], 's': sources[int(key)]} for key in ids}
        if ids in original:
            first = json.dumps({ids[0]: values[ids[0]]}, ensure_ascii=False)
            prefix = first[:-1] + ',' + json.dumps(ids[1]) + ':{"t":'
            raise provider.OutputLimitError('length', partial=prefix)
        return json.dumps(values, ensure_ascii=False)

    monkeypatch.setattr(provider, 'completion', completion)
    asyncio.run(runner.execute(routes.Manager(local), run))
    assert store.publish(run)
    assert sorted(requested[:-1]) == original
    assert requested[-1] == ['1', '3', '5', '7']
    assert calls.usage(run)['stages'] == {'generation': 5}
