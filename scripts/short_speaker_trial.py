"""Isolated sensitivity analysis. Use only development meetings and frozen operating points."""

from functools import lru_cache
import soundfile as sf
import numpy as np
from scripts.speaker_round2.acoustics import ROOT, DEV, sources, load, check, embedding
from scripts.speaker_round2.score import sample
from scripts.speaker_round2.match import predict
from scripts.speaker_lab import corpus, metrics
from asr.verification import encode
from scripts.speaker_lab.features import model


@lru_cache(512)
def vectors(path, seconds):
    x = corpus.read(path, 0, seconds)
    return encode(model(), x), embedding(x)


def run():
    policy = load(ROOT / "freeze.json")["policy"]
    report = {}
    for seconds in (1, 1.5, 1.96, 2, 3, 5):
        main = []
        for n in DEV:
            check()
            _, t, clips = sample(n, "B")
            entries = []
            extra = {}
            for person, rows in sources(n).items():
                path = max((p for p, _, _ in rows), key=lambda p: sf.info(p).frames)
                if sf.info(path).duration < 5:
                    continue
                cam, eres = vectors(path, seconds)
                entries.append(({"id": person}, cam, np.stack([cam]), True))
                extra[person] = eres
            guesses, _ = predict(clips, entries, extra, policy)
            stats = metrics.identity(t, extra, guesses)
            for i, s in enumerate(t[0]):
                if s not in extra:
                    continue
                subset = [v for v in entries if v[0]["id"] != s]
                g, _ = predict(clips, subset, extra, policy)
                grid = t[2][1:, 1:]
                totals = [
                    grid[:, [j for j, k in enumerate(t[1]) if g.get(k) == person]].sum(1)
                    for person in set(g.values())
                ]
                stats["fa"] += int(any(v[i] > v.sum() / 2 for v in totals))
                stats["unknown"] += 1
            main.append(stats)
        report[str(seconds)] = metrics.ratios(main)
        print(seconds, report[str(seconds)])
    corpus.save(ROOT / "short.json", report)


if __name__ == "__main__":
    run()
