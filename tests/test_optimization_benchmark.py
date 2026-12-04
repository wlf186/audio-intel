"""The measurement harness must isolate deployment data and credentials."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import shutil
import sys
import threading

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/benchmark_optimization_packets.py'


def test_benchmark_help_is_portable_and_does_not_access_configuration():
    result = subprocess.run([sys.executable, str(SCRIPT), '--help'], cwd=ROOT,
                            text=True, encoding='utf-8', capture_output=True, timeout=10)
    assert result.returncode == 0
    assert '--configuration-db' in result.stdout
    assert '--integrated' in result.stdout
    assert '--resume' in result.stdout
    assert '--saved-profile' in result.stdout and '--max-calls' in result.stdout
    assert '--cold-start' in result.stdout and '--compact' in result.stdout
    assert '--verify-export' in result.stdout and '--legacy' in result.stdout and '--model' in result.stdout


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux physical-write counters')
@pytest.mark.parametrize('recover', [False, True])
def test_complete_benchmark_has_real_call_count_and_no_persisted_credential(tmp_path, recover):
    stage = tmp_path / 'immutable source'
    stage.mkdir()
    shutil.copytree(ROOT / 'audio_intel', stage / 'audio_intel',
                    ignore=shutil.ignore_patterns('__pycache__'))
    subprocess.run(['git', 'init', '-q'], cwd=stage, check=True)
    subprocess.run(['git', 'add', 'audio_intel'], cwd=stage, check=True)
    subprocess.run(['git', '-c', 'user.name=Benchmark Fixture',
                    '-c', 'user.email=fixture@example.test', 'commit', '-qm',
                    'test: stage immutable benchmark source'], cwd=stage, check=True)
    key = 'synthetic-memory-only-benchmark-secret'
    requests = []
    probes = []
    resident = []
    available = threading.Event()
    if not recover:
        available.set()
    class Provider(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == '/api/ps'
            assert self.headers['Authorization'] == 'Bearer ' + key
            probes.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({'models': resident}).encode())
        def do_POST(self):
            assert self.headers['Authorization'] == 'Bearer ' + key
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            data = json.loads(body['messages'][-1]['content'])
            requests.append(data)
            if not available.is_set():
                self.send_response(503)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(b'{"error":"Temporary outage"}')
                return
            values = {}
            for row in data:
                result = {}
                for part in row.get('稿件', []):
                    if isinstance(part, dict):
                        for field, text in part.items():
                            result['成稿' + field[0]] = text
                if '去赘底稿' in row:
                    result['采用底稿'] = False
                if 's' in row['fields']:
                    result['s'] = '预算还没批准。'
                if 't' in row['fields']:
                    result['t'] = '预算审批'
                values[row['id']] = result
            content = json.dumps(values, ensure_ascii=False)
            payload = json.dumps({'choices': [{'message': {'content': content},
                                                'finish_reason': 'stop'}]}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        def log_message(self, *_):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    source = '嗯，那个预算四千元，但还没批准。你明天问一下，好吗？'
    case = tmp_path / 'case.json'
    case.write_text(json.dumps({'request': {}, 'result': {'language': 'Chinese',
        'duration': 4, 'speakers': [], 'segments': [{'id': 0, 'speaker': 's1',
        'start': 0, 'end': 4, 'text': source}]}}, ensure_ascii=False), encoding='utf-8')
    config = {'protocol': 'openai_chat_completions', 'base_url': f'http://127.0.0.1:{server.server_port}/v1',
              'model': 'qwen3.5:9b', 'use_proxy': False, 'context_length': 32768,
              'prompt_version': 7, 'extra_body': {}, '_api_key': key}
    try:
        command = [sys.executable, str(SCRIPT), '--case', str(case),
            '--trial', 'isolated-smoke', '--saved-profile', '--configuration-stdin', '--verify-export',
            '--output-root', str(tmp_path / 'outputs')]
        config.update(enabled=True, packet_presence_penalty=0, structured_output_mode='json_schema')
        if not recover:
            command.extend(['--cold-start', '--max-calls', '45'])
            config.update(enabled=True, packet_presence_penalty=0, structured_output_mode='json_schema',
                          extra_body={'max_tokens': 3000}, model_digest='fixture-digest')
            resident.append({'name': 'alias', 'digest': 'fixture-digest'})
            warm_command = [arg if arg != 'isolated-smoke' else 'already-loaded' for arg in command]
            warm = subprocess.run(warm_command, cwd=stage, input=json.dumps(config), text=True,
                                  encoding='utf-8', capture_output=True, timeout=30)
            warm_receipt = json.loads((tmp_path / 'outputs/measurements/already-loaded.json').read_text(encoding='utf-8'))
            assert warm.returncode == 1 and not requests
            assert warm_receipt['status'] == 'measurement_error' and 'already resident' in warm_receipt['error']
            assert warm_receipt['provider_residency']['digest'] == 'fixture-digest'
            resident.clear()
        result = subprocess.run(command, cwd=stage,
            input=json.dumps(config), text=True, encoding='utf-8', capture_output=True, timeout=30)
        initial = tmp_path / 'outputs/measurements/isolated-smoke.json'
        original = initial.read_bytes()
        if recover:
            assert result.returncode == 1, result.stdout + result.stderr
            interrupted = json.loads(original)
            assert interrupted['status'] == 'paused' and interrupted['usage']['calls_used'] == 3
            denied = subprocess.run([*command, '--resume', '--max-calls', '3'], cwd=stage,
                input=json.dumps(config), text=True, encoding='utf-8', capture_output=True, timeout=30)
            denied_file = initial.with_name('isolated-smoke.resume-1.json')
            paused = json.loads(denied_file.read_text(encoding='utf-8'))
            assert denied.returncode == 1 and paused['status'] == 'paused'
            assert paused['calls_in_phase'] == 0 and paused['usage']['calls_used'] == len(requests) == 3
            assert paused['resume_http_status'] == 409
            assert paused['resume_error']['code'] == 'optimization_budget_insufficient'
            assert paused['resume_error']['estimate']['minimum_limit'] > 3
            available.set()
            result = subprocess.run([*command, '--resume'], cwd=stage,
                input=json.dumps(config), text=True, encoding='utf-8', capture_output=True, timeout=30)
            assert result.returncode == 0, result.stdout + result.stderr
            assert initial.read_bytes() == original
            phase_file = initial.with_name('isolated-smoke.resume-2.json')
            phase = json.loads(phase_file.read_text(encoding='utf-8'))
            aggregate = json.loads(initial.with_name('isolated-smoke.aggregate.json').read_text(encoding='utf-8'))
            assert phase['calls_in_phase'] == 1 and phase['usage']['calls_used'] == 4
            for metric in ('storage_write_bytes', 'seconds'):
                assert aggregate[metric] == interrupted[metric] + paused[metric] + phase[metric]
            assert aggregate['phases'] == [initial.name, denied_file.name, phase_file.name]
        else:
            assert result.returncode == 0, result.stdout + result.stderr
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
    report = aggregate if recover else json.loads(original)
    assert report['status'] == 'succeeded'
    assert report['usage']['calls_used'] == len(requests) == (4 if recover else 1)
    assert report['result']['run_id'] == report['usage']['run_id']
    assert 0 < report['publish_phase_seconds'] <= report['seconds']
    assert report['publish_seconds'] >= report['publish_phase_seconds']
    assert report['export_ready_seconds'] >= report['publish_seconds']
    assert report['html_export']['directory_links'] > 0 and report['html_export']['bytes'] > 1000
    if not recover:
        assert probes == ['/api/ps'] * 2 and report['model_observed_unloaded']
        assert report['provider_residency']['state'] == 'unloaded'
        assert report['saved_profile'] and report['max_output_tokens'] == 3000
        assert report['usage']['max_llm_calls'] == 45
    assert report['html_export']['verified_paragraphs'] == len(report['result']['paragraphs'])
    assert report['joint_workflow_version'] == 2
    assert report['storage_write_bytes'] > 0
    assert report['quality_assessment'] == 'unassessed'
    assert len(report['source_hashes']) > 10 and len(report['benchmark_sha256']) == 64
    for file in (tmp_path / 'outputs').rglob('*'):
        if file.is_file():
            assert key.encode() not in file.read_bytes(), file
