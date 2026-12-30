"""One shared production ASR pass per file, independent of all diarization decisions."""

import sys
import tempfile
from types import SimpleNamespace

from asr import pipeline
from audio_intel.config import settings
from scripts.speaker_round4.common import ROOT, check, save


def run(n):
    check()
    out = ROOT / (n + ".words.json")
    if out.exists():
        return
    assert settings.data_dir.resolve() == (ROOT / "db").resolve()
    with tempfile.TemporaryDirectory(dir=ROOT) as t:
        from pathlib import Path

        p = Path(t)
        req = dict(
            input_path=str((ROOT / (n + ".wav")).resolve()),
            model="qwen3-asr-1.7b",
            compute_device="gpu",
            language="Auto",
            align=True,
            diarize=False,
            use_voiceprint_library=False,
            accelerate_single_task=True,
            audio_enhancement="auto",
            speech_enhancement=True,
            background_denoise=True,
            denoise_backend="gtcrn",
            enhancement_policy_version=6,
            speech_enhancement_strength=1.5,
            background_denoise_strength=0.9,
        )
        ctx = SimpleNamespace(
            job_id=p.name,
            work_dir=p / "work",
            output_dir=p / "output",
            job={"request": req},
            set_input_duration=lambda *_: None,
            progress=lambda *a, **k: None,
        )
        ctx.work_dir.mkdir()
        ctx.output_dir.mkdir()
        result = pipeline.process_job(ctx)
        words = [
            [w["start"], w["end"], w["text"]]
            for s in result["segments"]
            for w in s.get("words", [])
            if w["end"] > w["start"]
        ]
        assert words
        save(out, words)
        print(n, len(words), flush=True)


if __name__ == "__main__":
    for n in sys.argv[1:]:
        run(n)
