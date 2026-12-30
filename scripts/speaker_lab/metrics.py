"""Centisecond contingency tables. Score identity by literal ID, never remap names."""
from collections import Counter

import numpy as np
from scipy.optimize import linear_sum_assignment


def table(truth, turns):
    speakers = sorted({s for a, b, s in truth})
    length = 1+round(max(t[1] for t in truth+turns)*100)
    ids = sorted({s for a, b, s in turns})
    ref = np.zeros((len(speakers), length), dtype=bool)
    hyp = np.zeros(length, dtype=int)
    for a, b, s in truth:
        ref[speakers.index(s), max(0, round(a*100)):round(b*100)] = True
    for a, b, s in turns:
        hyp[round(a*100):round(b*100)] = ids.index(s)+1
    count = ref.sum(0)
    valid = count <= 1
    bins = (ref.argmax(0)+1)*(count > 0)*(len(ids)+1)+hyp
    grid = np.bincount(bins[valid], minlength=(len(speakers)+1)*(len(ids)+1)).reshape(len(speakers)+1, -1)
    overlap = int(np.sum(np.maximum(count-1, 0)))
    return speakers, ids, grid, overlap, ref, hyp


def align(m):
    rows, cols = linear_sum_assignment(-m)
    return int(m[rows, cols].sum()), dict(zip(cols.tolist(), rows.tolist()))


def separation(t):
    speakers, ids, grid, overlap, ref, hyp = t
    m = grid[1:, 1:]
    correct, mapping = align(m)
    speech = int(grid[1:].sum())
    miss, false = int(grid[1:, 0].sum()), int(grid[0, 1:].sum())
    errors = speech-correct+false
    denom = int(ref.sum())
    full = np.array([[np.sum(r & (hyp == k+1)) for k in range(len(ids))] for r in ref])
    total_correct, _ = align(full)
    return dict(der=errors/max(1, speech), full_der=(denom-total_correct+false)/max(1, denom),
                count_error=abs(len(speakers)-len(ids)), speakers=len(speakers), predicted=len(ids),
                missed=miss/100, false_alarm=false/100, confusion=(speech-correct-miss)/100,
                excess_overlap=overlap/100, merge_loss=int(m.sum()-m.max(0).sum())/100,
                split_loss=int(m.sum()-m.max(1).sum())/100)


def identity(t, gallery, names):
    people, ids, grid = t[:3]
    m = grid[1:, 1:]
    by_name = {}
    for j, label in enumerate(ids):
        name = names.get(label)
        if name is not None:
            by_name[name] = by_name.get(name, 0)+m[:, j]
    c = Counter(accepted=len(by_name), correct=0, known=0, unknown=0, fa=0,
                named_frames=0, right_frames=0, known_frames=0)
    for name, total in by_name.items():
        hit = int(total[people.index(name)]) if name in people else 0
        c['correct'] += int(hit > total.sum()/2)
        c['named_frames'] += int(total.sum())
        c['right_frames'] += hit
    for i, s in enumerate(people):
        if s in gallery:
            c['known'] += 1
            c['known_frames'] += int(grid[i+1].sum())
        else:
            c['unknown'] += 1
            c['fa'] += int(any(v[i] > v.sum()/2 for v in by_name.values()))
    return dict(c, final_count=len(by_name)+sum(k not in names for k in ids))


def ratios(rows):
    sums = Counter()
    for r in rows:
        sums.update(r)
    def ratio(a, b):
        return sums[a]/sums[b] if sums[b] else None
    return dict(precision=ratio('correct', 'accepted'), recall=ratio('correct', 'known'),
                far=ratio('fa', 'unknown'), time_precision=ratio('right_frames', 'named_frames'),
                time_recall=ratio('right_frames', 'known_frames'),
                wrong_seconds=(sums['named_frames']-sums['right_frames'])/100,
                **{k: sums[k] for k in ('known', 'unknown', 'correct', 'accepted', 'fa')})
