"""Paired blind replay. Inputs to the predictors contain no annotation tables."""

import hashlib
import sys
import time
from pathlib import Path

import numpy as np

from scripts.speaker_lab import corpus as c
from scripts.speaker_lab import evaluate, metrics
from scripts.speaker_round2 import acoustics as a
from scripts.speaker_round2.match import predict
from scripts.speaker_round2.trial import digest
from scripts.speaker_round3.data import load
from scripts.speaker_round3.fetch import ROOT, check
from scripts.speaker_round3.measure import aggregate, separation
from scripts.speaker_round3.refine import inputs, light, neural

OLD = ROOT.parent / "splab2"
MODES = "ABCD"


def checksum():
    h = hashlib.sha256(digest(load(OLD / "freeze.json")["policy"]).encode())
    for p in [
        *sorted(Path(__file__).parent.glob("*.py")),
        Path(__file__).parent / "audio_intel/model_manifest.json",
        ROOT / "detector.json",
        ROOT / "development.json",
    ]:
        h.update(p.read_bytes())
    return h.hexdigest()


def freeze():
    dev = load(ROOT / "development.json")
    t = min(["0.35", "0.5", "0.65"], key=lambda k: dev[k]["der"])
    win = min(["B", "C", t], key=lambda k: dev[k]["der"])
    if (ROOT / "freeze.json").exists():
        raise RuntimeError("Already frozen")
    c.save(ROOT / "freeze.json", dict(hash=checksum(), threshold=float(t), winner="D" if t == win else win))


def validate():
    seal = load(ROOT / "freeze.json")
    if checksum() != seal["hash"]:
        raise RuntimeError("Code changed since selection")
    return seal


def refs(n):
    files = sorted(ROOT.glob(f"{n}_*_*.wav"))
    # Distinct development voices make up a competing gallery.
    files += sorted(c.ROOT.glob("R*_M*_*_0.wav"))[:16]
    from collections import defaultdict

    from asr.verification import unit

    people = defaultdict(list)
    for f in files:
        s = f.stem.split("_")[-2]
        key = "absent-" + s if f.parent == c.ROOT else s
        people[key].append(f)
    groups = []
    extra = {}
    for name, paths in people.items():
        rows = []
        second = []
        for path in paths:
            item = a.reference(path, 0, None)
            if item and item[1] is not None:
                _, v, tag, z = item
                rows.append((dict(id=path.stem, source_job_id=n), v, dict(signal=tag)))
                second.append(z)
        if rows:
            groups.append((dict(id=name, name=name), rows))
            extra[name] = unit(np.mean(second, 0))
    return groups, extra, set(people)


def identification(ref, row, audio, enh, templates):
    groups, extra, known = templates
    entries = evaluate.gallery(groups)
    if not entries:
        raise ValueError("Empty gallery")
    clips = a.probes(audio, enh, row, entries)
    table = metrics.table(ref, row["turns"])
    out = {}
    for key, rule in [("V2", None), ("ERes", load(OLD / "freeze.json")["policy"])]:
        names, _ = predict(clips, entries, extra, rule)
        stats = metrics.identity(table, known, names)
        for i, s in enumerate(table[0]):
            if s not in known:
                continue
            reduced = evaluate.gallery(groups, s)
            g, _ = predict(clips, reduced, extra, rule)
            m = table[2][1:, 1:]
            counts = [
                m[:, [j for j, k in enumerate(table[1]) if g.get(k) == target]].sum(1)
                for target in set(g.values())
            ]
            stats["fa"] += int(any(2 * v[i] > v.sum() for v in counts))
            stats["unknown"] += 1
        out[key] = stats
    return out


def variants(audio, cache, frames, seal, seed=706):
    baseline = a.cluster(audio, cache, "B", seed)[0]
    fixed = a.cluster(audio, cache, "fixed", seed)[0]
    return dict(
        A=baseline,
        B=fixed,
        C=light(fixed, inputs(audio, cache), load(ROOT / "detector.json")),
        D=neural(fixed, frames, seal["threshold"]),
    )


def run(n, seal):
    dest = ROOT / f"{n}.scores.json"
    if dest.exists():
        if load(dest)["hash"] != seal["hash"]:
            raise RuntimeError("Incompatible cache")
        return
    check()
    audio = c.read(ROOT / f"{n}.wav")
    enh = ROOT / f"{n}.enh.wav"
    start = 101 if n.startswith("MTG") else 361 if n.startswith("R") else 0
    with np.load(ROOT / f"{n}.npz") as cache:
        cases = variants(audio, cache, np.load(ROOT / f"{n}.frames.npy"), seal)
    ref = load(ROOT / f"{n}.truth.json")
    templates = refs(n)
    result = dict(hash=seal["hash"])
    for k, row in cases.items():
        t = row["turns"]
        summary = separation(ref, t)
        summary["turns"] = t
        if k in ("A", seal["winner"]):

            def cut(seq):
                return [[max(start, l), r, i] for l, r, i in seq if r > start]

            summary["names"] = identification(
                cut(ref), dict(row, turns=cut(t)), audio, enh if enh.exists() else None, templates
            )
        result[k] = summary
    c.save(dest, result)
    print(n, flush=True)


def report(names, winner):
    cases = [load(ROOT / f"{n}.scores.json") for n in names]
    result = {}
    for group, items in [
        ("all", cases),
        ("large", [r for r in cases if r["A"]["speakers"] >= 6]),
        ("small", [r for r in cases if r["A"]["speakers"] < 6]),
    ]:
        if not items:
            continue
        result[group] = {k: aggregate([r[k] for r in items]) for k in MODES}
        for k in ["A", winner]:
            result[group][k]["names"] = {
                p: metrics.ratios([r[k]["names"][p] for r in items]) for p in ["V2", "ERes"]
            }
    return result


if __name__ == "__main__":
    if sys.argv[1] == "freeze":
        freeze()
    else:
        seal = validate()
        for f in sorted(ROOT.glob(sys.argv[1] + "*.truth.json"))[int(sys.argv[2]) :: int(sys.argv[3])]:
            n = f.name.split(".")[0]
            while not all((ROOT / f"{n}.{suffix}").exists() for suffix in ("npz", "frames.npy")):
                check()
                time.sleep(4)
            run(n, seal)
