"""Paired full, uncached GPU ASR with each finalist and production V2."""

import resource
from unittest.mock import patch

import numpy as np
import torch

from asr import pipeline
from asr import verification as v
from audio_intel.gpu import gpu_lease
from scripts import benchmark_speaker_trial as bench
from scripts.speaker_lab import corpus, features
from scripts.speaker_round2 import acoustics, encoder
from scripts.speaker_round4 import extract
from scripts.speaker_round4.common import ROOT, check, load, save
from scripts.speaker_round4.names import identify, refs
from scripts.speaker_round4.separate import infer
from scripts.speaker_round4.trial import digest


def sources(n):
    return {
        p["id"]: [
            (
                ROOT / (s["id"] + ".wav")
                if (ROOT / (s["id"] + ".wav")).exists()
                else corpus.ROOT / (s["id"] + ".wav"),
                0,
                None,
            )
            for s, _, _ in rows
        ]
        for p, rows in refs(n)[0]
    }


def run(n, k, policy):
    assert k in ("B", "nme", "E")
    original = pipeline.process_job
    detect = pipeline.run_vad
    cache = {}

    def vad(audio, rate):
        regions = detect(audio, rate)
        cache["vad"] = [(s["start"], s["end"]) for s in regions]
        return regions

    def diarize(
        audio,
        regions,
        count,
        batch_size=1,
        voiceprint_people=None,
        return_metadata=False,
        enhanced_path=None,
    ):
        if k == "E":
            with gpu_lease():
                torch.cuda.reset_peak_memory_stats()
                b, x = extract.windows(audio, cache["vad"], 1.5, 0.75, True)
                cache["gpu"] = torch.cuda.max_memory_allocated()
                extract.model.cache_clear()
                torch.cuda.empty_cache()
        else:
            windows = features.speaker_windows(audio, regions)
            x = features.windows(audio, windows)
            b = np.array([q[:2] for q in windows])
        row = infer(k, audio, dict(raw=x, bounds=b), dict(adv=x, advb=b), None)
        turns = row["turns"]
        timeline = [dict(start=a, end=b, speaker=f"Speaker_{s}") for a, b, s in turns]
        if not return_metadata:
            return timeline
        if policy == "N1":
            matches, status = v.verify(features.model(), voiceprint_people, audio, turns, enhanced_path, [])
        else:
            entries, indexed, skipped = v.gallery(
                features.model(), voiceprint_people, v.Coverage(voiceprint_people)
            )
            extra = {}
            for person, *_ in entries if policy.startswith("N3") else []:
                extra[person["id"]] = v.unit(
                    np.mean(
                        [
                            encoder.embedding(corpus.read(extract.Path(s["audio_path"]), 0, 6))
                            for s in person["samples"]
                        ],
                        0,
                    )
                )
            with patch.object(
                acoustics, "embedding", encoder.embedding if policy.startswith("N3") else lambda x: None
            ):
                clips = acoustics.probes(audio, enhanced_path, row, entries)
            names, why = identify(clips, entries, extra, policy)
            matches = {f"Speaker_{i}": dict(person_id=s, name=s) for i, s in names.items()}
            status = dict(
                status="matched" if matches else "no_match",
                indexed_samples=indexed,
                skipped_samples=skipped,
            )
        return timeline, matches, status

    def process(ctx):
        features.model.cache_clear()
        encoder.secondary.cache_clear()
        if k == "B":
            return original(ctx)
        with patch.object(pipeline, "diarize", diarize), patch.object(pipeline, "run_vad", vad):
            return original(ctx)

    with (
        patch.object(bench, "ROOT", ROOT),
        patch.object(bench, "OLD", ROOT),
        patch.object(bench, "sources", sources),
        patch.object(pipeline, "process_job", process),
    ):
        r = bench.run("B", None, n)
    return dict(
        r,
        mode=k,
        policy=policy,
        peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        extra_gpu=cache.get("gpu", 0),
    )


if __name__ == "__main__":
    doc = load(ROOT / "freeze.json")
    assert doc["hash"] == digest()
    for n in ["MTG_32100", "R8002_M8002"]:
        order = ["B", *doc["winners"]]
        for i, k in enumerate(order + order[::-1]):
            check()
            f = ROOT / f"{n}.time{i}.json"
            if not f.exists():
                result = run(n, k, doc["winners"].get(k, "N1"))
                save(f, result)
                print(n, result, flush=True)
