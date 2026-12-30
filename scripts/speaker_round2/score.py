"""Paired measurements. Predictions are computed independently of reference time labels."""

from collections import Counter
from functools import lru_cache
import time
import numpy as np

from scripts.speaker_lab import evaluate, metrics, corpus
from scripts.speaker_round2.acoustics import ROOT, DEV, SIM, load, truth, gallery, check
from scripts.speaker_round2.match import unpack, evidence, predict, fit


@lru_cache(45)
def entries(name):
    old, groups, extra = gallery(name)
    valid = {p["id"] for p, v in old}
    omitted = sorted(valid & {s for a, b, s in truth(name)})
    return old, extra, valid, [(omit, evaluate.gallery(groups, omit)) for omit in [None] + omitted]


def sample(name, mode, seed=706):
    while not (ROOT / f"{name}.{mode}.{seed}.json").exists():
        check()
        time.sleep(5)
    row = load(ROOT / f"{name}.{mode}.{seed}.json")
    table = metrics.table(truth(name), row["turns"])
    return row, table, unpack(row.get("clips", {}))


def training(name, branch):
    old, extra, valid, trials = entries(name)
    row, t, clips = sample(name, "B")
    for j, label in enumerate(t[1]):
        votes = t[2][1:, j + 1]
        person = t[0][votes.argmax()] if votes.max() > votes.sum() / 2 else None
        if label not in clips:
            continue
        for skip, refs in trials:
            if skip is not None and skip != person:
                continue
            data = evidence(clips[label], refs, extra, branch)
            if data:
                yield data[1], int(data[0] == person)


def calibrate():
    # Cross-corpus folds also keep the entire reference gallery of each fold disjoint.
    summaries = {}
    for branch in ("cam", "eres", "fusion"):
        groups = [
            list(item for n in DEV if n.startswith("R") == mandarin for item in training(n, branch))
            for mandarin in (True, False)
        ]
        estimates = []
        for index in range(2):
            params = fit(groups[1 - index])
            estimates.extend((float(x @ params["weights"] + params["bias"]), y) for x, y in groups[index])
        # Only search a small predeclared grid. Maximize true accepts subject to zero known errors.
        choices = []
        for cutoff in (-1, -0.5, 0, 0.5, 1, 1.5, 2, 2.5, 3, 4, 5):
            selected = [y for s, y in estimates if s >= cutoff]
            choices.append((len(selected) - sum(selected), -sum(selected), cutoff))
        errors, negative, cutoff = min(choices)
        summaries[branch] = dict(
            **fit(groups[0] + groups[1]),
            cutoff=cutoff,
            branch=branch,
            cv_errors=errors,
            cv_correct=-negative,
            cv_trials=len(estimates),
        )
    corpus.save(ROOT / "calibration.json", summaries)
    return summaries


def assess(name, mode, policy=None):
    row, t, clips = sample(name, mode)
    old, extra, valid, trials = entries(name)
    seconds = []
    omitted = []
    for skip, refs in trials:
        if mode == "A":
            guesses = evaluate.baseline_v1(row["centers"], [(p, x) for p, x in old if p["id"] != skip])
            reasons = {}
        else:
            guesses, reasons = predict(clips, refs, extra, policy)
        if skip is None:
            stats = metrics.identity(t, valid, guesses)
            stats.update(reasons=dict(Counter(reasons.values())))
        else:
            # One exposure per speaker, independent of how many competing identities exist.
            i = t[0].index(skip)
            m = t[2][1:, 1:]
            wrong = False
            duration = 0
            for identity in set(guesses.values()):
                columns = [j for j, k in enumerate(t[1]) if guesses.get(k) == identity]
                total = m[:, columns].sum(1)
                wrong |= bool(total[i] > total.sum() / 2)
                duration += int(total[i])
            seconds.append(duration / 100)
            omitted.append(int(wrong))
    stats["unknown"] += len(omitted)
    stats["fa"] += sum(omitted)
    stats.update(removed_seconds=sum(seconds), name=name, **metrics.separation(t))
    return stats


def summary(rows):
    s = metrics.ratios([{k: v for k, v in r.items() if isinstance(v, (float, int))} for r in rows])
    for key in [
        "count_error",
        "der",
        "full_der",
        "merge_loss",
        "split_loss",
        "removed_seconds",
        "final_count",
    ]:
        s[key] = float(np.mean([r[key] for r in rows]))
    s["n"] = len(rows)
    return s


def score(names, policies):
    report = {}
    for name in names:
        check()
        cache = ROOT / f"{name}.scores.json"
        if cache.exists() and name not in DEV + SIM:
            report[name] = load(cache)
            continue
        rows = {k: assess(name, m) for k, m in [("A", "A"), ("B", "B"), ("C", "new")]}
        for key, policy in policies.items():
            rows["D_" + key] = assess(name, "B", policy)
            rows["E_" + key] = assess(name, "new", policy)
        if name in DEV + SIM:
            rows["fixed"] = metrics.separation(sample(name, "fixed")[1])
        report[name] = rows
        corpus.save(cache, rows)
        print(name, flush=True)
    return report


if __name__ == "__main__":
    for n in DEV:
        entries(n)
        print("refs", n, flush=True)
    policies = calibrate()
    print(policies)
    score(DEV + SIM, policies)
