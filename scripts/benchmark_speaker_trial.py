"""Paired full ASR timing for V2 and the frozen verifier on public audio only."""

from types import SimpleNamespace
from unittest.mock import patch
import tempfile
import time
from pathlib import Path

import numpy as np
from asr import pipeline, verification as v
from audio_intel.config import settings
from scripts.speaker_lab import corpus
from scripts.speaker_round2.acoustics import ROOT, OLD, load, sources, check, embedding
from scripts.speaker_round2.match import predict
from scripts.speaker_round2.trial import digest


def run(mode, policy, name):
    original = v.verify

    def verify(model, people, audio, turns, enhanced_path, excluded):
        if mode == "B":
            return original(model, people, audio, turns, enhanced_path, excluded)
        coverage = v.Coverage(people)
        entries, indexed, skipped = v.gallery(model, people, coverage)
        extra = {}
        for person, _, _, _ in entries:
            vectors = [
                embedding(corpus.read(Path(sample["audio_path"]), 0, 6))
                for sample in person["samples"]
                if sample.get("id") in valid
            ]
            extra[person["id"]] = v.unit(np.mean(vectors, 0))
        from scripts.speaker_round2.acoustics import probes

        with patch.object(v, "verify", original):
            clips = probes(audio, enhanced_path, dict(turns=turns, excluded=excluded), entries)
        guesses, reasons = predict(clips, entries, extra, policy)
        matches = {f"Speaker_{k}": dict(person_id=s, name=s) for k, s in guesses.items()}
        return matches, dict(
            version=3,
            status="matched" if matches else "no_match",
            indexed_samples=indexed,
            skipped_samples=skipped,
        )

    people = []
    valid = set()

    def remember(sample, data):
        if data.get("vector"):
            valid.add(sample["id"])

    for identity, files in sources(name).items():
        samples = [
            dict(
                id=p.stem, source_job_id=p.stem.rsplit("_", 2)[0], state="ready", audio_path=str(p.resolve())
            )
            for p, a, b in files
        ]
        people.append(dict(id=identity, name=identity, samples=samples))
    request = dict(
        input_path=str((OLD / f"{name}.wav").resolve()),
        model="qwen3-asr-1.7b",
        compute_device="gpu",
        language="Auto",
        align=True,
        diarize=True,
        use_voiceprint_library=True,
        accelerate_single_task=True,
        audio_enhancement="auto",
        speech_enhancement=True,
        background_denoise=True,
        denoise_backend="gtcrn",
        enhancement_policy_version=6,
        speech_enhancement_strength=1.5,
        background_denoise_strength=0.9,
    )
    if settings.data_dir.resolve() != (ROOT / "db").resolve() or not settings.speaker_verification:
        raise ValueError("Requires isolated database and V2")
    settings.jobs_dir.mkdir(exist_ok=True, parents=True)
    with (
        tempfile.TemporaryDirectory(dir=settings.jobs_dir) as tmp,
        patch.object(v, "save_analysis", remember),
        patch.object(pipeline, "list_voiceprint_people", return_value=people),
        patch.object(v, "verify", verify),
    ):
        context = SimpleNamespace(
            job_id=Path(tmp).name,
            work_dir=Path(tmp) / "work",
            output_dir=Path(tmp) / "output",
            job={"request": request},
            set_input_duration=lambda *_: None,
            progress=lambda *a, **k: None,
        )
        context.work_dir.mkdir()
        context.output_dir.mkdir()
        np.random.seed(706)
        start = time.monotonic()
        result = pipeline.process_job(context)
        if result["voiceprint_library"]["status"] not in ("matched", "no_match"):
            raise RuntimeError(result["voiceprint_library"]["status"])
        return dict(
            mode=mode,
            elapsed=time.monotonic() - start,
            words=sum(len(s.get("words", [])) for s in result["segments"]),
            speakers=len(result["speakers"]),
            duration=result["duration"],
        )


if __name__ == "__main__":
    seal = load(ROOT / "freeze.json")
    if seal["hash"] != digest(seal["policy"]):
        raise ValueError("Trial changed")
    for index, mode in enumerate("BDDB"):
        check()
        path = ROOT / f"timing{index}.json"
        if not path.exists():
            result = run(mode, seal["policy"], "R8001_M8004")
            print(result)
            corpus.save(path, result)
