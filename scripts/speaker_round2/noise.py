"""Controlled counterfactual. Never use probe identity when ranking."""

import numpy as np
from asr.enhancement import load_denoiser
from asr.verification import encode
from scripts.speaker_lab.corpus import ROOT as OLD, read, effect, save
from scripts.speaker_lab.features import model
from scripts.speaker_round2.encoder import embedding
from scripts.speaker_round2.data import ROOT, check


def experiment():
    rooms = np.random.default_rng(123).permutation(24) % 2
    denoise = load_denoiser()
    results = {}
    for snr in (20, 10, 0):
        vectors = []
        for i, room in enumerate(rooms):
            check()
            ref = read(OLD / f"v{i}_1.wav", 0, 5)
            x = np.concatenate([read(OLD / f"v{i}_{j}.wav") for j in (2, 4, 5)])[:80000]
            values = []
            for samples, seed, r in [(ref, 800 + i, room), (x, 900 + i, room), (x, 900 + i, 1 - room)]:
                signal = effect(samples, np.random.default_rng(seed), "fan", snr, r)
                cleaned = denoise(signal)
                values.append(
                    [encode(model(), signal), embedding(signal), encode(model(), cleaned), embedding(cleaned)]
                )
            vectors.append(values)
        gallery, same, changed = np.array(vectors).transpose(1, 2, 0, 3)
        for label, probe in [("same", same), ("changed", changed)]:
            scores = probe @ gallery.transpose(0, 2, 1)
            mean = scores.mean(0)
            adjusted = mean - np.median(mean, axis=0) * 0.5
            for name, s in zip(
                ["cam", "eres", "clean_cam", "clean_eres", "fusion", "normalized"], [*scores, mean, adjusted]
            ):
                err = int((s.argmax(1) != np.arange(len(rooms))).sum())
                results.setdefault(name, {}).setdefault(label, []).append(err)
        print(snr, results)
    save(ROOT / "paired.json", results)


if __name__ == "__main__":
    experiment()
