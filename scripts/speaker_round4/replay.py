"""Read-only private regression. One shared feature pass for identical PCM."""

import os
import subprocess
import sys
import uuid
from collections import defaultdict
from pathlib import Path

import httpx
import numpy as np

from asr import pipeline
from asr.enhancement import enhanced_speech_regions, merge_regions
from audio_intel.gpu import gpu_lease
from scripts.repeat_speaker_round3 import stability
from scripts.replay_speaker_trial import local_gallery
from scripts.speaker_lab import corpus, features
from scripts.speaker_round4.common import OLD, ROOT, check, load, save
from scripts.speaker_round4.dev import data
from scripts.speaker_round4.extract import high, windows
from scripts.speaker_round4.names import identify
from scripts.speaker_round4.separate import acoustics, infer
from scripts.speaker_round4.trial import digest


def fresh(path):
    name = "tmp" + uuid.uuid4().hex
    link = ROOT / (name + ".wav")
    dest = ROOT / (name + ".frames.npy")
    link.symlink_to(path.resolve())
    try:
        env = dict(
            os.environ,
            PYTHONPATH=os.pathsep.join([str(OLD.resolve() / "extra"), os.getcwd()]),
            HF_HUB_OFFLINE="1",
        )
        subprocess.run(
            [
                sys.executable,
                "-c",
                'from scripts.speaker_round3 import neural as n;from scripts.speaker_round4.common import ROOT,check;n.check=check;n.ROOT=ROOT\nwith n.gpu_lease():n.run([__import__("sys").argv[1]])',
                str(link),
            ],
            env=env,
            check=True,
        )
        return np.load(dest)
    finally:
        link.unlink(missing_ok=True)
        dest.unlink(missing_ok=True)


def inputs(src, enh, modes):
    audio = corpus.read(src)
    with features.store(src) as store:
        raw = pipeline.run_vad(store, 16000)
        vad = merge_regions(raw, enhanced_speech_regions(enh)) if enh else raw
        desc = features.speaker_windows(store, vad)
        z = dict(
            bounds=np.array([w[:2] for w in desc]),
            vad=np.array([[r["start"], r["end"]] for r in vad]),
            raw=features.windows(store, desc),
        )
    e = {}
    for key, d, step in [
        ("adv", 1.5, 0.75),
        ("long", 2, 1),
        ("short", 0.75, 0.375),
        ("plain", 1.5, 0.75),
        ("high", 1.5, 0.75),
    ]:
        if dict(adv="E", short="local").get(key, key) not in modes:
            continue
        regions = np.array([[r["start"], r["end"]] for r in raw]) if key in ("plain", "adv") else z["vad"]
        with gpu_lease():
            e[key + "b"], e[key] = windows(
                high(audio) if key == "high" else audio, regions, d, step, key == "adv"
            )
    if "enhanced" in modes:
        if enh:
            with features.store(enh) as store:
                z["enhanced"] = features.windows(store, desc)
        else:
            z["enhanced"] = z["raw"]
    return audio, z, e


def run(client, jobs, modes):
    records = [client.get("/api/v1/jobs/" + j).raise_for_status().json() for j in jobs]
    allpeople = client.get("/api/v1/voiceprints/people").raise_for_status().json()["items"]
    people = {
        p["id"]: p
        for p in allpeople
        if any(p["id"] in r["request"]["voiceprint_person_ids"] for r in records)
    }
    _, entries, second = local_gallery(client, people.values())
    output = Path(records[-1]["request"]["input_path"]).parent.parent / "output"
    src = output / "playback.wav"
    enh = output / "enhanced.wav"
    import filecmp

    assert all(
        filecmp.cmp(
            src, Path(r["request"]["input_path"]).parent.parent / "output/playback.wav", shallow=False
        )
        for r in records
    )
    enh = enh if enh.exists() else None
    x, z, e = inputs(src, enh, modes)
    runs = defaultdict(list)
    tracks = defaultdict(list)
    for seed in range(706, 711):
        check()
        probs = fresh(src) if any(k.startswith("D") for k in modes) else None
        for k, policy in modes.items():
            row = infer(k, x, z, e, probs, seed)
            t = row["turns"]
            tracks[k].append(t)
            clips = acoustics.probes(x, enh, row, entries)
            for j, r in zip(jobs, records):
                chosen = r["request"]["voiceprint_person_ids"]
                gallery = [a for a in entries if a[0]["id"] in chosen]
                names, why = identify(clips, gallery, second, policy)
                matches = {
                    f"Speaker_{p}": dict(person_id=s, name=people[s]["name"], note=people[s].get("note"))
                    for p, s in names.items()
                }
                parts = [dict(s, language=r["result"]["language"]) for s in r["result"]["segments"]]
                result = pipeline.assemble(
                    parts,
                    [dict(start=a, end=b, speaker=f"Speaker_{s}") for a, b, s in t],
                    r["result"]["duration"],
                    True,
                    voiceprint_matches=matches,
                )
                duration = defaultdict(float)
                for s in result["segments"]:
                    duration[s["speaker_label"]] += s["end"] - s["start"]
                runs[j].append(
                    dict(
                        mode=k,
                        seed=seed,
                        policy=policy,
                        raw=len(set(v[2] for v in t)),
                        display=duration,
                        reasons=why,
                        selected=len(chosen),
                        excluded=[
                            people[a]["name"]
                            for a in chosen
                            if a in people and a not in [g[0]["id"] for g in gallery]
                        ],
                        positions={
                            s: sorted([[a, b] for a, b, l in t if l == s], key=lambda ab: ab[0] - ab[1])[:2]
                            for s in why
                        },
                    )
                )
            save(ROOT / "private.json", runs)
            print(k, seed, flush=True)
    return {k: stability(v) for k, v in tracks.items()}


if __name__ == "__main__":
    doc = load(ROOT / "freeze.json")
    assert doc["hash"] == digest()
    modes = dict(B="N1", **doc["winners"])
    out = {}
    with httpx.Client(
        base_url=sys.argv[1],
        headers={"Authorization": "Bearer " + os.environ.get("AUDIO_INTEL_API_KEY", "")}
        if os.environ.get("AUDIO_INTEL_API_KEY")
        else {},
        trust_env=False,
        timeout=90,
    ) as client:
        out["private"] = run(client, sys.argv[2:], modes)
    for n in ["L_R003S01C02", "val60"]:
        path = ROOT if n != "val60" else corpus.ROOT
        src = path / (n + ".wav")
        if n == "val60":
            enh = path / (n + ".enh.wav")
            x, z, e = inputs(src, enh if enh.exists() else None, modes)
        else:
            x, z, e, _ = data(n)
        out[n] = {}
        for k in modes:
            out[n][k] = stability(
                [
                    infer(k, x, z, e, fresh(src) if k.startswith("D") else None, seed)["turns"]
                    for seed in range(706, 711)
                ]
            )
    save(ROOT / "repeat.json", out)
