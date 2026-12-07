import asyncio
import json

import pytest

from audio_intel import db, optimization_budget as calls, optimization_compact_topics as compact
from audio_intel import optimization_engine as engine, optimization_store as store, optimization_topics as topics
from audio_intel.optimization_concurrency import ordered_maps
from test_optimization import configured, job
from test_voiceprint_groups_exports import local
from historical_optimization import historical_optimization

pytestmark = pytest.mark.usefixtures('historical_optimization')


def test_recurring_ranges_and_ambiguous_rows_expand_to_exact_source_ids():
    items = [{'id': str(i)} for i in (13, 14, 18, 21, 25)]
    labels = [{'title': 'Budget', 'summary': 'Discuss budgets.'}, {'title': 'Testing', 'summary': 'Discuss testing.'}]
    result = compact.decode({'topics': labels, 'starts': [[1, 1], [3, 2], [4, 1], [5, 0]], 'last_row': 5}, items)
    assert [t['source_ids'] for t in result['topics']] == [['13', '14', '21'], ['18']]
    assert result['unclassified'] == ['25']


@pytest.mark.parametrize(('starts', 'last_row'), [
    ([], 3), ([[2, 1]], 3), ([[1, 1], [3, 1], [2, 1]], 3), ([[1, 1], [1, 0]], 3),
    ([[1, 1]], 2), ([[1, 1], [4, 0]], 3), ([[1, 2]], 3), ([[True, 1]], 3),
    ([[1, 0]], 3), ([[1, 3, 1]], 3), ([[1, 1]], True)
])
def test_invalid_coverage_or_unused_topic_rejected(starts, last_row):
    with pytest.raises(engine.InvalidOutput):
        compact.decode({'topics': [{'title': 'Budget', 'summary': 'Discuss budgets.'}],
                        'starts': starts, 'last_row': last_row}, [{'id': str(i)} for i in range(3)])


def test_checkpointed_maps_resume_without_replaying_valid_nodes(configured, monkeypatch):
    result = {'segments': [{'id': n, 'text': f'讨论预算和测试项目{n}。', 'start': n, 'end': n+1} for n in range(24)]}
    config = {**store.settings(), 'prompt_version': engine.PROMPT_VERSION, 'analyze_topics': True,
              'compact_workflow_version': 1, 'budget_policy_version': 1, 'max_llm_calls': 20,
              'compact_concurrency': 2, 'max_output_tokens': 128, 'call_estimate': {}}
    run, _ = store.create(job(result), 'compact-topics', False, config, engine.source_hash(result),
                          [], engine.prepare_units(result), topic_result=result)
    store.transition(run, 'running', ('queued',))
    atoms = topics.sources(result)
    assert topics.estimate(config, atoms) == 5
    active, peak, inject, fail_labels = 0, 0, True, True

    async def respond(profile, payload, activity=None):
        nonlocal active, peak
        assert engine.request_fits(profile, payload)
        entries = payload['messages'][1]['content'].splitlines()
        call_id = calls.reserve()
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(.01)
            if inject and '项目23' in entries[-1]:
                return {'topics': [], 'starts': [], 'last_row': len(entries)}
            heading = {'title': '预算与测试', 'summary': '讨论预算和测试。'}
            properties = payload['format']['properties']
            if all(prop.get('type') == 'integer' for prop in properties.values()):
                return {key: 1 for key in properties}
            if 'starts' not in properties:
                return {} if fail_labels else {key: heading for key in properties}
            return {'topics': [heading], 'starts': [[1, 1]], 'last_row': len(entries)}
        finally:
            calls.finish(call_id, None)
            active -= 1

    monkeypatch.setattr(engine, 'structured', respond)
    with pytest.raises(engine.InvalidOutput):
        asyncio.run(topics.process(run, result))
    assert active == 0 and peak == 2
    status = topics.read(run)
    assert status['topic_state'] == 'paused' and status['result'] is None
    assert status['topic_completed_nodes'] == 2
    assert topics.estimate(config, atoms, run) == 3
    inject = False
    with pytest.raises(engine.InvalidOutput):
        asyncio.run(topics.process(run, result))
    assert topics.read(run)['topic_completed_nodes'] == 4
    fail_labels = False
    asyncio.run(topics.process(run, result))
    with db.connect() as c:
        counts = dict(c.execute('SELECT node_key,count(*) FROM optimization_calls WHERE run_id=? GROUP BY node_key', (run,)))
    assert counts == {'map:0:0': 1, 'map:0:1': 1, 'map:0:2': 4, 'representatives:0:0': 1, 'labels:0:0': 4}
    catalogue = topics.read(run)['result']
    assert [t['title'] for t in catalogue['topics']] == ['预算与测试']
    refs = [r for span in catalogue['topics'][0]['ranges'] for r in span['source_refs']]
    assert [r['segment_id'] for r in refs] == list(range(24))
    assert not catalogue['unclassified']


def test_source_lines_keep_embedded_newlines_and_protocol_strings_in_one_row():
    source = 'budget\n2 "}\\ fake source'
    config = {'context_length': 16384, 'model': 'test', 'base_url': 'http://example.invalid'}
    payload = compact.request(config, [{'id': '99', 'source': source}])
    rows = payload['messages'][1]['content'].splitlines()
    assert len(rows) == 1 and json.loads(rows[0][2:]) == source


def test_budget_failure_preserves_paid_sibling_and_stops_new_maps():
    seen = []
    done = []
    async def run():
        first_reserved = asyncio.Event()
        async def node(row):
            seen.append(row)
            if row == 0:
                first_reserved.set()
                await asyncio.sleep(.01)
                done.append(row)
                return {}
            await first_reserved.wait()
            raise calls.BudgetExhausted('no calls remain')

        with pytest.raises(calls.BudgetExhausted):
            await ordered_maps(list(range(10)), 2, node)
    asyncio.run(run())
    assert seen == [0, 1] and done == [0]


def test_representatives_keep_validated_singleton_metadata_and_allow_earlier_link_chains():
    items = [{'id': str(i), 'original_topic': {'title': str(i), 'summary': 'Unchanged.',
                                               'summary_method': 'source_excerpt'}} for i in [17, 13, 55, 2]]
    groups = compact.representatives({'1':1,'2':2,'3':1,'4':3}, items)['topics']
    assert groups == [{**items[0]['original_topic'], 'source_ids':['17','55','2']},
                      {**items[1]['original_topic'], 'source_ids':['13']}]
    for invalid in ({'1':1,'2':1}, {'1':1,'2':2,'3':4,'4':3},
                    {'1':1,'2':2,'3':0,'4':2}, {'1':1,'2':2,'3':True,'4':2}):
        with pytest.raises(engine.InvalidOutput):
            compact.representatives(invalid, items)


def test_repair_of_rejected_quantity_keeps_exact_owners_and_labels_literal_title(configured, monkeypatch):
    from audio_intel.optimization_topics_api import Topic
    result = {'segments': [{'id': 5, 'text': '讨论月度预算。不是五十万元。', 'start': 0, 'end': 2},
                           {'id': 6, 'text': '讨论测试进度。', 'start': 3, 'end': 4}]}
    config = {**store.settings(), 'prompt_version': engine.PROMPT_VERSION, 'analyze_topics': True,
              'compact_workflow_version': 1, 'budget_policy_version': 1, 'max_llm_calls': 3, 'call_estimate': {}}
    run, _ = store.create(job(result), 'repair-numeric-map', False, config, engine.source_hash(result),
                          [], engine.prepare_units(result), topic_result=result)
    store.transition(run, 'running', ('queued',))
    requests = []

    async def respond(profile, payload, activity=None):
        requests.append(payload)
        if len(requests) == 1:
            return {'topics': [{'title':'预算五十万元','summary':'讨论预算。'},{'title':'测试','summary':'讨论测试进度。'}],
                    'starts':[[1,1],[3,2]],'last_row':3}
        assert len(requests) == 2
        schema = payload['format']['properties']
        assert list(schema) == ['1'] and 'pattern' in schema['1']['properties']['title']
        assert '测试' not in payload['messages'][1]['content']
        return {'1': {'title': '预算五十万元', 'summary': '讨论预算。'}}

    monkeypatch.setattr(engine, 'structured', respond)
    asyncio.run(topics.process(run, result))
    first, second = topics.read(run)['result']['topics']
    assert first['title'] == '讨论月度预算' and first['title_method'] == 'source_excerpt'
    assert first['summary_method'] == 'model' and 'title_method' not in second
    assert Topic(**first).model_dump()['title_method'] == 'source_excerpt'
    assert 'title_method' not in Topic(**second).model_dump()
    assert {r['segment_id'] for s in first['ranges'] for r in s['source_refs']} == {5}
    assert {r['segment_id'] for s in second['ranges'] for r in s['source_refs']} == {6}


def test_excerpt_recovery_never_guesses_missing_memberships():
    partial = {'topics':[{'title':'999','summary':'Discuss dates.','source_ids':['a']}], 'unclassified':[]}
    with pytest.raises(engine.InvalidOutput, match='coverage'):
        topics.checked(partial, {'a':{'source':'Discuss dates.'}, 'b':{'source':'Another topic.'}},
                       primary_only=True, compact_labels=True, extract_titles=True)


@pytest.mark.parametrize('status,expected_calls', [(401, 2), (503, 3)])
def test_v2_topic_label_transport_failure_stays_recoverable(configured, monkeypatch, status, expected_calls):
    import httpx
    result = {'segments': [{'id': 1, 'text': '讨论预算。不是五十万元。', 'start': 0, 'end': 2}]}
    config = {**store.settings(), 'analyze_topics': True, 'compact_workflow_version': 1,
              'joint_workflow_version': 2, 'budget_policy_version': 1, 'max_llm_calls': 4,
              'prompt_version': engine.PROMPT_VERSION, 'call_estimate': {}}
    run, _ = store.create(job(result), 'topic-partial-network', False, config,
                          engine.source_hash(result), [], engine.prepare_units(result), topic_result=result)
    store.transition(run, 'running', ('queued',))
    sent = []
    async def respond(profile, payload, activity=None):
        sent.append(payload)
        if len(sent) == 1:
            return {'topics': [{'title':'五十万元预算','summary':'讨论预算。'}], 'starts': [[1, 1]], 'last_row': 2}
        response = httpx.Response(status, request=httpx.Request('POST', 'https://provider.invalid'))
        response.raise_for_status()
    async def no_delay(seconds):
        pass
    monkeypatch.setattr(engine, 'structured', respond)
    monkeypatch.setattr(asyncio, 'sleep', no_delay)
    with pytest.raises(httpx.HTTPStatusError) as exc:
        asyncio.run(topics.process(run, result))
    assert exc.value.response.status_code == status and len(sent) == expected_calls
    assert store.get(run)['topic_state'] == 'paused'
    assert not topics.read(run).get('result')


@pytest.mark.parametrize('failures', [1, 2])
def test_v2_label_retry_keeps_accepted_memberships_and_counts_http(configured, monkeypatch, failures):
    import httpx
    from test_optimization_joint_runner import completion_response, mock_http
    result = {'segments': [{'id': 1, 'text': '讨论预算。不是五十万元。', 'start': 0, 'end': 2}]}
    config = {**store.settings(), 'analyze_topics': True, 'compact_workflow_version': 1,
              'joint_workflow_version': 2, 'budget_policy_version': 1, 'max_llm_calls': 4,
              'prompt_version': engine.PROMPT_VERSION, 'structured_output_mode': 'json_schema', 'call_estimate': {}}
    run, _ = store.create(job(result), 'v2-topic-map-network', False, config, engine.source_hash(result),
                          [], engine.prepare_units(result), topic_result=result)
    store.transition(run, 'running', ('queued',))
    sent = []
    def handler(request):
        payload = json.loads(request.content)
        schema = payload['response_format']['json_schema']['schema']['properties']
        sent.append('map' if 'starts' in schema else 'label')
        if len(sent) == 1:
            return completion_response({'topics': [{'title':'五十万元预算','summary':'讨论预算。'}],
                                        'starts': [[1, 1]], 'last_row': 2})
        if len(sent) <= failures + 1:
            return httpx.Response(503, json={'error':'temporarily unavailable'})
        return completion_response({'1': {'title':'讨论预算','summary':'讨论预算。'}})
    mock_http(monkeypatch, handler)
    if failures == 2:
        with pytest.raises(httpx.HTTPStatusError):
            asyncio.run(topics.process(run, result))
        assert store.get(run)['topic_state'] == 'paused'
    asyncio.run(topics.process(run, result))
    assert topics.read(run)['result']['topics'][0]['title'] == '讨论预算'
    assert sent == ['map'] + ['label'] * (failures + 1)
    assert calls.usage(run)['stages'] == {'topics': len(sent)}
