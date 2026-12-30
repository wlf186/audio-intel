"""Seal after calibration. No references exposed to infer()."""

import hashlib
import sys
import time
from pathlib import Path

from scripts.speaker_lab import metrics
from scripts.speaker_round4.common import ROOT, check, ids, load, save
from scripts.speaker_round4.dev import cases, data, reference, score, solo
from scripts.speaker_round4.names import POLICIES, refs, score_names
from scripts.speaker_round4.separate import acoustics, infer


def digest():
    h = hashlib.sha256()
    for d in ["speaker_round4", "speaker_round3", "speaker_round2", "speaker_lab"]:
        p = Path("scripts") / d
        for f in sorted([*p.glob("*.py"), *p.glob("audio_intel/*.json")]):
            h.update(f.read_bytes())
    for p in [
        Path("asr/pipeline.py"),
        Path("asr/verification.py"),
        ROOT / "screen.json",
        ROOT / "selection.json",
        ROOT / "split.json",
    ]:
        h.update(p.read_bytes())
    return h.hexdigest()


def crop(seq, start):
    return [[max(a, start), b, s] for a, b, s in seq if b > start]


def trial(n, policies, suffix, seal):
    out = ROOT / f"{n}.{suffix}.json"
    if out.exists():
        assert load(out)["seal"] == seal
        return
    check()
    x, z, e, p = data(n)
    ref = reference(n)
    templates = refs(n)
    start = 101 if n.startswith("MTG") else 361 if n.startswith("R") else 0
    enh = ROOT / f"{n}.enh.wav"
    enh = enh if enh.exists() else None
    result = {"seal": seal}
    for k, choices in policies.items():
        check()
        if k == "A":
            row, centers = acoustics.cluster(x, z, "A", 706)
        else:
            row, centers = infer(k, x, z, e, p), None
        t = row["turns"]
        r = score(ref, t)
        r["turns"] = t
        if k.startswith("D"):
            r["overlap_frames"] = int(((p > int(k[1:]) / 100).sum(1) > 1).sum())
        s = dict(row, turns=crop(t, start))
        r["names"], r["predictions"] = score_names(crop(ref, start), s, x, enh, templates, choices, centers)
        result[k] = r
    if suffix == "cal" and not n.startswith("mix"):
        s = dict(turns=[[a, b, u] for a, b, u in solo(crop(ref, start))], excluded=[])
        result["oracle"] = score_names(crop(ref, start), s, x, enh, templates, ["N1"])[0]["N1"]
    save(out, result)
    print(n, flush=True)


def calibrate():
    modes = load(ROOT / "screen.json")["finalists"]
    rows = [load(ROOT / f"{n}.cal.json") for n in sum(cases(), [])]
    results = {}
    winners = {}
    for mode in modes:
        summary = {k: metrics.ratios([r[mode]["names"][k] for r in rows]) for k in POLICIES}

        def key(k):
            v = summary[k]
            return (
                max(0, 0.98 - (v["precision"] or 0)) + max(0, v["far"] - 0.01),
                -v["recall"],
                v["wrong_seconds"],
                k,
            )

        winners[mode] = min(POLICIES, key=key)
        results[mode] = summary
    save(ROOT / "selection.json", dict(winners=winners, scores=results))
    save(ROOT / "freeze.json", dict(hash=digest(), winners=winners))
    print(winners)


def heldout():
    return dict(
        english=load(ROOT / "notsofar.json"),
        chinese=ids("CN"),
        stress=ids("stress"),
        large=[n for n in ids("L_") + ids("S_") + ids("M_") if n not in cases()[-1]],
        small=sorted(
            p.stem for p in (ROOT / "AliMeeting/Test_Ali_far").glob("*.rttm") if p.stem not in cases()[2]
        ),
    )


if __name__ == "__main__":
    phase = sys.argv[1]
    if phase == "seal":
        calibrate()
        sys.exit()
    cal = phase == "cal"
    if cal:
        names = sum(cases(), [])
        policies = {k: POLICIES for k in load(ROOT / "screen.json")["finalists"]}
        seal = "dev"
    else:
        doc = load(ROOT / "freeze.json")
        seal = digest()
        assert doc["hash"] == seal
        names = load(ROOT / "split.json")["groups"][phase]
        policies = {
            "A": ["V1"],
            "B": ["N1"],
            **{k: list(dict.fromkeys(["N1", v])) for k, v in doc["winners"].items()},
        }
    for n in names[int(sys.argv[2]) :: int(sys.argv[3])]:
        while not all(
            (ROOT / f"{n}.{s}").exists()
            for s in ["npz", "frames.npy"]
            + (["extra.npz"] if set(policies) & {"E", "plain", "high", "long", "local"} else [])
        ):
            check()
            time.sleep(5)
        trial(n, policies, "cal" if cal else "blind", seal)
