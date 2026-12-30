"""Replay admission from lab outputs without moving a single V2 timestamp."""
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from scripts.speaker_recovery.guard import trigger
from scripts.speaker_round8.data import D, load, samples
from scripts.speaker_round8.gaps import original
from scripts.speaker_round8.iterate import combine
from scripts.speaker_round8.search import test
from scripts.speaker_round8.validate import seal


def strict_merge(base, proposed):
    """Use exact time, including instantaneous aligner marks, after frame filtering."""
    result = []
    cursor = 0
    for word in proposed:
        if cursor < len(base) and word == base[cursor]:
            result.append(word)
            cursor += 1
            continue
        a,b,_ = word
        if a < 0 or b < a or not np.isfinite([a,b]).all():
            raise ValueError("Invalid additional timestamp")
        if cursor and a < base[cursor-1][1]:
            continue
        if cursor < len(base) and b > base[cursor][0]:
            continue
        if result and a < result[-1][1]:
            continue
        result.append(word)
    if cursor != len(base):
        raise ValueError("Changed original word or time")
    return result


def paired(rows, arm):
    """Resample meetings, keeping both background renders together."""
    changes = defaultdict(lambda: np.zeros(2))
    for n, row in rows.items():
        if "-mix0-" not in n:
            continue
        if row[arm]["total"]!=row["V"]["total"]:
            raise ValueError("Different reference size")
        changes[n.rsplit("-",1)[0]] += [row[arm]["hit"]-row["V"]["hit"],row["V"]["total"]]
    data = np.stack(list(changes.values()))
    draw = np.random.default_rng(868).integers(len(data),size=(10000,len(data)))
    hit,count = data[draw].sum(axis=1).T
    return np.percentile(100*hit/count,[2.5,97.5]).round(2).tolist()


def regression(phase):
    rows = load(D/(phase+"-V-adaptive-adaptive.json"))
    expected = set(load(D/"split.json")[phase]["real"])|{n for n,*_ in samples(phase)}
    if set(rows)!=expected:
        raise RuntimeError("Incomplete evaluation")
    for n,*_ in samples(phase,["mix0"]):
        base = original(n)
        w = strict_merge(base,combine(n,"adaptive")) if trigger(n) else base
        truth = [r[:3] for r in load(D/(n+".ref"))]
        rows[n]["guarded"] = test(n,"adaptive",w,truth)
    print(phase,"sealed policy interval",paired(rows,"adaptive"))
    for arm in ("V","adaptive","guarded"):
        result = Counter()
        for n,row in rows.items():
            if "-mix0-" in n:
                result.update(row[arm])
        print(arm,*(result[k] for k in ("total","covered","text","hit","edits","wrong","fa")))


if __name__=="__main__":
    if not (D/"two.seal").is_file():
        raise RuntimeError("Missing evaluation seal")
    seal("two")
    for phase in ("dev","one","two"):
        regression(phase)
    followup = load(D/"extra.results")
    print("followup interval",paired(followup,"guarded"))
