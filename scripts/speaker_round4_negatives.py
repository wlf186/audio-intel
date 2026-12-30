"""Additional background-only challenge, independent of candidate selection."""

from collections import Counter

import numpy as np
from scipy.signal import lfilter

from asr import pipeline
from scripts.speaker_lab import evaluate
from scripts.speaker_round2 import acoustics
from scripts.speaker_round4.common import ROOT, check, load, save
from scripts.speaker_round4.names import identify, refs


def run():
    policies = {"N1", *load(ROOT / "freeze.json")["winners"].values()}
    templates, extra, _, _ = refs("stress03")
    entries = evaluate.gallery(templates)
    assert entries
    counts = Counter()
    for seed in range(24):
        check()
        rng = np.random.default_rng(seed)
        x = lfilter([1], [1, [-0.98, -0.5, 0.62][seed % 3]], rng.normal(size=16000 * 12))
        if seed % 2:
            x[::4000] *= 20
        x += np.sin(np.arange(len(x)) * 0.02)
        x = np.clip(0.06 * x / x.std(), -0.99, 0.99).astype("float32")
        segments = pipeline.run_vad(x, 16000)
        counts["trials"] += 1
        counts["vad_positive"] += int(bool(segments))
        # Force speech boundaries even for VAD rejects to challenge each verifier.
        row = dict(turns=[[0, 12, 0]], excluded=[])
        clips = acoustics.probes(x, None, row, entries)
        for policy in policies:
            counts[policy] += int(bool(identify(clips, entries, extra, policy)[0]))
    save(ROOT / "negatives.json", dict(counts))


if __name__ == "__main__":
    run()
