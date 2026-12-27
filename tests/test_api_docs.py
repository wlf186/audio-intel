from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import ast
import re
import subprocess
import sys

import pytest

from fastapi.testclient import TestClient

import audio_intel.api as api_module
import audio_intel.db as db_module
from audio_intel.config import settings


HTTP_METHODS = {"get", "head", "post", "patch", "put", "delete"}


def docs_settings(tmp_path):
    frontend = tmp_path / "frontend"
    assets = frontend / "docs-assets"
    assets.mkdir(parents=True)
    (assets / "swagger-ui.css").write_text("/* local swagger css */", encoding="utf-8")
    (assets / "swagger-ui-bundle.js").write_text("window.SwaggerUIBundle=()=>({})", encoding="utf-8")
    (frontend / "sandevistan-audio.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg"/>', encoding="utf-8",
    )
    return replace(
        settings, data_dir=tmp_path / "data", temp_dir=tmp_path / "tmp",
        frontend_dir=frontend, enabled_services=frozenset({"asr", "tts"}),
    )


def test_openapi_examples_support_const_literals():
    from audio_intel.api_docs import _example_for_schema
    for literal in ('no_substantive_content', 0, False, None):
        assert _example_for_schema({'const': literal}, {}) == literal
    assert _example_for_schema({'anyOf': [{'type': 'string', 'const': 'no_substantive_content'}, {'type': 'null'}]}, {}) == 'no_substantive_content'


def test_asr_resource_failure_is_documented_without_submission_shape_change(tmp_path, monkeypatch):
    local = docs_settings(tmp_path)
    monkeypatch.setattr(api_module, 'settings', local)
    monkeypatch.setattr(db_module, 'settings', local)
    schema = api_module.create_app().openapi()
    assert 'AsrResourceLimitError' in schema['info']['description']
    assert 'before decoding' in schema['info']['description']
    assert 'AUDIO_INTEL_ASR_MEMORY_BUDGET_BYTES' in schema['info']['description']
    assert 'Original inputs are retained' in schema['info']['description']
    assert 'AUDIO_INTEL_ASR_AUDIO_CACHE_MAX_BYTES' in schema['info']['description']
    assert 'AUDIO_INTEL_ASR_CHUNK_INPUT' in schema['info']['description']
    for item in schema['components']['schemas'].values():
        assert not {'chunk_input', 'audio_source', 'start_sample', 'end_sample',
                    'cpu_memory_estimate_mib'} & item.get('properties', {}).keys()
    assert 'audio_cache_max_bytes' not in schema['components']['schemas']['VideoJobRequest']['properties']
    assert 'memory_budget' not in schema['components']['schemas']['VideoJobRequest']['properties']


def test_optimization_openapi_examples_validate_and_describe_v2(tmp_path, monkeypatch):
    from audio_intel import optimization_api as optimization
    from audio_intel.api_models import AsrCapability, CapabilitiesResponse
    local = docs_settings(tmp_path)
    monkeypatch.setattr(api_module, 'settings', local)
    monkeypatch.setattr(db_module, 'settings', local)
    schema = api_module.create_app().openapi()
    models = {name: getattr(optimization, name) for name in (
        'SummaryCounts', 'SummaryStatus', 'GroupSummary', 'SceneSummary', 'SummariesResponse',
        'OptimizationSummary', 'OptimizationStatus', 'OptimizedResult', 'ReviewDetails')}
    models.update(AsrCapability=AsrCapability, CapabilitiesResponse=CapabilitiesResponse)
    for name, model in models.items():
        definition = schema['components']['schemas'][name]
        model.model_validate(definition['example'])
        if name in ('SummaryCounts', 'GroupSummary', 'SceneSummary'):
            for field, prop in definition['properties'].items():
                if field in ('state', 'error'):
                    continue
                assert 'field; see the owning operation' not in prop['description'], (name, field)
                assert ' / ' in prop['description']
    for methods in schema['paths'].values():
        for method, operation in methods.items():
            if method not in HTTP_METHODS:
                continue
            for code, response in operation.get('responses', {}).items():
                media = response.get('content', {}).get('application/json', {})
                name = media.get('schema', {}).get('$ref', '').rsplit('/', 1)[-1]
                if str(code).startswith('2') and name in models:
                    models[name].model_validate(media['example'])
    root = '/api/v1/jobs/{job_id}/transcript-optimization'
    details_schema = schema['components']['schemas']['ReviewDetails']
    assert set(details_schema['properties']['method']['anyOf'][0]['enum']) == {'independent_model', 'local_check', 'source_restored'}
    recorded = optimization.ReviewDetails.model_validate(details_schema['example']).model_dump()
    assert recorded['method'] == 'source_restored' and recorded['restored_spans'][0]['start'] == 0
    legacy = optimization.ReviewDetails(stage='review').model_dump()
    assert not {'method', 'independent_model', 'independent_verdict', 'candidate_outcome', 'restored_spans', 'restoration_reason', 'restored_elapsed_ms'} & legacy.keys()
    def example(suffix='', method='get', code='200'):
        return schema['paths'][root + suffix][method]['responses'][code]['content']['application/json']['example']
    ready = example()
    assert ready['published']['state'] == 'succeeded' and ready['published']['phase'] == 'complete'
    assert ready['candidate'] is None
    queued = example(method='post', code='202')
    assert queued['published'] is None and queued['candidate']['state'] == 'queued'
    assert not queued['candidate']['published'] and queued['candidate']['progress'] == 0
    assert example('/pause', 'post')['candidate']['state'] == 'paused'
    assert example('/resume', 'post')['candidate']['state'] == 'queued'
    assert example('/summaries/retry', 'post', '202')['published']['summary_status']['state'] == 'queued'
    assert example('/summaries/pause', 'post')['published']['summary_status']['state'] == 'paused'
    result, insights = example('/result'), example('/summaries')
    assert result['run_id'] == insights['run_id'] == ready['published']['id']
    assert result['summary_status'] == insights['summary_status'] == ready['published']['summary_status']
    assert result['prompt_version'] == 7 and insights['summary_status']['version'] == 2
    for kind, items in [('group', insights['groups']), ('scene', insights['scenes'])]:
        count = insights['summary_status']['counts'][kind]
        assert count['total'] == len(items)
        assert count['processed'] == count['ready'] + count['skipped'] + count['failed']
        assert count['fallback_ready'] == count['keyword_ready'] + count['extractive_ready']
        assert count['ready'] == sum(count[key] for key in ('model_ready', 'repaired_ready', 'keyword_ready', 'extractive_ready'))
        for item in items.values():
            method = item['generation_method']
            assert item['quality_notice'] == {'model_keywords': 'keywords', 'source_excerpt': 'source_excerpt'}.get(method)
            assert (item['skip_reason'] == 'no_substantive_content') == (item['state'] == 'not_applicable')
            if method in ('model_keywords', 'source_excerpt'):
                assert item['state'] == 'ready'
    assert {item['generation_method'] for item in insights['groups'].values()} == {'model', 'model_repair', 'model_keywords', 'source_excerpt', None}
    for paragraph in result['paragraphs']:
        assert paragraph['group_summary'] == insights['groups'][str(paragraph['ordinal'])]
    for scene in result['scenes']:
        assert scene['title_summary'] == insights['scenes'][scene['id']]
    capability = schema['paths']['/api/v1/capabilities']['get']['responses']['200']['content']['application/json']['example']
    assert capability['asr']['transcript_optimization']['summaries']['version'] == 2
    assert capability['asr']['transcript_optimization']['summaries']['automatic_fallback']


def test_openapi_documents_current_manuscript_and_document_recovery(tmp_path, monkeypatch):
    from audio_intel.optimization_followup import AutoGuideOptions
    from audio_intel.transcript_export import TranscriptExportRequest
    from audio_intel.transcript_guide import Generate, Resume
    from audio_intel.video_api import VideoJobRequest

    local = docs_settings(tmp_path)
    monkeypatch.setattr(api_module, 'settings', local)
    monkeypatch.setattr(db_module, 'settings', local)
    schema = api_module.create_app().openapi()
    description = schema['info']['description']
    settings_path = '/api/v1/settings/transcript-optimization'
    jobs_path = '/api/v1/jobs/{job_id}'
    assert 'reading_plan_version=3' in description
    assert 'hard_limit' in description
    assert 'quality=compact' in description
    assert 'missing_chunks' in description
    assert 'get' in schema['paths'][settings_path + '/profiles']
    assert 'put' in schema['paths'][settings_path + '/profiles/{profile_id}/default']
    assert 'delete' in schema['paths'][settings_path + '/profiles/{profile_id}']
    models = schema['components']['schemas']
    assert 'profile_id' in models['EstimateRequest']['properties']
    assert 'hard_limit' in models['CallEstimate']['properties']
    assert {'chapters', 'topics'} <= models['OptimizedResult']['properties'].keys()
    summary = schema['paths'][jobs_path + '/document/section-summary']['get']
    assert summary['operationId'] == 'getDocumentSectionSummary'
    assert {param['name'] for param in summary['parameters']} == {'job_id', 'section_id'}
    section_audio = schema['paths'][jobs_path + '/document/sections/{section_id}/audio']['get']
    assert '206' in section_audio['responses']
    assert '转写导读 / Transcript guide' in description and 'retained EPUB and PDF illustrations' in description
    paths = schema['paths']
    guide_path = jobs_path + '/transcript-guide'

    def request_example(path, name, media='application/json'):
        return paths[path]['post']['requestBody']['content'][media]['examples'][name]['value']

    audio_options = request_example('/api/v1/asr/jobs', 'guide_after', 'multipart/form-data')
    video_options = request_example('/api/v1/asr/video-jobs', 'guide_after')
    assert AutoGuideOptions.model_validate_json(audio_options['guide_after_transcription']) == (
        VideoJobRequest.model_validate(video_options).guide_after_transcription
    )
    assert Generate.model_validate(request_example(guide_path, 'default_model')).max_llm_calls == 12
    assert Generate.model_validate(request_example(guide_path + '/estimate', 'default_model')).profile_id is None
    assert Resume.model_validate(request_example(guide_path + '/resume', 'raise_limit')).max_llm_calls == 16
    assert TranscriptExportRequest.model_validate(
        request_example(jobs_path + '/transcript-export', 'guide_overview')
    ).guide_view == 'overview'
    for path in (guide_path, guide_path + '/resume'):
        operation = paths[path]['post']
        assert {'200', '202', '409', '429'} <= operation['responses'].keys()
        assert any(p['name'].lower() == 'idempotency-key' and p['required'] for p in operation['parameters'])


def test_swagger_is_fully_local_and_protected_by_csp(tmp_path, monkeypatch) -> None:
    local = docs_settings(tmp_path)
    monkeypatch.setattr(api_module, "settings", local)
    monkeypatch.setattr(db_module, "settings", local)

    with TestClient(api_module.create_app()) as client:
        response = client.get("/docs")
        assert response.status_code == 200
        assert 'src="/docs-assets/swagger-ui-bundle.js"' in response.text
        assert 'href="/docs-assets/swagger-ui.css"' in response.text
        assert 'href="/sandevistan-audio.svg"' in response.text
        assert "cdn.jsdelivr.net" not in response.text
        assert "validator.swagger.io" not in response.text
        assert '"validatorUrl": null' in response.text
        assert "connect-src 'self'" in response.headers["content-security-policy"]
        assert '"docExpansion": "none"' in response.text
        assert client.get("/docs-assets/swagger-ui.css").text == "/* local swagger css */"
        assert "SwaggerUIBundle" in client.get("/docs-assets/swagger-ui-bundle.js").text


def test_docs_fail_locally_without_assets_and_never_fall_back(tmp_path, monkeypatch) -> None:
    local = replace(
        settings, data_dir=tmp_path / "data", temp_dir=tmp_path / "tmp",
        frontend_dir=tmp_path / "missing-frontend",
    )
    monkeypatch.setattr(api_module, "settings", local)
    monkeypatch.setattr(db_module, "settings", local)

    with TestClient(api_module.create_app()) as client:
        response = client.get("/docs")
        assert response.status_code == 503
        assert "setup api" in response.text
        assert "http://" not in response.text and "https://" not in response.text


def test_openapi_is_complete_bilingual_and_sdk_ready(tmp_path, monkeypatch) -> None:
    local = docs_settings(tmp_path)
    monkeypatch.setattr(api_module, "settings", local)
    monkeypatch.setattr(db_module, "settings", local)
    schema = api_module.create_app().openapi()

    assert schema["info"]["version"] == api_module.__version__

    operations = [
        operation
        for methods in schema["paths"].values()
        for method, operation in methods.items()
        if method in HTTP_METHODS
    ]
    assert len(operations) == 138
    assert len({operation["operationId"] for operation in operations}) == len(operations)
    assert all(operation.get("tags") for operation in operations)
    assert all("**English:**" in operation.get("description", "") for operation in operations)
    assert "本项目是独立、非官方、以非商业方式维护的开源项目" in schema["info"]["description"]
    assert "has not been authorized, sponsored, approved, or endorsed" in schema["info"]["description"]
    assert "/api/v1/capabilities.asr" not in schema["info"]["description"]
    assert "/api/v1/jobs/{id}" not in schema["info"]["description"]
    assert "/api/v1/jobs/{job_id}/events" in schema["info"]["description"]
    assert "默认 full 部署中使用 `compute_device=gpu`，CPU-only 部署则默认 `cpu`" in schema["info"]["description"]
    assert "default to `compute_device=gpu` in the recommended full deployment" in schema["info"]["description"]
    assert "to `cpu` in a CPU-only deployment" in schema["info"]["description"]
    assert "Read `deployment` and model-scoped device capabilities" in schema["info"]["description"]
    browser_example = schema["info"]["description"].split(
        "同源浏览器 fetch：HttpOnly 会话", 1,
    )[1].split("</details>", 1)[0]
    assert "cryptoApi.getRandomValues(new Uint8Array(16))" in browser_example
    assert "headers: {'Idempotency-Key': createIdempotencyKey()}" in browser_example
    assert schema["servers"] == [{"url": "/", "description": "当前本地服务 / Current local service"}]
    assert schema["components"]["securitySchemes"] == {
        "BearerAuth": {
            "type": "http",
            "description": "配置 AUDIO_INTEL_API_KEY 后输入密钥本身；客户端发送 Bearer token。 / Enter the API key itself when configured.",
            "scheme": "bearer",
        },
        "SessionCookie": {
            "type": "apiKey",
            "description": "由 /api/v1/auth/session 创建的同源 HttpOnly 浏览器会话。 / Same-origin HttpOnly browser session.",
            "in": "cookie", "name": "audio_intel_session",
        },
    }
    protected = schema["paths"]["/api/v1/jobs/{job_id}"]["get"]
    assert protected["security"] == [{"BearerAuth": []}, {"SessionCookie": []}]
    assert not any(parameter["name"].lower() == "authorization" for parameter in protected.get("parameters", []))
    assert schema["components"]["schemas"]["JobState"]["enum"] == [
        "queued", "running", "succeeded", "failed", "cancelled",
    ]
    progress = schema["components"]["schemas"]["JobResponse"]["properties"]["progress"]
    assert progress["minimum"] == 0 and progress["maximum"] == 1
    assert "best-effort" in progress["description"]
    progress_detail = schema["components"]["schemas"]["JobProgressDetail"]["properties"]
    assert progress_detail["basis"]["$ref"].endswith("/ProgressBasis")
    assert progress_detail["activity"]["anyOf"][0]["$ref"].endswith("/JobProgressActivity")
    activity = schema["components"]["schemas"]["JobProgressActivity"]["properties"]
    assert {"sequence", "current", "total", "unit", "basis", "updated_at"} <= set(activity)
    assert "start/end boundaries only" in schema["info"]["description"]
    acceleration = schema["components"]["schemas"]["AccelerationResponse"]["properties"]
    assert {
        "requested", "active", "device", "target_batch_size", "stage_target_batch_sizes",
        "stage_batch_sizes", "batch_penalty_steps", "gpu_memory_total_mib", "physical_cores",
        "available_memory_bytes", "oom_fallbacks",
    } == set(acceleration)
    assert "total GPU memory" in acceleration["gpu_memory_total_mib"]["description"]
    assert "conservative batch-tier reductions" in acceleration["batch_penalty_steps"]["description"]
    assert "EventSnapshot" in schema["components"]["schemas"]
    assert "EventUpdate" in schema["components"]["schemas"]
    assert "JobSummaryResponse" in schema["components"]["schemas"]
    assert "EventJobResponse" in schema["components"]["schemas"]
    assert "AdmissionProblemDetail" in schema["components"]["schemas"]
    assert "OpenAIVerboseTranscription" in schema["components"]["schemas"]
    assert "text/event-stream" in schema["paths"]["/api/v1/events"]["get"]["responses"]["200"]["content"]
    global_events = schema["paths"]["/api/v1/events"]["get"]
    assert "initial `snapshot`" in global_events["description"]
    assert "`update` events only for semantic changes" in global_events["description"]
    global_stream = global_events["responses"]["200"]
    assert global_stream["x-event-data-schemas"]["update"]["$ref"].endswith("/EventUpdate")
    job_events = schema["paths"]["/api/v1/jobs/{job_id}/events"]["get"]["responses"]["200"]
    assert "text/event-stream" in job_events["content"]
    assert job_events["x-event-data-schema"]["$ref"].endswith("/EventJobResponse")
    assert "audio/wav" in schema["paths"]["/v1/audio/speech"]["post"]["responses"]["200"]["content"]
    speech_description = schema["paths"]["/v1/audio/speech"]["post"]["description"]
    assert all(value in speech_description for value in ("0.6B", "1.7B", "instructions", "VoiceDesign"))
    assert "/api/v1/tts/clone-references" in schema["paths"]
    speech_schema = schema["components"]["schemas"]["OpenAISpeechRequest"]["properties"]
    assert speech_schema["language"]["default"] == "Auto"
    assert "default" not in speech_schema["compute_device"]
    assert "deployment default" in speech_schema["compute_device"]["description"]
    assert speech_schema["accelerate_single_task"]["default"] is True
    assert speech_schema["instructions"]["maxLength"] == 1000
    assert "1.7B preset" in speech_schema["instructions"]["description"]
    controls_schema = schema["components"]["schemas"]["TtsControlCapability"]["properties"]
    assert set(controls_schema) == {
        "instruction_voice_modes", "instruction_required_voice_modes", "max_instruction_chars",
        "speaking_rate_parameter", "pitch_parameter", "sampling_parameters", "reference_range",
    }
    expected_controls = {
        "instruction_voice_modes": [],
        "instruction_required_voice_modes": [],
        "max_instruction_chars": 1000,
        "speaking_rate_parameter": False,
        "pitch_parameter": False,
        "sampling_parameters": False,
        "reference_range": {"voice_modes": ["voiceprint"], "min_seconds": 3, "max_seconds": 30, "default_max_seconds": 15},
    }
    assert schema["components"]["schemas"]["TtsControlCapability"]["example"] == expected_controls
    assert schema["components"]["schemas"]["TtsCapability"]["example"]["controls"] == expected_controls
    assert schema["components"]["schemas"]["CapabilitiesResponse"]["example"]["tts"]["controls"] == expected_controls
    tts_body_ref = schema["paths"]["/api/v1/tts/jobs"]["post"]["requestBody"]["content"]["multipart/form-data"]["schema"]["$ref"]
    tts_body = schema["components"]["schemas"][tts_body_ref.rsplit("/", 1)[-1]]
    assert tts_body["properties"]["instruct"]["maxLength"] == 1000
    assert "voice_design" in tts_body["properties"]["instruct"]["description"]
    for path in ("/api/v1/tts/jobs", "/v1/audio/speech"):
        unsupported = schema["paths"][path]["post"]["responses"]["422"]["content"]["application/problem+json"]["examples"]["unsupported_instruction"]["value"]
        assert unsupported["status"] == 422
        assert unsupported["code"] == "unsupported_tts_control"
        assert "model and voice mode" in unsupported["detail"]
        service_examples = schema["paths"][path]["post"]["responses"]["503"]["content"]["application/problem+json"]["examples"]
        assert set(service_examples) == {"tts_model_unavailable", "gpu_unavailable", "gpu_runtime_not_installed", "insufficient_gpu_memory"}
    assert schema["components"]["schemas"]["AsrCapability"]["properties"]["default_language"]["type"] == "string"
    asr_capability = schema["components"]["schemas"]["AsrCapability"]["properties"]
    assert {"default_model", "models", "hotword_library"} <= set(asr_capability)
    tts_capability = schema["components"]["schemas"]["TtsCapability"]["properties"]
    assert {"default_model", "model_capabilities", "controls", "sequence_jobs"} <= set(tts_capability)
    assert "Physical checkpoint names retained for compatibility" in tts_capability["models"]["description"]
    assert "Compatibility union" in tts_capability["voice_modes"]["description"]
    assert "default 0.6B model" in tts_capability["compute_devices"]["description"]
    assert "model_capabilities[].controls" in tts_capability["controls"]["description"]
    assert {"voice_modes", "compute_devices", "controls", "checkpoints"} <= set(
        schema["components"]["schemas"]["TtsModelCapability"]["properties"]
    )
    compute_capability = schema["components"]["schemas"]["ComputeCapability"]["properties"]
    assert {"minimum_memory_mib", "total_memory_mib", "unavailable_reason_code"} <= set(compute_capability)
    assert "total GPU memory" in compute_capability["minimum_memory_mib"]["description"]
    hotword_capability = schema["components"]["schemas"]["HotwordLibraryCapability"]["properties"]
    assert set(hotword_capability) == {
        "supported", "max_lists", "max_terms_per_list", "max_selected_lists",
        "max_selected_terms", "max_prompt_chars", "max_name_chars", "max_term_chars",
    }
    assert "scenario hotword library" in asr_capability["hotword_library"]["description"]
    hotword_list = schema["components"]["schemas"]["HotwordListResponse"]["properties"]
    assert hotword_list["kind"]["$ref"].endswith("/HotwordListKind")
    assert "first-occurrence order" in hotword_list["terms"]["description"]
    assert "Number of terms" in hotword_list["term_count"]["description"]
    voiceprint_person = schema["components"]["schemas"]["VoiceprintPersonResponse"]["properties"]
    assert {"note", "include_in_hotword_library"} <= set(voiceprint_person)
    voiceprint_match = schema["components"]["schemas"]["VoiceprintMatch"]["properties"]
    assert "note" in voiceprint_match
    result_properties = schema["components"]["schemas"]["JobResultResponse"]["properties"]
    assert {"model", "model_name", "model_revision", "hotword_context"} <= set(result_properties)
    hotword_context = schema["components"]["schemas"]["HotwordContextResponse"]["properties"]
    assert set(hotword_context) == {"enabled", "list_ids", "list_names", "term_count"}
    result_examples = schema["paths"]["/api/v1/jobs/{job_id}/result"]["get"]["responses"]["200"]["content"]["application/json"]["examples"]
    assert result_examples["asr"]["value"]["hotword_context"]["enabled"] is True
    assert "qwen3-asr-1.7b" == result_examples["asr"]["value"]["model"]
    assert result_examples["tts"]["value"]["precision"] == "BF16"
    capabilities_example = schema["paths"]["/api/v1/capabilities"]["get"]["responses"]["200"]["content"]["application/json"]["example"]
    assert [item["id"] for item in capabilities_example["asr"]["models"]] == [
        "qwen3-asr-0.6b", "qwen3-asr-1.7b",
    ]
    assert [item["id"] for item in capabilities_example["tts"]["model_capabilities"]] == [
        "qwen3-tts-0.6b", "qwen3-tts-1.7b",
    ]
    large_tts = capabilities_example["tts"]["model_capabilities"][1]
    assert large_tts["controls"]["instruction_voice_modes"] == ["preset", "voice_design"]
    assert next(device for device in large_tts["compute_devices"] if device["id"] == "gpu")["minimum_memory_mib"] == 7936
    assert capabilities_example["tts"]["sequence_jobs"] == {
        "supported": True, "contract_version": 1,
        "endpoint": "/api/v1/tts/sequence-jobs",
        "voice_modes": ["preset", "voiceprint"],
        "artifact_mode": "per_item", "format": "wav",
        "max_items": 100, "max_total_chars": 10000,
    }
    for path in (
        "/api/v1/asr/jobs",
        "/api/v1/tts/clone-references",
        "/api/v1/tts/jobs",
        "/api/v1/tts/sequence-jobs",
        "/api/v1/voiceprints/people/{person_id}/samples/upload",
    ):
        parameters = schema["paths"][path]["post"]["parameters"]
        key = next(parameter for parameter in parameters if parameter["name"] == "Idempotency-Key")
        assert key["in"] == "header" and key["required"] is True
        key_schema = key["schema"]
        assert key_schema["minLength"] == 8 and key_schema["maxLength"] == 128
        assert key_schema["pattern"] == r"^[A-Za-z0-9._~:+-]{8,128}$"
        responses = schema["paths"][path]["post"]["responses"]
        assert {"200", "202", "400", "409", "429"} <= set(responses)
        assert responses["200"]["headers"]["Idempotency-Replayed"]["schema"]["enum"] == ["true"]
        assert responses["429"]["headers"]["Retry-After"]["schema"]["type"] == "integer"
        assert responses["429"]["content"]["application/problem+json"]["schema"]["$ref"].endswith("/AdmissionProblemDetail")
        assert set(responses["429"]["content"]["application/problem+json"]["examples"]) == {
            "submission_concurrency_limited", "queue_capacity_reached", "insufficient_queue_storage",
        }

    job_status = schema["paths"]["/api/v1/jobs/{job_id}"]["get"]["responses"]
    assert "304" in job_status
    assert {"ETag", "Cache-Control"} <= set(job_status["200"]["headers"])
    assert {"ETag", "Cache-Control"} <= set(job_status["304"]["headers"])
    status_parameters = schema["paths"]["/api/v1/jobs/{job_id}"]["get"]["parameters"]
    if_none_match = next(item for item in status_parameters if item["name"] == "If-None-Match")
    assert if_none_match["in"] == "header" and if_none_match["required"] is False
    source_operation = schema["paths"]["/api/v1/jobs/{job_id}/source"]["get"]
    range_parameter = next(item for item in source_operation["parameters"] if item["name"] == "Range")
    assert range_parameter["in"] == "header" and range_parameter["required"] is False
    assert {"Accept-Ranges", "Content-Length"} <= set(source_operation["responses"]["200"]["headers"])
    assert {"Accept-Ranges", "Content-Length", "Content-Range"} <= set(source_operation["responses"]["206"]["headers"])
    list_operation = schema["paths"]["/api/v1/jobs"]["get"]
    query = next(item for item in list_operation["parameters"] if item["name"] == "q")
    query_string = next(item for item in query["schema"]["anyOf"] if item.get("type") == "string")
    assert query_string["maxLength"] == 128
    list_properties = schema["components"]["schemas"]["JobListResponse"]["properties"]
    assert {"items", "count", "total", "limit", "offset", "has_more"} <= set(list_properties)
    assert schema["components"]["schemas"]["EstimateState"]["enum"] == ["warming_up", "ready"]
    assert schema["components"]["schemas"]["EstimateConfidence"]["enum"] == ["low", "medium", "high"]
    assert schema["components"]["schemas"]["QueueWaitReason"]["enum"] == ["worker", "gpu"]
    assert "voice_mode=inline_clone" in schema["info"]["description"]
    assert "voice_mode=inline " not in schema["info"]["description"]
    for path in ("/v1/audio/transcriptions", "/v1/audio/speech"):
        responses = schema["paths"][path]["post"]["responses"]
        assert {"200", "400", "409", "429"} <= set(responses)
        assert "Idempotency-Replayed" in responses["200"]["headers"]
        assert "Retry-After" in responses["429"]["headers"]
    for operation_id, path in (
        ("submitAsrJob", "/api/v1/asr/jobs"),
        ("uploadVoiceprintSample", "/api/v1/voiceprints/people/{person_id}/samples/upload"),
        ("createOpenAITranscription", "/v1/audio/transcriptions"),
    ):
        operation = schema["paths"][path]["post"]
        assert operation["operationId"] == operation_id
        body_ref = operation["requestBody"]["content"]["multipart/form-data"]["schema"]["$ref"]
        body = schema["components"]["schemas"][body_ref.rsplit("/", 1)[-1]]
        assert body["properties"]["language"]["enum"] == api_module.ASR_LANGUAGES

    for path in (
        "/api/v1/asr/jobs",
        "/api/v1/tts/clone-references",
        "/api/v1/voiceprints/people/{person_id}/samples/upload",
        "/v1/audio/transcriptions",
    ):
        operation = schema["paths"][path]["post"]
        body_ref = operation["requestBody"]["content"]["multipart/form-data"]["schema"]["$ref"]
        body = schema["components"]["schemas"][body_ref.rsplit("/", 1)[-1]]
        assert body["properties"]["model"]["default"] == "qwen3-asr-0.6b"
        assert body["properties"]["model"]["enum"] == ["qwen3-asr-0.6b", "qwen3-asr-1.7b"]
        assert body["properties"]["compute_device"]["enum"] == ["cpu", "gpu"]
        service_examples = operation["responses"]["503"]["content"]["application/problem+json"]["examples"]
        assert set(service_examples) == {
            "asr_model_unavailable", "gpu_unavailable", "gpu_runtime_not_installed", "insufficient_gpu_memory",
        }

    asr_body_ref = schema["paths"]["/api/v1/asr/jobs"]["post"]["requestBody"]["content"]["multipart/form-data"]["schema"]["$ref"]
    asr_body = schema["components"]["schemas"][asr_body_ref.rsplit("/", 1)[-1]]
    assert "maximum 8" in asr_body["properties"]["hotword_list_ids"]["description"]
    hotword_create = schema["paths"]["/api/v1/asr/hotword-lists"]["post"]
    assert "NFKC" in hotword_create["description"]
    assert "project_terms" in hotword_create["requestBody"]["content"]["application/json"]["examples"]
    hotword_patch = schema["paths"]["/api/v1/asr/hotword-lists/{item_id}"]["patch"]
    assert "System lists return `403`" in hotword_patch["description"]
    assert "replace_terms" in hotword_patch["requestBody"]["content"]["application/json"]["examples"]
    person_create = schema["paths"]["/api/v1/voiceprints/people"]["post"]
    assert "person_with_note" in person_create["requestBody"]["content"]["application/json"]["examples"]
    person_patch = schema["paths"]["/api/v1/voiceprints/people/{person_id}"]["patch"]
    assert "disable_name_hotword" in person_patch["requestBody"]["content"]["application/json"]["examples"]
    assert "8151 MiB" in schema["info"]["description"]
    assert "recognition hints" in schema["info"]["description"]
    assert "surname-free list" in schema["info"]["description"]
    gpu_snapshot = schema["components"]["schemas"]["GpuSnapshot"]["properties"]
    assert "memory_free_mib" in gpu_snapshot
    assert "memory_system_reserved_mib" in gpu_snapshot
    assert "Device-wide currently free memory" in gpu_snapshot["memory_free_mib"]["description"]
    assert "max(total-used-free, 0)" in gpu_snapshot["memory_system_reserved_mib"]["description"]
    system_description = schema["paths"]["/api/v1/system"]["get"]["description"]
    assert "device-wide used and free memory" in system_description
    assert "total-used-free" in system_description
    assert schema["paths"]["/api/v1/jobs/{job_id}/result"]["get"]["responses"]["200"]["content"]["application/json"]["examples"]["asr"]["value"]["hotword_context"]["list_ids"] == [
        "hotwords_voiceprint_people", "hotwords_voiceprint_people_short",
    ]

    for methods in schema["paths"].values():
        for method, operation in methods.items():
            if method not in HTTP_METHODS:
                continue
            for status, response in operation.get("responses", {}).items():
                problem = response.get("content", {}).get("application/problem+json", {})
                if "example" in problem:
                    assert problem["example"]["status"] == int(status)
                for example in problem.get("examples", {}).values():
                    assert example["value"]["status"] == int(status)

    refs: list[str] = []

    def collect(value) -> None:
        if isinstance(value, dict):
            if "$ref" in value:
                refs.append(value["$ref"])
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)

    collect(schema)
    names = set(schema["components"]["schemas"])
    assert not {
        ref.rsplit("/", 1)[-1]
        for ref in refs if ref.startswith("#/components/schemas/")
    } - names

    for name, definition in schema["components"]["schemas"].items():
        if name in {"HTTPValidationError", "ValidationError"}:
            continue
        assert all(property_schema.get("description") for property_schema in definition.get("properties", {}).values()), name

    request_media = [
        media
        for methods in schema["paths"].values()
        for method, operation in methods.items() if method in HTTP_METHODS
        for media in operation.get("requestBody", {}).get("content", {}).values()
        if media.get("schema", {}).get("format") != "binary"
    ]
    assert request_media and all(media.get("examples") for media in request_media)
    assert set(schema["paths"]["/api/v1/tts/jobs"]["post"]["requestBody"]["content"]["multipart/form-data"]["examples"]) >= {
        "preset", "preset_1_7b", "voice_design", "inline_clone", "voiceprint",
    }
    sequence_media = schema["paths"]["/api/v1/tts/sequence-jobs"]["post"]["requestBody"]["content"]["application/json"]
    assert "podcast_turns" in sequence_media["examples"]
    sequence_schema = schema["components"]["schemas"]["TtsSequenceRequest"]["properties"]
    assert sequence_schema["items"]["minItems"] == 1
    assert sequence_schema["items"]["maxItems"] == 100


def test_documentation_code_blocks_are_self_contained_and_syntactically_valid() -> None:
    from audio_intel.api_docs import API_DESCRIPTION

    bash_blocks = re.findall(r"```bash\n(.*?)```", API_DESCRIPTION, re.S)
    python_blocks = re.findall(r"```python\n(.*?)```", API_DESCRIPTION, re.S)
    javascript_blocks = re.findall(r"```javascript\n(.*?)```", API_DESCRIPTION, re.S)
    assert bash_blocks and python_blocks and javascript_blocks
    for block in bash_blocks:
        assert "BASE_URL=" in block
        if sys.platform != "win32":
            subprocess.run(["bash", "-n"], input=block, text=True, encoding="utf-8", check=True)
    for block in python_blocks:
        ast.parse(block)
        assert "api_key =" in block
    for block in javascript_blocks:
        subprocess.run(
            ["node", "--input-type=module", "--check"],
            input=block, text=True, encoding="utf-8", check=True,
        )


def test_sequence_result_schema_and_examples_preserve_legacy_results(tmp_path, monkeypatch) -> None:
    from audio_intel.api_models import JobResponse, JobResultResponse
    from audio_intel.api_docs import JOB_EXAMPLES, RESULT_EXAMPLES

    local = docs_settings(tmp_path)
    monkeypatch.setattr(api_module, "settings", local)
    monkeypatch.setattr(db_module, "settings", local)
    schema = api_module.create_app().openapi()
    schemas = schema["components"]["schemas"]
    result_schema = schemas["JobResultResponse"]
    assert "sequence" not in result_schema.get("required", [])
    assert result_schema["properties"]["sequence"]["anyOf"] == [
        {"$ref": "#/components/schemas/TtsSequenceResult"}, {"type": "null"},
    ]
    sequence = schemas["TtsSequenceResult"]["properties"]
    assert sequence["contract_version"]["const"] == 1
    assert sequence["items"]["items"]["$ref"].endswith("/TtsSequenceResultItem")
    item_schema = schemas["TtsSequenceResultItem"]
    assert set(item_schema["required"]) == {"id", "artifact_name", "duration", "sample_rate"}

    for name, example in RESULT_EXAMPLES.items():
        value = example["value"]
        assert JobResultResponse.model_validate(value).model_dump(exclude_unset=True) == value
        if name != "tts_sequence":
            assert "sequence" not in value
    job = JOB_EXAMPLES["tts_sequence_succeeded"]["value"]
    assert JobResponse.model_validate(job).model_dump(exclude_unset=True) == job
    items = job["result"]["sequence"]["items"]
    assert [item["id"] for item in items] == [item["id"] for item in job["request"]["sequence_items"]]
    assert [item["artifact_name"] for item in items] == [item["name"] for item in job["result"]["artifacts"]]
    examples = schema["paths"]["/api/v1/jobs/{job_id}/result"]["get"]["responses"]["200"]["content"]["application/json"]["examples"]
    assert examples["tts_sequence"] == RESULT_EXAMPLES["tts_sequence"]
    operation = schema["paths"]["/api/v1/tts/sequence-jobs"]["post"]
    assert "voiceprint" in operation["requestBody"]["content"]["application/json"]["examples"]
    errors = operation["responses"]["422"]["content"]["application/problem+json"]["examples"]
    assert {
        "duplicate_tts_sequence_item", "invalid_tts_sequence_text", "tts_sequence_too_large",
        "unknown_tts_speaker", "invalid_tts_sequence_item", "voiceprint_sample_unavailable",
    } <= set(errors)
    assert "instruction_required" not in errors


def test_generation_guard_is_optional_detail_only_and_documented(tmp_path, monkeypatch):
    from audio_intel.api_models import JobResultResponse, JobSummaryResponse
    from audio_intel.api_docs import RESULT_EXAMPLES, JOB_EXAMPLES
    local = docs_settings(tmp_path)
    monkeypatch.setattr(api_module, 'settings', local)
    monkeypatch.setattr(db_module, 'settings', local)
    schema = api_module.create_app().openapi()
    assert 'generation_guard' in schema['components']['schemas']['JobResultResponse']['properties']
    assert 'generation_guard' not in schema['components']['schemas']['JobSummaryResponse']['properties']
    assert 'generation_guard' not in JobResultResponse.model_validate({'duration':1.0}).model_dump(exclude_unset=True)
    recovered = JobResultResponse.model_validate(RESULT_EXAMPLES['tts_recovered']['value'])
    assert recovered.generation_guard.retry_attempts == 2
    assert recovered.generation_guard.recovered_chunks == 1
    progress = JOB_EXAMPLES['tts_chunk_retry']['value']['progress_detail']
    assert progress['unit'] == 'attempt' and progress['total'] == 3
    examples = schema['paths']['/api/v1/jobs/{job_id}/result']['get']['responses']['200']['content']['application/json']['examples']
    assert examples['tts_recovered'] == RESULT_EXAMPLES['tts_recovered']


def test_reference_range_docs_match_generated_contract(tmp_path, monkeypatch):
    local = docs_settings(tmp_path)
    monkeypatch.setattr(api_module, "settings", local)
    monkeypatch.setattr(db_module, "settings", local)
    schema = api_module.create_app().openapi()
    description = schema["info"]["description"]
    assert "Manual voiceprint reference ranges" in description
    assert "TTS generation guard" in description
    assert "invalid_reference_range" in description
    for path in ("/api/v1/tts/jobs", "/api/v1/tts/document-jobs"):
        body = schema["paths"][path]["post"]["requestBody"]["content"]["multipart/form-data"]["schema"]
        if "$ref" in body:
            body = schema["components"]["schemas"][body["$ref"].split("/")[-1]]
        for field in ("reference_start_seconds", "reference_end_seconds"):
            assert field in body["properties"]
            assert field not in body.get("required", [])
    for model in ("JobResultResponse", "TtsSequenceResultItem"):
        properties = schema["components"]["schemas"][model]["properties"]
        for field in ("reference_start_seconds_used", "reference_end_seconds_used", "reference_text_used"):
            assert properties[field]["description"]
    preview = schema["paths"]["/api/v1/tts/document-imports/{identifier}/preview"]["post"]
    assert "not a cap on structural chapters" in preview["description"]
    download = schema["paths"]["/api/v1/jobs/{job_id}/document/download"]["get"]
    assert "UTC" in download["description"]
    assert "audio_metadata" in download["description"]
    params = {p["name"]: p for p in download["parameters"]}
    assert set(params["mode"]["schema"]["enum"]) == {"sections", "complete", "html_complete", "html_sections", "html_section", "reader"}
    assert params["mode"]["required"] and "html_section" in params["section_id"]["description"]
    assert set(download["responses"]["200"]["content"]) == {"text/html", "application/zip", "audio/mpeg"}
    for action in ("download", "estimate"):
        post = schema["paths"]["/api/v1/jobs/{job_id}/document/" + action]["post"]
        form = post["requestBody"]["content"]["application/x-www-form-urlencoded"]
        assert form["encoding"]["section_ids"]["explode"] is True
        assert form["schema"]["$ref"].endswith("/DocumentExportSelection")
        assert {"401", "409", "413", "422"} <= set(post["responses"])
        assert "include_read_only" in post["description"]
        if action == "download":
            assert "429" in post["responses"]
            assert set(post["responses"]["200"]["content"]) == {"text/html", "audio/mpeg"}
    selection = schema["components"]["schemas"]["DocumentExportSelection"]
    assert selection["required"] == ["section_ids"] and selection["additionalProperties"] is False
    assert selection["properties"]["section_ids"]["minItems"] == 1


def test_video_binary_contracts_and_examples(tmp_path, monkeypatch):
    from audio_intel.video_api import VideoUploadRequest, VideoUploadResponse, VideoJobRequest, VideoScenesResponse, SceneEdit
    from audio_intel.api_models import JobResultResponse, JobResponse
    from audio_intel.api_docs import RESULT_EXAMPLES, JOB_EXAMPLES
    local = docs_settings(tmp_path)
    monkeypatch.setattr(api_module, 'settings', local)
    monkeypatch.setattr(db_module, 'settings', local)
    schema = api_module.create_app().openapi()
    paths = schema['paths']
    for suffix, media_type in [('video-frames/{name}', 'image/jpeg'), ('video-preview', 'image/jpeg')]:
        content = paths['/api/v1/jobs/{job_id}/' + suffix]['get']['responses']['200']['content']
        assert set(content) == {media_type}
        assert content[media_type]['schema'] == {'type': 'string', 'format': 'binary'}
        assert 'example' not in content[media_type] and 'examples' not in content[media_type]
    for path, headers in [('/api/v1/asr/video-uploads/{upload_id}', {'Upload-Offset', 'Upload-Length', 'Upload-Expires'})]:
        response = paths[path]['head']['responses']['200']
        assert 'content' not in response
        assert headers <= response['headers'].keys()
        assert '**English:**' in paths[path]['head']['description']
    for path, method, model in [('/api/v1/asr/video-uploads', 'post', VideoUploadRequest), ('/api/v1/asr/video-jobs', 'post', VideoJobRequest), ('/api/v1/jobs/{job_id}/video-scenes', 'patch', SceneEdit)]:
        examples = paths[path][method]['requestBody']['content']['application/json']['examples']
        for example in examples.values():
            model.model_validate(example['value'])
        if model is SceneEdit:
            assert set(examples) == {'merge_next', 'split', 'boundary', 'frame', 'restore', 'apply_detection', 'set_export_visibility'}
    from audio_intel.optimization_followup import OptimizationOptions
    from audio_intel.video_previews import PreviewRequest

    def examples(path, media):
        return paths[path]['post']['requestBody']['content'][media]['examples']

    audio = examples('/api/v1/asr/jobs', 'multipart/form-data')['optimize_after']['value']
    video = examples('/api/v1/asr/video-jobs', 'application/json')['optimize_after']['value']
    options = OptimizationOptions.model_validate_json(audio['optimization_after_transcription'])
    assert options == VideoJobRequest.model_validate(video).optimization_after_transcription
    assert options.rewrite_mode == 'polish' and options.analyze_topics
    previews = examples('/api/v1/jobs/{job_id}/video-scene-previews', 'application/json')
    assert previews['default']['value'] == {'revision': 1}
    assert PreviewRequest.model_validate(previews['custom']['value']).settings is not None
    preview = PreviewRequest.model_validate(previews['auto_range']['value'])
    assert (preview.mode, preview.video_scene_detail, preview.time_range) == ('auto', 'concise', (30, 90))
    for name, model in [('VideoUploadResponse', VideoUploadResponse), ('VideoScenesResponse', VideoScenesResponse)]:
        model.model_validate(schema['components']['schemas'][name]['example'])
    result = JobResultResponse.model_validate(RESULT_EXAMPLES['asr_video']['value']).video
    capability = paths['/api/v1/capabilities']['get']['responses']['200']['content']['application/json']['example']['asr']['video']['scene_detection']
    assert result.detector == capability['detector']
    assert result.scene_detection_mode == capability['default_mode'] == 'auto'
    assert result.video_scene_detail == capability['default_detail'] == 'balanced'
    assert result.contract_version == 2 and result.scene_detection is None
    JobResponse.model_validate(JOB_EXAMPLES['video_queued']['value'])
    media = paths['/api/v1/asr/video-uploads/{upload_id}']['patch']['requestBody']['content']['application/octet-stream']
    assert media['schema']['format'] == 'binary'
    assert 'example' not in media and 'examples' not in media


def test_speech_enhancement_openapi_contract_and_examples(tmp_path, monkeypatch) -> None:
    from audio_intel.api_docs import CAPABILITIES_EXAMPLE, RESULT_EXAMPLES
    from audio_intel.api_models import AsrEnhancementCapability, CapabilitiesResponse, JobResultResponse
    from audio_intel.model_registry import asr_enhancement_model

    local = docs_settings(tmp_path)
    monkeypatch.setattr(api_module, "settings", local)
    monkeypatch.setattr(db_module, "settings", local)
    schema = api_module.create_app().openapi()
    schemas = schema["components"]["schemas"]
    assert "Use the recommended combined control" in schema["info"]["description"]
    assert "Prefer independent booleans" not in schema["info"]["description"]
    for path in ("/api/v1/asr/jobs", "/api/v1/asr/video-jobs", "/v1/audio/transcriptions"):
        operation = schema["paths"][path]["post"]
        media_type = "application/json" if "video-jobs" in path else "multipart/form-data"
        body = operation["requestBody"]["content"][media_type]
        contract = schemas[body["schema"]["$ref"].rsplit("/", 1)[-1]]
        field = contract["properties"]["audio_enhancement"]
        assert "audio_enhancement" not in contract.get("required", [])
        assert not field.get("deprecated", False)
        assert "Recommended audio enhancement control" in field["description"]
        for name, maximum in (("speech_enhancement_strength", 2), ("background_denoise_strength", 1)):
            numeric = contract["properties"][name]
            assert name not in contract.get("required", [])
            number = next(part for part in numeric.get("anyOf", [numeric]) if part.get("type") == "number")
            assert number["minimum"] == 0 and number["maximum"] == maximum
        for control in ("speech_enhancement", "background_denoise"):
            assert contract["properties"][control]["default"] is True
            assert control not in contract.get("required", [])
        combinations = {(item["value"]["speech_enhancement"], item["value"]["background_denoise"])
                        for item in body["examples"].values() if "speech_enhancement" in item["value"]}
        assert combinations == {(False, False), (True, False), (False, True), (True, True)}
        assert any(set(part.get("enum", [])) == {"auto", "off"}
                   for part in [field, *field.get("anyOf", [])])
        modes = {example["value"].get("audio_enhancement") for example in body["examples"].values()}
        assert {"auto", "off"} <= modes

    CapabilitiesResponse.model_validate(CAPABILITIES_EXAMPLE)
    capability = CAPABILITIES_EXAMPLE["asr"]["audio_enhancement"]
    assert AsrEnhancementCapability.model_validate(capability).model_dump() == capability
    model = asr_enhancement_model()
    assert (capability["model"], capability["model_revision"]) == (model["name"], model["revision"])
    assert capability["default"] == "auto" and capability["compute_device"] == "cpu"
    assert "audio_enhancement" not in schemas["JobResultResponse"].get("required", [])
    assert "audio_enhancement" not in RESULT_EXAMPLES["asr"]["value"]
    for component in ("AsrEnhancementCapability", "AsrEnhancementResult"):
        assert all(" / " in prop.get("description", "") for prop in schemas[component]["properties"].values())
    result_examples = schema["paths"]["/api/v1/jobs/{job_id}/result"]["get"]["responses"]["200"]["content"]["application/json"]["examples"]
    for status in ("off", "bypassed", "applied", "fallback"):
        example = RESULT_EXAMPLES[f"asr_enhancement_{status}"]
        assert result_examples[f"asr_enhancement_{status}"] == example
        value = example["value"]
        assert JobResultResponse.model_validate(value).model_dump(exclude_unset=True) == value
        enhancement = value["audio_enhancement"]
        assert enhancement["status"] == status
        assert enhancement["processing_version"] == 6
        for control in ("speech_enhancement", "background_denoise"):
            assert enhancement[control]["enabled"] is (status != "off")
            assert enhancement[control]["status"] == status
        if status == "applied":
            assert enhancement["pause_attenuated_seconds"] == 0
            assert enhancement["max_pause_attenuation_db"] == 0
            assert enhancement["pause_suppression_reason"] == "disabled_for_naturalness"
            assert enhancement["playback_url"] != value["playback_url"]
            assert enhancement["input_samples"] == round(value["duration"] * 16000)
            assert any(artifact["name"] == "enhanced.wav" for artifact in value["artifacts"])
        else:
            assert "playback_url" not in enhancement
    historical = dict(RESULT_EXAMPLES["asr_enhancement_policy4_legacy"]["value"])
    assert historical["audio_enhancement"]["processing_version"] == 4
    assert "speech_enhancement" not in historical["audio_enhancement"]
    assert "background_denoise" not in historical["audio_enhancement"]
    assert JobResultResponse.model_validate(historical).model_dump(exclude_unset=True) == historical
    partial = RESULT_EXAMPLES["asr_independent_partial"]["value"]
    assert JobResultResponse.model_validate(partial).model_dump(exclude_unset=True) == partial
    assert partial["audio_enhancement"]["processing_version"] == 6
    assert partial["audio_enhancement"]["status"] == "applied"
    assert partial["audio_enhancement"]["reason"] == "partial_fallback"
    assert partial["audio_enhancement"]["speech_enhancement"]["status"] == "applied"
    assert partial["audio_enhancement"]["background_denoise"]["status"] == "fallback"
    assert partial["audio_enhancement"]["denoised_seconds"] == 0
    historical["audio_enhancement"] = {**historical["audio_enhancement"],
        "processing_version": 2, "pause_attenuated_seconds": .4,
        "max_pause_attenuation_db": 6., "pause_suppression_reason": "applied"}
    assert JobResultResponse.model_validate(historical).model_dump(exclude_unset=True) == historical
    historical["audio_enhancement"].update(processing_version=3, pause_attenuated_seconds=0.,
        max_pause_attenuation_db=0., pause_suppression_reason="disabled_for_naturalness")
    assert JobResultResponse.model_validate(historical).model_dump(exclude_unset=True) == historical


@pytest.mark.parametrize('documentation', ['runtime', 'markdown'])
def test_optimization_documented_examples_wait_for_publication(tmp_path, monkeypatch, documentation):
    """Execute the published examples against a transport, without remote LLM I/O."""
    import httpx
    import json
    from audio_intel.api_docs import API_DESCRIPTION

    text = API_DESCRIPTION if documentation == 'runtime' else (Path(__file__).resolve().parents[1] / 'docs/API.md').read_text(encoding='utf-8')
    section = text.split('## 优化与入库示例 / Optimization and enrollment examples', 1)[1].split('## ', 1)[0]
    monkeypatch.delenv('OPTIMIZATION_CALL_LIMIT', raising=False)
    blocks = re.findall(r'```python\n(.*?)```', section, re.S)
    calls = []
    run = {'id': 'a' * 32, 'state': 'running'}

    def handle(request):
        calls.append(request)
        if request.url.path.endswith('/estimate'):
            return httpx.Response(200, json={'max_llm_calls': 40, 'minimum_limit': 20, 'recommended_limit': 40, 'fingerprint': 'b' * 64})
        if request.url.path.endswith('/usage'):
            assert request.url.params['run_id'] == run['id']
            return httpx.Response(200, json={'calls_used': 25, 'max_llm_calls': 40})
        if request.url.path.endswith('/samples/from-asr'):
            assert json.loads(request.content)['audio_track'] == 'enhanced'
            return httpx.Response(201, json={'items': []})
        if request.url.path.endswith('/transcript-export'):
            assert len(calls) == 6  # estimate -> create -> poll -> result -> usage -> export
            assert json.loads(request.content)['optimization_id'] == run['id']
            return httpx.Response(200, content=b'published draft')
        if request.url.path.endswith('/result'):
            assert request.url.params['run_id'] == run['id']
            return httpx.Response(200, json={'complete': True})
        if request.method == 'POST':
            assert request.headers['Idempotency-Key'] == 'example-key'
            assert 'max_llm_calls' not in json.loads(request.content)
            assert json.loads(request.content)['estimate_fingerprint'] == 'b' * 64
            return httpx.Response(202, json={'candidate': run, 'published': None})
        return httpx.Response(200, json={'candidate': None, 'published': {**run, 'state': 'succeeded'}})

    original = httpx.Client
    monkeypatch.setattr(httpx, 'Client', lambda **kwargs: original(transport=httpx.MockTransport(handle), **kwargs))
    monkeypatch.setattr('time.sleep', lambda _: None)
    monkeypatch.chdir(tmp_path)
    for key, value in {'JOB_ID': 'example-job', 'PERSON_ID': 'example-person', 'OPTIMIZATION_KEY': 'example-key', 'AUDIO_INTEL_BASE_URL': 'http://example.invalid', 'AUDIO_INTEL_API_KEY': 'synthetic-key'}.items():
        monkeypatch.setenv(key, value)
    assert len(blocks) == 2
    for block in blocks:
        exec(compile(block, '<documented-example>', 'exec'), {})
    assert (tmp_path / 'optimized.txt').read_bytes() == b'published draft'
    assert len(calls) == 7


def test_chat_completions_configuration_examples_match_public_contract(tmp_path, monkeypatch):
    import json
    from audio_intel import optimization_api as optimizer
    local = docs_settings(tmp_path)
    monkeypatch.setattr(api_module, 'settings', local)
    monkeypatch.setattr(db_module, 'settings', local)
    schema = api_module.create_app().openapi()
    names = ('Connection', 'ModelConnection', 'SaveConfiguration', 'ConfigurationResponse',
             'ConfigurationResponseWithToken', 'OptimizationModel', 'OptimizationModelsResponse')
    for name in names:
        definition = schema['components']['schemas'][name]
        getattr(optimizer, name).model_validate(definition['example'])
        for prop in definition['properties'].values():
            assert ' / ' in prop['description'] and 'field; see the owning operation' not in prop['description']
    root = '/api/v1/settings/transcript-optimization'
    for path, method, model in [(root+'/discover','post',optimizer.Connection),
                               (root+'/verify','post',optimizer.ModelConnection),
                               (root,'put',optimizer.SaveConfiguration)]:
        for example in schema['paths'][path][method]['requestBody']['content']['application/json']['examples'].values():
            body = model.model_validate(example['value'])
            assert body.base_url.startswith(('https://','http://'))
    for path, method in [(root,'get'),(root,'put'),(root+'/verify','post')]:
        response = schema['paths'][path][method]['responses']['200']['content']['application/json']['example']
        assert response['context_length'] >= 16384
        assert response['protocol'] == 'openai_chat_completions' and 'api_key' not in response
        assert all(response[k] is None for k in ('model_context_length','observed_context_length','model_digest'))
    models = schema['paths'][root+'/discover']['post']['responses']['200']['content']['application/json']
    optimizer.OptimizationModelsResponse.model_validate(models['example'])
    assert 'OptimizationModelsResponse' in models['schema']['$ref']
    for name in ('model_context_length','observed_context_length','model_digest'):
        assert schema['components']['schemas']['ConfigurationResponse']['properties'][name]['deprecated']


@pytest.mark.parametrize('model_key', [None, '', 'synthetic-model-key'])
def test_documented_configuration_preserves_omitted_model_key(monkeypatch, model_key):
    import json
    import os
    import httpx
    from audio_intel.api_docs import API_DESCRIPTION
    section = API_DESCRIPTION.split('## 上下文配置示例 / Context configuration example',1)[1].split('\n## ',1)[0]
    example = re.search(r'```python\n(.*?)```',section,re.S)[1]
    for key,value in {'AUDIO_INTEL_BASE_URL':'http://service.invalid','OPTIMIZATION_BASE_URL':'http://model.invalid/v1','OPTIMIZATION_MODEL':'synthetic-model'}.items():monkeypatch.setenv(key,value)
    monkeypatch.delenv('AUDIO_INTEL_API_KEY',raising=False)
    monkeypatch.delenv('OPTIMIZATION_API_KEY',raising=False)
    if model_key is not None:monkeypatch.setenv('OPTIMIZATION_API_KEY',model_key)
    calls=[]
    def respond(request):
        body=json.loads(request.content);calls.append(request.url.path)
        assert 'authorization' not in request.headers
        if model_key is None:assert 'api_key' not in body
        else:assert body['api_key']==model_key
        if request.url.path.endswith('/verify'):return httpx.Response(200,json={'verification_token':'live-synthetic-token'})
        assert body['verification_token']=='live-synthetic-token' and body['enabled']
        return httpx.Response(200,json={'enabled':True})
    original=httpx.Client
    monkeypatch.setattr(httpx,'Client',lambda **kwargs:original(transport=httpx.MockTransport(respond),**kwargs))
    exec(compile(example,'<configuration-example>','exec'),{})
    assert len(calls)==2


@pytest.mark.parametrize('documentation', ['runtime', 'markdown'])
def test_optimization_example_stops_before_creation_when_budget_is_insufficient(monkeypatch, documentation):
    from audio_intel.api_docs import API_DESCRIPTION
    import httpx
    text = API_DESCRIPTION if documentation == 'runtime' else (Path(__file__).resolve().parents[1] / 'docs/API.md').read_text(encoding='utf-8')
    section = text.split('## 优化与入库示例 / Optimization and enrollment examples', 1)[1]
    block = re.findall(r'```python\n(.*?)```', section, re.S)[0]
    seen = []
    def handle(request):
        seen.append(request.url.path)
        assert request.url.path.endswith('/estimate')
        return httpx.Response(200, json={'max_llm_calls': 180, 'minimum_limit': 120, 'recommended_limit': 180, 'fingerprint': 'b' * 64})
    original = httpx.Client
    monkeypatch.setattr(httpx, 'Client', lambda **kwargs: original(transport=httpx.MockTransport(handle), **kwargs))
    monkeypatch.setenv('JOB_ID', 'example-job')
    monkeypatch.setenv('OPTIMIZATION_KEY', 'example-key')
    monkeypatch.setenv('OPTIMIZATION_CALL_LIMIT', '100')
    with pytest.raises(SystemExit, match='suggested limit 180'):
        exec(compile(block, '<budget-example>', 'exec'), {})
    assert len(seen) == 1
