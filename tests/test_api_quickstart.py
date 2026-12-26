"""Exercise the published Python examples without a listening service or model downloads."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import re
import wave

import httpx
import pytest
from fastapi.testclient import TestClient

from asr import pipeline as asr
from audio_intel import api, db, worker
from audio_intel.config import settings
from tts import pipeline as tts


GUIDE = Path(__file__).resolve().parents[1] / "docs" / "API_QUICKSTART.md"


@pytest.mark.parametrize("api_key", ["", "quickstart-test-key"])
def test_api_quickstart_round_trip(tmp_path, monkeypatch, api_key: str) -> None:
    local = replace(
        settings, data_dir=tmp_path / "data", temp_dir=tmp_path / "tmp",
        cache_dir=tmp_path / "cache", log_dir=tmp_path / "logs", run_dir=tmp_path / "run",
        models_dir=tmp_path / "models", frontend_dir=tmp_path / "frontend",
        enabled_services=frozenset({"asr", "tts"}), api_key=api_key,
        deployment_profile="cpu", mock_mode=True, min_free_disk_bytes=0,
    )
    for module in (api, db, worker, asr, tts):
        monkeypatch.setattr(module, "settings", local)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AUDIO_INTEL_BASE_URL", "http://quickstart.invalid:12345")
    monkeypatch.setenv("AUDIO_INTEL_API_KEY", api_key)
    monkeypatch.setattr("time.sleep", lambda _: None)

    def finish(job_id: str) -> dict:
        kind = db.get_job(job_id)["kind"]
        job = db.claim_job(kind, "quickstart")
        assert job["id"] == job_id
        assert job["request"]["compute_device"] == "cpu"
        pipeline = {"asr": asr, "tts": tts}[kind]
        result = pipeline.process_job(worker.JobContext(job, "quickstart"))
        return db.finish_job(job_id, "succeeded", result_json=result, progress=1, stage="completed")

    async def wait_for_job(job_id: str) -> dict:
        return finish(job_id)

    monkeypatch.setattr(api, "wait_for_job", wait_for_job)
    requests = []

    def observe(response: httpx.Response) -> None:
        request = response.request
        assert request.url.host == "quickstart.invalid"
        assert request.headers.get("Authorization") == (f"Bearer {api_key}" if api_key else None)
        requests.append((request.url.path, response.status_code))
        # Let one conditional poll return 304 before the worker finishes.
        assert len(requests) <= 8
        if response.status_code == 304:
            finish(request.url.path.rsplit("/", 1)[1])

    def local_client(*, base_url, headers, timeout):
        client = TestClient(api.create_app(), base_url=base_url, headers=headers)
        client.event_hooks["response"].append(observe)
        return client

    monkeypatch.setattr(httpx, "Client", local_client)
    blocks = re.findall(r"```python\n(.*?)```", GUIDE.read_text(encoding="utf-8"), re.S)
    assert len(blocks) == 2
    for block in blocks:
        exec(compile(block, str(GUIDE), "exec"), {})

    with wave.open("speech.wav", "rb") as audio:
        assert audio.getnframes() > 0
    assert "-->" in Path("speech.srt").read_text(encoding="utf-8")
    assert requests[:3] == [
        ("/v1/audio/speech", 200), ("/v1/audio/transcriptions", 200), ("/api/v1/asr/jobs", 202),
    ]
    status_url = requests[3][0]
    assert requests[3:] == [
        (status_url, 200), (status_url, 304), (status_url, 200),
        (status_url + "/result", 200), (status_url + "/artifacts/transcript.srt", 200),
    ]
