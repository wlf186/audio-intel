"""ABBA full ASR trial. Use existing GPU lease, include standalone model load and teardown."""

import sys
from unittest.mock import patch

import numpy as np

from asr import pipeline
from scripts import benchmark_speaker_trial as bench
from scripts.repeat_speaker_round3 import fresh_frames
from scripts.speaker_lab import candidates, metrics
from scripts.speaker_lab import corpus as c
from scripts.speaker_round3.refine import inputs, light, neural
from scripts.speaker_round3.trial import ROOT, check, load, refs, validate


def run(n, mode, seal):
    original = pipeline.process_job
    diarize = pipeline.diarize
    src = ROOT / f"{n}.wav"
    word_stats = {}
    cache = {}
    import funasr

    construct = funasr.AutoModel
    cluster = pipeline._cluster_speakers

    def factory(*args, **kwargs):
        cache["model"] = construct(*args, **kwargs)
        return cache["model"]

    def capture(x, speakers, backend):
        cache["raw"] = x
        if len(x) < 20:
            return cluster(x, speakers, backend)
        return candidates.cluster(x, "C", 0.78, backend)

    def refine(
        audio,
        vad,
        speakers,
        batch_size=1,
        voiceprint_people=None,
        return_metadata=False,
        enhanced_path=None,
    ):
        with (
            patch.object(pipeline, "_cluster_speakers", capture),
            patch.object(funasr, "AutoModel", factory),
        ):
            timeline = diarize(audio, vad, speakers, batch_size)
        base = dict(
            turns=[
                [x["start"], x["end"], int(x["speaker"].split("_")[1])]
                for x in timeline
            ],
            excluded=[],
        )
        if mode == "D":
            base = neural(base, cache["frames"], seal["threshold"])
        if mode == "C":
            cache["bounds"] = np.asarray(
                [x[:2] for x in pipeline.speaker_windows(audio, vad)]
            )
            base = light(base, inputs(c.read(src), cache), load(ROOT / "detector.json"))
        spans = [
            dict(start=start, end=end, speaker=f"Speaker_{s}")
            for start, end, s in base["turns"]
        ]
        if not return_metadata:
            return spans
        matches, status = bench.v.verify(
            cache["model"],
            voiceprint_people,
            audio,
            base["turns"],
            enhanced_path,
            cache.get("excluded", []),
        )
        return spans, matches, status

    from scripts.speaker_lab.features import model as bench_model

    def timed(ctx):
        cache.clear()
        bench_model.cache_clear()
        if mode == "D":
            cache["frames"] = fresh_frames(src)
        if mode == "A":
            result = original(ctx)
        else:
            review = bench.v.review_clusters

            def record(x, labels, chunks):
                labels, noise = review(x, labels, chunks)
                cache["excluded"] = sorted(
                    round(chunks[i][0] * 16000) for i in np.flatnonzero(noise)
                )
                return labels, noise

            with (
                patch.object(pipeline, "diarize", refine),
                patch.object(bench.v, "review_clusters", record),
            ):
                result = original(ctx)
        ref = load(ROOT / f"{n}.truth.json")
        words = [
            (w["start"], w["end"], s["speaker"])
            for s in result["segments"]
            for w in s.get("words", [])
            if w["end"] > w["start"]
        ]
        t = metrics.table(ref, words)
        g = t[2][1:, 1:]
        word_stats.update(
            aligned_seconds=float(g.sum() / 100),
            correct_seconds=float(metrics.align(g)[0] / 100),
        )
        return result

    def sources(name):
        return {
            p["id"]: [
                (
                    ROOT / (s["id"] + ".wav")
                    if (ROOT / (s["id"] + ".wav")).exists()
                    else c.ROOT / (s["id"] + ".wav"),
                    0,
                    None,
                )
                for s, _, _ in rows
            ]
            for p, rows in refs(name)[0]
        }

    with (
        patch.object(bench, "ROOT", ROOT),
        patch.object(bench, "OLD", ROOT),
        patch.object(bench, "sources", sources),
        patch.object(pipeline, "process_job", timed),
    ):
        t = bench.run("B", None, n)
    return dict(t, variant=mode, **word_stats)


if __name__ == "__main__":
    seal = validate()
    for n in sys.argv[1:]:
        for i, k in enumerate(["A", seal["winner"], seal["winner"], "A"]):
            check()
            dest = ROOT / f"{n}.timing{i}.json"
            if not dest.exists():
                t = run(n, k, seal)
                print(n, t, flush=True)
                c.save(dest, t)
