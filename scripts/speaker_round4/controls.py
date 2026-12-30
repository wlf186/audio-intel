"""Separate acoustic controls from end-to-end ranking."""

import sys

import numpy as np

from asr import verification as v
from scripts.speaker_lab import corpus as c
from scripts.speaker_lab import evaluate, features
from scripts.speaker_round2.encoder import embedding
from scripts.speaker_round4.common import ROOT, check, load, save
from scripts.speaker_round4.names import identify


def devices():
    people = []
    extra = {}
    clips = {}
    for s in sorted(load(ROOT / "devices.json")):
        check()
        p = ROOT / f"vp{s}.wav"
        x = c.read(p)
        y = c.read(ROOT / f"q{s}.wav")
        _, z, tag = evaluate.reference(p, 0, None, None, 0)
        if z is None:
            continue
        people.append((dict(id=s, name=s), [(dict(id=s), z, dict(signal=tag))]))
        extra[s] = embedding(x[:96000])
        parts = np.array_split(y, len(y) // 48000)
        clips[s] = ([v.encode(features.model(), q) for q in parts], None, [embedding(q) for q in parts])
    policies = set(load(ROOT / "freeze.json")["winners"].values()) | {"N1"}
    out = {}
    for size in [5, 20, 50, 100]:
        results = {k: dict(known=0, unknown=0, accepted=0, correct=0, fa=0) for k in policies}
        for i, (p, _) in enumerate(people):
            s = p["id"]
            for known in [True, False]:
                block = (people[i:] + people[:i])[int(not known) :][:size]
                entries = evaluate.gallery(block)
                for k in policies:
                    m = identify({0: clips[s]}, entries, extra, k)[0]
                    v0 = results[k]
                    if known:
                        v0["known"] += 1
                        v0["correct"] += int(m.get(0) == s)
                        v0["accepted"] += int(bool(m))
                    else:
                        v0["unknown"] += 1
                        v0["fa"] += int(bool(m))
        out[size] = results
    save(ROOT / "cross.json", out)


def oracle():
    from audio_intel.gpu import gpu_lease
    from scripts.speaker_round4.dev import cases, reference, score
    from scripts.speaker_round4.extract import windows
    from scripts.speaker_round4.separate import segments, spectral

    res = {}
    for n in sum(cases(), []):
        check()
        ref = reference(n)
        merged = []
        for a, b, s in sorted(ref):
            if merged and merged[-1][1] >= a:
                merged[-1][1] = max(b, merged[-1][1])
            else:
                merged.append([a, b])
        x = c.read(ROOT / f"{n}.wav")
        with gpu_lease():
            bounds, z = windows(x, [(a, b) for a, b in merged if b > a], 1.5, 0.75, False)
        res[n] = score(ref, segments(bounds, spectral(z), 0.35))
    save(ROOT / "oracle.json", res)


if __name__ == "__main__":
    (oracle if sys.argv[1] == "oracle" else devices)()
