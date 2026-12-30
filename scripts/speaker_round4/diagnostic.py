"""Controlled paired background and duration controls, not used in ranking."""

from collections import defaultdict

import numpy as np

from asr import verification as v
from asr.enhancement import load_denoiser
from scripts.speaker_lab import corpus as c
from scripts.speaker_lab import features
from scripts.speaker_round2.encoder import embedding
from scripts.speaker_round4.common import ROOT, check, save
from scripts.speaker_round4.extract import high


def rank(g, q):
    scores = np.stack(q) @ np.stack(g).T
    return dict(
        errors=int(sum(scores.argmax(1) != np.arange(len(g)))),
        target=float(np.diag(scores).mean()),
        impostor=float(np.where(np.eye(len(g)), -1, scores).max(1).mean()),
    )


def run():
    model = features.model()
    clean = load_denoiser()

    def encode(x):
        return v.encode(model, x)

    out = {}
    for scenario in ("clean", "fan", "impact", "room", "far", "codec"):
        for snr in [20] if scenario == "clean" else [20, 10, 0]:
            check()
            pool = defaultdict(list)
            for i in range(12):
                ref = c.read(c.ROOT / f"v{i}_1.wav", 0, 10)
                probe = np.concatenate([c.read(c.ROOT / f"v{i}_{j}.wav") for j in (2, 4, 5)])[:80000]
                room = i % 2
                a = c.effect(ref, np.random.default_rng(242 + i), scenario, snr, room)
                same = c.effect(probe, np.random.default_rng(420 + i), scenario, snr, room)
                other = c.effect(probe, np.random.default_rng(420 + i), scenario, snr, 1 - room)
                for k, convert in [
                    ("raw", encode),
                    ("hp", lambda x: encode(high(x))),
                    ("dn", lambda x: encode(clean(x))),
                    ("eres", embedding),
                ]:
                    pool[k].append([convert(x) for x in [a[:80000], same, other]])
                if snr == 20:
                    for length in [1, 3, 5, 10]:
                        if len(a) >= length * 16000:
                            pool[str(length)].append(
                                [encode(a[: length * 16000]), encode(same), encode(other)]
                            )
            out[f"{scenario}-{snr}"] = {
                k: [len(rows), rank(g, m), rank(g, o)]
                for k, rows in pool.items()
                if len(rows) > 1
                for g, m, o in [zip(*rows)]
            }
            print(scenario, snr, flush=True)
    save(ROOT / "noise.json", out)


if __name__ == "__main__":
    run()
