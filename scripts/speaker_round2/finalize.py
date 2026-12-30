"""Score sealed blind trials as their acoustic measurements become available."""

import time
from scripts.speaker_lab import corpus
from scripts.speaker_round2.acoustics import ROOT, DEV, check, load
from scripts.speaker_round2.score import score, assess
from scripts.speaker_round2.controls import stability, oracle
from scripts.speaker_round2.trial import digest, compare


def run():
    seal = load(ROOT / "freeze.json")
    policy = seal["policy"]
    if seal["hash"] != digest(policy):
        raise ValueError("Trial changed")
    done = set()
    while len(done) < 23:
        check()
        for p in sorted(ROOT.glob("*.npz")):
            n = p.stem
            if n in done or not (ROOT / f"{n}.new.706.json").exists():
                continue
            score([n], {"winner": policy})
            if n == "Bed005" and not (ROOT / "Bed005.stability.json").exists():
                stability(n)
            done.add(n)
        if len(done) < 23:
            time.sleep(10)
    while not (ROOT / "val60.stability.json").exists() or not (ROOT / "val60.scores.json").exists():
        check()
        time.sleep(10)
    compare()
    results = {}
    for n in DEV + ["Bed005", "M_R003S01C01"]:
        check()
        if n not in DEV:
            oracle(n, ROOT)
        results[n] = [assess(n, "oracle", rule) for rule in (None, policy)]
    corpus.save(ROOT / "controls.json", results)


if __name__ == "__main__":
    run()
