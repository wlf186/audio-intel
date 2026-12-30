import re
import sys
import time

import numpy as np

from scripts.speaker_lab import corpus, metrics
from scripts.speaker_round2.controls import solo
from scripts.speaker_round3.measure import aggregate, separation
from scripts.speaker_round4.common import OLD, ROOT, check, ids, load, save
from scripts.speaker_round4.separate import GRID, infer, segments, spectral


def reference(n, original=False):
    f = ROOT / "AliMeeting/Test_Ali_far" / (n + ".rttm")
    if original or not f.exists():
        return load(ROOT / (n + ".truth.json"))
    result = []
    for line in f.read_text().splitlines():
        w = line.split()
        a = float(w[3])
        result.append([a, a + float(w[4]), re.search(r"(\d+)$", w[7])[1]])
    assert {s for a, b, s in result} == {s for a, b, s in reference(n, True)}
    return sorted(result)


def cases():
    return [
        ids("mix")[::2],
        load(OLD / "notsofar.json")[::6],
        sorted(p.stem for p in (ROOT / "AliMeeting/Test_Ali_far").glob("*.rttm"))[::4],
        ids("L_")[:4],
    ]


def data(n):
    z = dict(np.load(ROOT / (n + ".npz")))
    f = ROOT / (n + ".extra.npz")
    e = dict(np.load(f)) if f.exists() else {}
    return corpus.read(ROOT / (n + ".wav")), z, e, np.load(ROOT / (n + ".frames.npy"))


def score(ref, t):
    r = separation(ref, t)
    return {k: (v.item() if isinstance(v, np.generic) else v) for k, v in r.items()}


def run(n):
    out = ROOT / (n + ".dev.json")
    if out.exists():
        return
    while not (ROOT / (n + ".extra.npz")).exists():
        check()
        time.sleep(4)
    ref = reference(n)
    x, z, e, p = data(n)
    cache = {}
    result = {}
    for k in ["A", "B", "E", "D50", "D35"] + GRID:
        check()
        pred = infer(k, x, z, e, p, memo=cache)
        t = pred["turns"]
        result[k] = score(ref, t)
        result[k]["original_der"] = score(reference(n, True), t)["der"]
        if k == "B":
            result[k]["stages"] = [pred[q] for q in ("initial", "reviewed", "refined")] + [
                len({s for a, b, s in t})
            ]
            # Isolate missed/extra activity without supplying speaker IDs.
            table = metrics.table(ref, t)
            g = table[2]
            result[k]["oracle_activity_residual"] = float(
                1 - metrics.align(g[1:, 1:])[0] / max(1, g[1:, 1:].sum())
            )
    labels = spectral(z["raw"], count=len(set(q[2] for q in ref)))
    result["count"] = score(ref, segments(z["bounds"], labels, 0.35))
    from audio_intel.gpu import gpu_lease
    from scripts.speaker_round4.extract import windows

    spans = solo(ref)
    with gpu_lease():
        b, v = windows(x, [(a, b) for a, b, s in spans if b - a > 0.75], 1.5, 0.75, False)
    result["boundary"] = score(ref, segments(b, spectral(v), 0))
    save(out, result)
    print(n, flush=True)


def choose():
    sets = cases()
    rows = {n: load(ROOT / (n + ".dev.json")) for group in sets for n in group}
    result = {}
    for k in rows[next(iter(rows))]:
        rr = [aggregate([rows[n][k] for n in group]) for group in sets]
        result[k] = [round(sum(v["der"] for v in rr) / 4, 6), *[round(v["der"], 5) for v in rr]]
    print(sorted(result.items(), key=lambda x: x[1]))
    best = [min(GRID, key=result.get), "E", min(["D50", "D35"], key=result.get)]
    # Keep the best two distinct families, penalize stress regression.
    rank = lambda k: result[k][0] + max(0, result[k][1] - result["B"][1] - 0.01)
    save(ROOT / "screen.json", dict(der=result, finalists=sorted(best, key=rank)[:2]))


if __name__ == "__main__":
    if sys.argv[1] == "choose":
        choose()
    else:
        for n in sum(cases(), [])[int(sys.argv[1]) :: 2]:
            run(n)
