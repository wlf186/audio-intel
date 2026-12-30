"""Meeting-paired scoring. Preserve the speaker mapping for short runs."""

import numpy as np

from scripts.speaker_lab import metrics


def separation(reference, turns):
    t = metrics.table(reference, turns)
    s = metrics.separation(t)
    people, ids, grid, _, ref, hyp = t
    m = grid[1:, 1:]
    _, assignment = metrics.align(m)
    owner = np.array([-1] + [assignment.get(j, -2) for j in range(len(ids))])[hyp]
    active = np.where(ref.sum(0) == 1, ref.argmax(0), -1)
    edges = np.flatnonzero(np.diff(np.r_[-1, active, -1]))
    short = np.zeros((3, 3), dtype=int)
    for a, b in zip(edges, edges[1:]):
        if active[a] < 0 or b - a > 300:
            continue
        row = short[int(b - a > 70) + int(b - a > 150)]
        row[0] += b - a
        row[1] += int(np.sum((owner[a:b] != active[a]) & (hyp[a:b] > 0)))
        row[2] += int(np.sum(hyp[a:b] == 0))
    rare = found = 0
    for i in range(len(people)):
        duration = grid[1 + i].sum()
        if 0 < duration <= 3000:
            rare += 1
            found += int(np.any((m[i] * 2 >= duration) & (m[i] * 2 > m.sum(0))))
    s.update(rare=rare, found=found, short=short.tolist())
    return s


def aggregate(rows):
    short = np.sum([r["short"] for r in rows], axis=0)
    n = sum(r["rare"] for r in rows)
    found = sum(r["found"] for r in rows)
    return dict(
        n=len(rows),
        der=float(np.mean([r["der"] for r in rows])),
        mae=float(np.mean([r["count_error"] for r in rows])),
        rare=n,
        found=found,
        recall=found / n if n else None,
        short=short.tolist(),
        confusion=float(short[:2, 1].sum() / 100),
        accuracy=[1 - (e + l) / max(1, total) for total, e, l in short],
        errors=float(short[:2, 1:].sum() / 100),
    )
