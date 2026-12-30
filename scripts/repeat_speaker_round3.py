"""Private original and public repeated-seed replay. Never write back to a job."""

import logging
import os
import subprocess
import sys
import uuid
from collections import defaultdict
from itertools import combinations
from pathlib import Path

import httpx
import numpy as np

from asr import pipeline
from asr.enhancement import enhanced_speech_regions, merge_regions
from scripts.replay_speaker_trial import local_gallery
from scripts.speaker_lab import corpus as c
from scripts.speaker_lab import features, metrics
from scripts.speaker_round2 import acoustics as a
from scripts.speaker_round2.match import predict
from scripts.speaker_round3.trial import OLD, ROOT, check, load, validate, variants


def stability(rows):
    scores = []
    for left, right in combinations(rows, 2):
        g = metrics.table(left, right)[2]
        scores.append(metrics.align(g[1:, 1:])[0] / max(1, g.sum() - g[0, 0]))
    return dict(
        counts=[len({s for a, b, s in r}) for r in rows], agreement=float(min(scores))
    )


def fresh_frames(path):
    env = dict(
        os.environ,
        PYTHONPATH=os.pathsep.join([str(ROOT.resolve() / "extra"), os.getcwd()]),
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
    )
    name = uuid.uuid4().hex
    link = ROOT / f"{name}.wav"
    link.symlink_to(path.resolve())
    dest = ROOT / f"{name}.frames.npy"
    try:
        subprocess.run(
            [sys.executable, "-m", "scripts.speaker_round3.neural", str(link)],
            env=env,
            check=True,
        )
        return np.load(dest)
    finally:
        link.unlink(missing_ok=True)
        dest.unlink(missing_ok=True)


def original(client, job, seal):
    j = client.get("/api/v1/jobs/" + job).raise_for_status().json()
    req = j["request"]
    output = Path(req["input_path"]).parent.parent / "output"
    selected = set(req["voiceprint_person_ids"])
    people = {
        p["id"]: p
        for p in client.get("/api/v1/voiceprints/people")
        .raise_for_status()
        .json()["items"]
        if p["id"] in selected
    }
    _, entries, extra = local_gallery(client, people.values())
    src = output / "playback.wav"
    enh = output / "enhanced.wav"
    audio = c.read(src)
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
    chunks = [
        dict(s, language=j["result"]["language"]) for s in j["result"]["segments"]
    ]
    runs = []
    for i in range(5):
        check()
        rows = variants(audio, cache, fresh_frames(src), seal, 706 + i)
        out = {}
        for k in ("A", seal["winner"]):
            row = rows[k]
            clips = a.probes(audio, enh if enh.exists() else None, row, entries)
            intervals = [
                dict(start=b, end=e, speaker=f"Speaker_{p}") for b, e, p in row["turns"]
            ]
            data = dict(turns=row["turns"])
            for label, policy in [
                ("V2", None),
                ("ERes", load(OLD / "freeze.json")["policy"]),
            ]:
                names, reasons = predict(clips, entries, extra, policy)
                matches = {
                    f"Speaker_{p}": dict(person_id=s, name=people[s]["name"])
                    for p, s in names.items()
                }
                result = pipeline.assemble(
                    chunks,
                    intervals,
                    j["result"]["duration"],
                    True,
                    voiceprint_matches=matches,
                )
                duration = defaultdict(float)
                for s in result["segments"]:
                    duration[s["speaker_label"]] += s["end"] - s["start"]
                data[label] = dict(
                    duration=duration,
                    reasons=reasons,
                    points=[
                        [
                            p,
                            people[names[p]]["name"] if p in names else "",
                            reasons[p],
                            sorted(
                                [[b, e] for b, e, t in row["turns"] if t == p],
                                key=lambda v: v[0] - v[1],
                            )[:2],
                        ]
                        for p in sorted(reasons)
                    ],
                )
            out[k] = data
        runs.append(out)
        print(i, {k: len(r["V2"]["duration"]) for k, r in out.items()}, flush=True)
    summary = {k: stability([r[k]["turns"] for r in runs]) for k in runs[0]}
    for r in runs:
        for item in r.values():
            del item["turns"]
    c.save(
        ROOT / "private.json",
        dict(
            job=job,
            selected=len(selected),
            usable=len(entries),
            stability=summary,
            runs=runs,
        ),
    )


def public(n, root, seal):
    src = root / f"{n}.wav"
    audio = c.read(src)
    with np.load(root / f"{n}.npz") as data:
        cache = {k: data[k] for k in ("bounds", "raw", "vad")}
    results = defaultdict(list)
    for seed in range(706, 711):
        check()
        for k, r in variants(audio, cache, fresh_frames(src), seal, seed).items():
            results[k].append(r["turns"])
    c.save(
        ROOT / f"{n}.stability.json",
        {k: stability(rows) for k, rows in results.items()},
    )


if __name__ == "__main__":
    seal = validate()
    if len(sys.argv) > 1:
        logging.getLogger("httpx").setLevel(logging.WARNING)
        token = os.environ.get("AUDIO_INTEL_API_KEY")
        with httpx.Client(
            base_url=sys.argv[2],
            headers={"Authorization": "Bearer " + token} if token else {},
            timeout=60,
            trust_env=False,
        ) as client:
            original(client, sys.argv[1], seal)
    else:
        for n, root in [("val60", c.ROOT), ("L_R003S01C02", OLD)]:
            if not (ROOT / f"{n}.stability.json").exists():
                public(n, root, seal)
