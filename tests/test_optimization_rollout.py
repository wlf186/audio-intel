import asyncio
import json
from dataclasses import replace
from pathlib import Path
import sqlite3

import pytest
from fastapi.testclient import TestClient

from audio_intel import api, db, optimization_api as routes, optimization_budget as budget
from audio_intel import optimization_engine as engine, optimization_provider as provider
from audio_intel import optimization_rollout as rollout, optimization_store as store, transcript_docx
from test_optimization import PROFILE, job, url, wait
from test_optimization_joint_runner import window_response
from test_voiceprint_groups_exports import local


REVISION = 'a' * 40


@pytest.fixture
def monitored(local, monkeypatch):
    config = replace(local, log_dir=local.data_dir.parent / 'rollout-logs')
    monkeypatch.setattr(db, 'settings', config)
    return config


def test_rollout_opt_in_scope_and_cohort_limit(monitored, monkeypatch):
    assert not rollout.report()['active'] and not rollout.ledger().exists()
    config = dict(joint_workflow_version=2, rewrite_mode='polish')
    rollout.admitted('before', 'j', config, db.utcnow())
    assert not rollout.ledger().exists()
    rollout.start(REVISION)
    rollout.start(REVISION)
    with pytest.raises(ValueError, match='different deployment'):
        rollout.start('b' * 40)
    rollout.admitted('old', 'j', {**config, 'joint_workflow_version': 1}, db.utcnow())
    for i in range(24):
        # Idempotent replays and resumes must not occupy another cohort slot.
        for _ in range(2):
            rollout.admitted(str(i), 'j', config, db.utcnow())
    report = rollout.report()
    assert {r['run_id'] for r in report['runs']} == {str(i) for i in range(20)}
    assert report['awaiting_submission'] == 0
    with monkeypatch.context() as other:
        other.setattr(db, 'settings', replace(monitored, data_dir=monitored.data_dir.parent / 'isolated'))
        rollout.outcome('0', 'failed')
        assert rollout.report()['reason'] == 'different_database'
    assert rollout.report()['unexpected_pause_or_failure_runs'] == 0


def test_real_state_transitions_and_export_receipts_survive_restart(monitored, monkeypatch):
    rollout.start(REVISION, chapters=True)
    profile = {**PROFILE, 'structured_output_mode': 'json_schema', 'max_output_tokens': 4096}
    store.save_settings(profile)
    recording = {'segments': [{'id': 0, 'speaker': 'A', 'start': 0, 'end': 1, 'text': '课程材料尚未确认，等待通知后再安排讨论。'}]}
    job_id = job(recording)
    config, terms, units = routes.new_run_plan(profile, db.get_job(job_id), 'polish', False, 12)
    run_id, _ = store.create(job_id, 'rollout-observation', False, config, engine.source_hash(recording), terms, units)
    manager = routes.Manager(monitored)
    asyncio.run(manager.stop(job_id))
    manager.recover()
    store.resume(run_id)
    assert store.transition(run_id, 'running', ('queued',))
    budget.pause(run_id)
    store.resume(run_id)
    assert store.transition(run_id, 'running', ('queued',))
    # Simulate abrupt service loss. Recovery marks the running optimization
    # involuntarily paused; a second restart must not count the pause twice.
    manager.recover()
    manager.recover()
    store.resume(run_id)

    async def completion(client, body, activity=None):
        rows = json.loads(body['messages'][-1]['content'])
        return json.dumps({key: dict(title='课程材料',text=text) for key,text in rows['chapters'].items()})

    monkeypatch.setattr(provider, 'completion', completion)
    with TestClient(api.create_app()) as client:
        assert wait(client, job_id, lambda s: bool(s['published']))['published']['id'] == run_id
        endpoint = f'/api/v1/jobs/{job_id}/transcript-export'
        policy = {'format': 'docx', 'text_version': 'optimized', 'optimization_id': run_id}
        with monkeypatch.context() as busy:
            def unavailable(*args, **kwargs):
                raise RuntimeError('Busy')
            busy.setattr(transcript_docx, 'download', unavailable)
            assert client.post(endpoint, json=policy).status_code == 429
        assert client.post(endpoint, json=policy).status_code == 200
    row, = rollout.report(chapters=True)['runs']
    assert (row['first_outcome'], row['last_outcome']) == ('user_paused', 'published')
    assert (row['requested_pauses'], row['unexpected_pauses'], row['resumes']) == (1, 2, 3)
    assert row['first_export'] == row['export_error'] == 429
    assert row['published'] == row['exported'] == row['export_recovered'] == 1
    report = rollout.report(chapters=True)
    assert report['first_submission_published'] == report['first_submission_unexpected_pause_or_failure'] == 0
    assert report['first_submission_user_paused'] == report['first_export_errors'] == 1


@pytest.mark.parametrize('failure', ['directory_permission', 'ledger_connect'])
def test_monitoring_io_failure_preserves_submit_and_export(monitored, monkeypatch, failure):
    rollout.start(REVISION, chapters=True)
    path = rollout.ledger(chapters=True)
    if failure == 'directory_permission':
        original_is_file = Path.is_file
        def is_file(candidate):
            if candidate == path:
                raise PermissionError('Log directory is unavailable')
            return original_is_file(candidate)
        monkeypatch.setattr(Path, 'is_file', is_file)
    else:
        original_connect = sqlite3.connect
        def connect(database, *args, **kwargs):
            if str(database).startswith(path.resolve().as_uri()):
                raise sqlite3.OperationalError('Cannot open the observation ledger')
            return original_connect(database, *args, **kwargs)
        monkeypatch.setattr(sqlite3, 'connect', connect)
    async def completion(client, body, activity=None):
        rows = json.loads(body['messages'][-1]['content'])
        return json.dumps({key: dict(title='课程材料',text=text) for key,text in rows['chapters'].items()})
    monkeypatch.setattr(provider, 'completion', completion)
    store.save_settings({**PROFILE, 'structured_output_mode': 'json_schema', 'max_output_tokens': 4096})
    job_id = job({'segments': [{'id': 0, 'speaker': 'A', 'start': 0, 'end': 1, 'text': '课程材料尚未确认，等待通知后再安排讨论。'}]})
    with TestClient(api.create_app()) as client:
        accepted = client.post(url(job_id), json={'rewrite_mode': 'polish'}, headers={'Idempotency-Key': 'io-failure'})
        assert accepted.status_code == 202, accepted.text
        published = wait(client, job_id, lambda s: bool(s['published']))['published']
        endpoint = f'/api/v1/jobs/{job_id}/transcript-export'
        policy = {'format': 'docx', 'text_version': 'optimized', 'optimization_id': published['id']}
        assert client.post(endpoint, json=policy).status_code == 200
        def busy(*args, **kwargs):
            raise RuntimeError('Busy')
        monkeypatch.setattr(transcript_docx, 'download', busy)
        assert client.post(endpoint, json=policy).status_code == 429
