import numpy as np
from sklearn.linear_model import LogisticRegression

from scripts.speaker_lab import corpus as c
from scripts.speaker_round3.data import load
from scripts.speaker_round3.fetch import ROOT, check
from scripts.speaker_round3.measure import aggregate, separation
from scripts.speaker_round3.refine import inputs, light, neural

OLD = ROOT.parent / "splab2"


def train():
    xs = []
    ys = []
    for f in sorted(c.ROOT.glob("R*.truth.json")):
        n = f.name.split(".")[0]
        x = inputs(c.read(c.ROOT / f"{n}.wav"), np.load(c.ROOT / f"{n}.npz"))
        y = np.zeros((len(x), 10), bool)
        for a, b, s in load(f):
            y[round(a * 20) : round(b * 20), int(s) % 10] = True
        counts = y.sum(1)
        labels = np.minimum(counts, 2)
        transitions = (counts[:-1] == 1) & (counts[1:] == 1) & (y[:-1].argmax(1) != y[1:].argmax(1))
        for i in np.flatnonzero(transitions):
            labels[max(i - 2, 0) : i + 3] = 3
        xs.append(x)
        ys.append(labels)
    m = LogisticRegression(max_iter=500, class_weight={0: 1, 1: 1, 2: 2, 3: 10}, random_state=0).fit(
        np.vstack(xs), np.concatenate(ys)
    )
    c.save(ROOT / "detector.json", dict(weights=m.coef_.tolist(), bias=m.intercept_.tolist()))


def dev():
    from scripts.speaker_round2.acoustics import cluster

    train()
    detector = load(ROOT / "detector.json")
    scores = []
    for f in sorted(OLD.glob("*.truth.json")):
        check()
        n = f.name.split(".")[0]
        audio = c.read(OLD / f"{n}.wav")
        ref = load(f)
        a = load(OLD / f"{n}.B.706.json")
        cache = np.load(OLD / f"{n}.npz")
        dest = ROOT / f"{n}.fixed.json"
        if not dest.exists():
            c.save(dest, cluster(audio, cache, "fixed", 706)[0])
        b = load(dest)
        variants = dict(A=a, B=b, C=light(b, inputs(audio, cache), detector))
        for threshold in [0.35, 0.5, 0.65]:
            variants[str(threshold)] = neural(b, np.load(ROOT / f"{n}.frames.npy"), threshold)
        scores.append({k: separation(ref, v["turns"]) for k, v in variants.items()})
        print(n, flush=True)
    report = {k: aggregate([r[k] for r in scores]) for k in scores[0]}
    c.save(ROOT / "development.json", report)
    print(report)


if __name__ == "__main__":
    dev()
