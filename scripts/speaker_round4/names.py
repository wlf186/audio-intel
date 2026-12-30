"""Fixed, model-independent open-set rules. Anonymous labels survive conflicts."""

from collections import defaultdict

import numpy as np

from asr.verification import unit
from scripts.speaker_lab import corpus as c
from scripts.speaker_lab import evaluate, metrics
from scripts.speaker_round2 import acoustics as a
from scripts.speaker_round2.match import predict
from scripts.speaker_round4.common import ROOT

POLICIES = ["N1"] + [
    f"{m}-{t}-{gap}-{n}" for m in ["N2", "N3"] for t in [35, 45, 55, 65] for gap in [8, 16] for n in [2, 3]
]


def refs(n):
    files = sorted(ROOT.glob(f"{n}_*_*.wav"))
    distractors = sorted(c.ROOT.glob("R*_M*_*_0.wav"))
    files += distractors[:16]
    people = defaultdict(list)
    for f in files:
        s = f.stem.split("_")[-2]
        people[("absent-" if f.parent == c.ROOT else "") + s].append(f)
    groups = []
    extra = {}
    old = {}
    for name, paths in people.items():
        rows = []
        second = []
        vectors = []
        for path in paths:
            item = a.reference(path.resolve(), 0, None)
            if item is None:
                continue
            raw, v, tag, z = item
            if raw is not None:
                vectors.append(raw)
            if v is not None:
                rows.append((dict(id=path.stem, source_job_id=n), v, dict(signal=tag)))
                second.append(z)
        if vectors:
            old[name] = unit(np.mean(vectors, 0))
        if rows:
            groups.append((dict(id=name, name=name), rows))
            extra[name] = unit(np.mean(second, 0))
    return groups, extra, set(people), old


def identify(clips, entries, extra, policy):
    if not entries:
        return {}, dict.fromkeys(clips, "empty")
    if policy == "N1":
        return predict(clips, entries, extra, None)
    m, t, g, n = policy.split("-")
    ids = [p[0]["id"] for p in entries]
    templates = np.stack([extra[s] if m == "N3" else p[1] for s, p in zip(ids, entries)])
    why = {}
    matches = {}
    centers = {}
    for k, tracks in clips.items():
        probes = tracks[2 if m == "N3" else 0]
        if len(probes) < int(n):
            why[k] = "short"
            continue
        y = np.stack(probes)
        center = unit(y.mean(0))
        score = templates @ center
        i = int(score.argmax())
        votes = y @ templates.T
        if score[i] < int(t) / 100:
            why[k] = "low"
        elif len(ids) > 1 and score[i] - np.partition(score, -2)[-2] < int(g) / 100:
            why[k] = "close"
        elif np.mean((votes.argmax(1) == i) & (votes[:, i] >= int(t) / 100 - 0.1)) < 0.75:
            why[k] = "mixed"
        else:
            matches[k] = ids[i]
            why[k] = "accepted"
            centers[k] = center
    bad = {
        s
        for k, s in matches.items()
        for j, h in matches.items()
        if k < j and s == h and centers[k] @ centers[j] < 0.55
    }
    for k in list(matches):
        if matches[k] in bad:
            why[k] = "conflict"
            del matches[k]
    return matches, why


def score_names(ref, row, audio, enh, templates, policies, centers=None):
    groups, extra, known, old = templates
    table = metrics.table(ref, row["turns"])
    if centers is None:
        clips = a.probes(audio, enh, row, evaluate.gallery(groups))

    def match(omit):
        entries = evaluate.gallery(groups, omit)
        if centers is None:
            return {k: identify(clips, entries, extra, k)[0] for k in policies}
        matches = {}
        for i, x in enumerate(centers):
            score, s = max(((unit(x) @ v, s) for s, v in old.items() if s != omit), default=(-1, None))
            if score >= 0.31:
                matches[i] = s
        return {"V1": matches}

    full = match(None)
    results = {k: metrics.identity(table, known, v) for k, v in full.items()}
    for i, s in enumerate(table[0]):
        if s not in known:
            continue
        for k, g in match(s).items():
            m = table[2][1:, 1:]
            counts = [
                m[:, [j for j, u in enumerate(table[1]) if g.get(u) == target]].sum(1)
                for target in set(g.values())
            ]
            results[k]["fa"] += int(any(2 * v[i] > v.sum() for v in counts))
            results[k]["unknown"] += 1
    return results, full
