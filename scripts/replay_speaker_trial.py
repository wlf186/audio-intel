"""Read-only replay. Private outputs contain meeting participants' names."""

import argparse
from collections import defaultdict
import io
import os
from pathlib import Path

import httpx
import numpy as np
import soundfile as sf

from scripts.speaker_lab import corpus, features, evaluate
from scripts.speaker_round2.acoustics import ROOT, load, cluster, probes, check
from scripts.speaker_round2.match import predict, evidence
from scripts.speaker_round2.encoder import embedding
from scripts.speaker_round2.trial import digest
from asr import pipeline, verification as v
from asr.enhancement import enhanced_speech_regions, merge_regions


def local_gallery(client, people):
    old, groups, extra = [], [], {}
    for p in people:
        rows, raw, second = [], [], []
        for sample in p["samples"]:
            if sample["state"] != "ready" or not sample.get("audio_url"):
                continue
            url = "/api/v1/voiceprints/samples/" + sample["id"] + "/audio"
            if sample["audio_url"] != url:
                raise ValueError("Unexpected sample route")
            audio, rate = sf.read(io.BytesIO(client.get(url).raise_for_status().content), dtype="float32")
            if rate != 16000 or audio.ndim != 1:
                raise ValueError("Expected mono PCM at 16 kHz")
            raw.append(v.encode(features.model(), audio))
            n = min(3, max(1, len(audio) // 48000))
            length = min(96000, len(audio) // n)
            vec, tag = v.analyze_clips(
                features.model(),
                [audio[a : a + length] for a in np.linspace(0, len(audio) - length, n, dtype=int)],
            )
            if vec is not None:
                rows.append((sample, vec, dict(signal=tag)))
                second.append(embedding(audio[:96000]))
        if raw:
            old.append((p, v.unit(np.mean(raw, 0))))
        if rows:
            groups.append((p, rows))
            extra[p["id"]] = v.unit(np.mean(second, 0))
    return old, evaluate.gallery(groups), extra


def replay(client, job):
    seal = load(ROOT / "freeze.json")
    if digest(seal["policy"]) != seal["hash"]:
        raise ValueError("Trial changed after freeze")
    j = client.get("/api/v1/jobs/" + job).raise_for_status().json()
    req = j["request"]
    output = Path(req["input_path"]).parent.parent / "output"
    selected = set(req["voiceprint_person_ids"])
    people = {
        p["id"]: p
        for p in client.get("/api/v1/voiceprints/people").raise_for_status().json()["items"]
        if p["id"] in selected
    }
    old, entries, extra = local_gallery(client, people.values())
    src, enh = output / "playback.wav", output / "enhanced.wav"
    audio = corpus.read(src)
    with features.store(src) as store:
        vad = pipeline.run_vad(store, 16000)
        if enh.exists():
            vad = merge_regions(vad, enhanced_speech_regions(enh))
        windows = features.speaker_windows(store, vad)
        cache = dict(
            bounds=np.asarray([w[:2] for w in windows]),
            vad=[[r["start"], r["end"]] for r in vad],
            raw=features.windows(store, windows),
        )
    result = {}
    for mode, variants in [("A", "A"), ("B", "BD"), ("new", "CE")]:
        check()
        row, centers = cluster(audio, cache, mode, 706)
        if mode != "A":
            clips = probes(audio, enh if enh.exists() else None, row, entries)
        intervals = [dict(start=a, end=b, speaker=f"Speaker_{k}") for a, b, k in row["turns"]]
        for variant in variants:
            if mode == "A":
                names = evaluate.baseline_v1(centers, old)
                reasons = {}
            else:
                names, reasons = predict(clips, entries, extra, seal["policy"] if variant in "DE" else None)
            matches = {
                f"Speaker_{k}": dict(person_id=s, name=people[s]["name"], note=people[s].get("note"))
                for k, s in names.items()
            }
            chunks = [dict(s, language=j["result"]["language"]) for s in j["result"]["segments"]]
            before = pipeline.assemble(chunks, intervals, j["result"]["duration"], True)
            after = pipeline.assemble(
                chunks, intervals, j["result"]["duration"], True, voiceprint_matches=matches
            )
            duration = defaultdict(float)
            for s in after["segments"]:
                duration[s["speaker_label"]] += s["end"] - s["start"]
            groups = []
            for k in sorted({t[2] for t in row["turns"]}):
                turns = sorted([(a, b) for a, b, i in row["turns"] if i == k], key=lambda t: t[0] - t[1])
                detail = {}
                if variant in "DE":
                    policy = seal["policy"]
                    ev = evidence(clips[k], entries, extra, policy["branch"])
                    if ev:
                        _, x = ev
                        detail = dict(
                            score=float(x @ policy["weights"] + policy["bias"]),
                            margin=float(x[1]),
                            support=float(x[3]),
                            similarity=float(x[0]),
                            coherence=float(x[4]),
                        )
                groups.append(
                    dict(
                        label=k,
                        detail=detail,
                        name=people[names[k]]["name"] if k in names else None,
                        reason=reasons.get(k, "accepted" if k in names else "low"),
                        seconds=sum(b - a for a, b in turns),
                        intervals=turns[:3],
                    )
                )
            result[variant] = dict(
                counts=[
                    row["initial"],
                    row["reviewed"],
                    row["refined"],
                    len(groups),
                    len(before["speakers"]),
                    len(after["speakers"]),
                ],
                duration=dict(duration),
                groups=groups,
            )
            print(variant, result[variant]["counts"], flush=True)
    corpus.save(
        ROOT / "private.json",
        dict(
            job=job,
            selected=len(selected),
            available=len(people),
            usable=len(entries),
            results=result,
            cutoff=seal["policy"]["cutoff"],
            excluded=[
                dict(name=p["name"], seconds=[s.get("duration") for s in p["samples"]])
                for p in people.values()
                if p["id"] not in extra
            ],
        ),
    )


if __name__ == "__main__":
    os.umask(0o077)
    import logging

    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser()
    parser.add_argument("job")
    parser.add_argument("--base-url", default="http://127.0.0.1:20810")
    args = parser.parse_args()
    key = os.getenv("AUDIO_INTEL_API_KEY")
    with httpx.Client(
        base_url=args.base_url,
        headers={"Authorization": "Bearer " + key} if key else {},
        trust_env=False,
        timeout=60,
    ) as client:
        replay(client, args.job)
