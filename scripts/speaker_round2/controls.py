"""Speaker-pure control trials and repeated-seed diarization."""

from itertools import combinations
import time
from scripts.speaker_lab import corpus, metrics
from scripts.speaker_round2.acoustics import (
    ROOT,
    OLD,
    DEV,
    truth,
    check,
    load,
    measure,
    probes,
    pack,
    gallery,
)
from scripts.speaker_lab.evaluate import gallery as templates


def solo(turns):
    """Half-open intervals, including overlapping annotations by the same person."""
    from collections import Counter, defaultdict

    events = defaultdict(Counter)
    for a, b, s in turns:
        events[a][s] += 1
        events[b][s] -= 1
    result = []
    active = Counter()
    start = 0
    for end in sorted(events):
        if len(active) == 1:
            person = next(iter(active))
            if result and result[-1][2] == person and result[-1][1] == start:
                result[-1][1] = end
            else:
                result.append([start, end, person])
        active += events[end]
        start = end
    people = sorted({s for a, b, s in turns})
    return [[a, b, people.index(s)] for a, b, s in result]


def oracle(name, root):
    path = ROOT / f"{name}.oracle.706.json"
    if path.exists():
        return
    turns = solo(truth(name))
    row = dict(turns=turns, excluded=[])
    src = root / f"{name}.mono.wav"
    audio = corpus.read(src if src.exists() else root / f"{name}.wav")
    enhanced = root / f"{name}.enh.wav"
    refs = templates(gallery(name)[1])
    row["clips"] = pack(probes(audio, enhanced if enhanced.exists() else None, row, refs))
    corpus.save(path, row)


def stability(name):
    stats = {}
    for mode in ["A", "B", "new"]:
        runs = []
        for seed in range(706, 711):
            check()
            if seed != 706:
                measure(name, [mode], seed)
            path = ROOT / f"{name}.{mode}.{seed}.json"
            while not path.exists():
                check()
                time.sleep(5)
            runs.append(load(path)["turns"])
        agreement = []
        for a, b in combinations(runs, 2):
            grid = metrics.table(a, b)[2]
            agreement.append(metrics.align(grid[1:, 1:])[0] / max(1, int(grid.sum() - grid[0, 0])))
        stats[mode] = dict(counts=[len({r[2] for r in turns}) for turns in runs], agreement=min(agreement))
    corpus.save(ROOT / f"{name}.stability.json", stats)


if __name__ == "__main__":
    for n in DEV:
        check()
        oracle(n, OLD)
    stability("val60")
