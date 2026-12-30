"""Seal the operating point before evaluating any held-out identity scores."""

import hashlib
import json
from pathlib import Path
import sys
import numpy as np

from scripts.speaker_lab import corpus
from scripts.speaker_round2.acoustics import ROOT, SIM, BED, load
from scripts.speaker_round2.score import summary, score
from scripts.speaker_round2.accept import reasons


def digest(policy):
    h = hashlib.sha256(json.dumps(policy, sort_keys=True).encode())
    for directory in ("scripts/speaker_lab", "scripts/speaker_round2", "asr", "audio_intel"):
        for path in sorted(Path(directory).glob("*.py")):
            h.update(path.read_bytes())
    for path in ["scripts/speaker_round2/audio_intel/model_manifest.json", "audio_intel/model_manifest.json"]:
        h.update(Path(path).read_bytes())
    return h.hexdigest()


def freeze():
    if (ROOT / "freeze.json").exists():
        raise ValueError("Already frozen")
    policies = load(ROOT / "calibration.json")
    # Decide using the held-out predictions from the two cross-corpus folds.
    chosen = min(
        policies.values(),
        key=lambda p: (p["cv_errors"], -p["cv_correct"], ["cam", "eres", "fusion"].index(p["branch"])),
    )
    stamp = dict(policy=chosen, hash=digest(chosen))
    corpus.save(ROOT / "freeze.json", stamp)
    print(stamp)


def aggregate(rows):
    return {k: summary([r[k] for r in rows]) for k in "ABCDE"}


def compare():
    seal = load(ROOT / "freeze.json")
    policy = seal["policy"]
    if digest(policy) != seal["hash"]:
        raise ValueError("Sealed inputs changed")
    names = sorted(p.stem for p in ROOT.glob("*.npz"))
    if len(names) != 23 or not set(BED[2:]).issubset(names):
        raise ValueError("Incomplete blind set")
    records = score(names, {"winner": policy})

    def select(r, key):
        return {k: r[k if k in "ABC" else k + "_" + key] for k in "ABCDE"}

    rows = [select(r, "winner") for r in records.values()]
    sim = [select(load(ROOT / f"{n}.scores.json"), policy["branch"]) for n in SIM]
    groups = {
        "all": aggregate(rows),
        "mandarin": aggregate([r for r in rows if r["A"]["name"] not in BED]),
        "cross": aggregate([r for r in rows if r["A"]["name"] in BED]),
        "large": aggregate([r for r in rows if r["A"]["speakers"] >= 6]),
        "small": aggregate([r for r in rows if r["A"]["speakers"] < 6]),
        "clean": aggregate([r for r in sim if int(r["A"]["name"][-2:]) % 6 == 0]),
        "sim": aggregate(sim),
    }
    repeats = [load(ROOT / f"{name}.stability.json") for name in ["val60", "Bed005"]]
    errors = reasons(groups, repeats)
    rng = np.random.default_rng(20261228)
    deltas = {}
    for key in "CDE":
        values = []
        for i in range(500):
            subset = [rows[j] for j in rng.integers(0, len(rows), len(rows))]
            b, x = [summary([r[k] for r in subset]) for k in ("B", key)]
            values.append([x[m] - b[m] for m in ("der", "recall", "far")])
        deltas[key] = np.percentile(values, [2.5, 97.5], axis=0).tolist()
    corpus.save(ROOT / "report.json", dict(groups=groups, repeats=repeats, failed=errors, intervals=deltas))
    print(errors)


if __name__ == "__main__":
    (freeze if sys.argv[1] == "freeze" else compare)()
