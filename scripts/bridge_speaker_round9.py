"""Secondary regression only. No changes to the frozen candidate or reference words."""
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from unittest.mock import patch

from scripts import round9_final as frozen
from scripts.score_round9 import merge, norm, rows, save, OUT, names
from scripts.speaker_round8_result import paired


def intervals(base, item):
    start, end = item["start"], item["end"]
    seq = [(w["start"], w["end"], norm(w["text"])) for w in item["words"] if norm(w["text"])]
    if not 2 <= len(seq) <= 8 * (end - start):
        return
    ids = [i for i, (a,b,t) in enumerate(base) if start <= (a+b)/2 < end and norm(t)]
    if not ids:
        return
    match = SequenceMatcher(None, [norm(base[i][2]) for i in ids], [w[2] for w in seq], autojunk=False)
    if match.ratio() < .38:
        return
    for operation, i, _, l, h in match.get_opcodes():
        if operation != "insert" or h-l > 6:
            continue
        slot = ids[i] if i < len(ids) else ids[-1]+1
        left = max(start, base[slot-1][1]) if slot else start
        right = min(end, base[slot][0]) if slot < len(base) else end
        if right-left < .04*(h-l):
            continue
        a = max(left, min(seq[l][0], right-.06*(h-l)))
        b = min(right, max(seq[h-1][1], a+.06*(h-l)))
        shift = max(abs(a-seq[l][0]), abs(b-seq[h-1][1]))
        text = "".join(w for _,_,w in seq[l:h])
        if len(text) <= 6 and shift <= .18:
            yield (slot, text), (match.ratio(), -shift, a, b)


def supplement(n, baseline):
    seed = baseline(n)
    votes = defaultdict(dict)
    for key in ("denseA", "denseG", "denseK"):
        for row in rows(n, key):
            for token, quality in intervals(seed, row):
                votes[token][key] = max(quality, votes[token].get(key, ()))
    best = {}
    for (slot, text), observations in votes.items():
        if len(observations) < 2:
            continue
        similarity, delta, a, b = max(observations.values())
        rank = (len(observations), similarity, delta)
        if slot not in best or best[slot][0] < rank:
            step = (b-a)/len(text)
            edges = [a+i*step for i in range(len(text))] + [b]
            best[slot] = rank, [[edges[i], edges[i+1], char] for i,char in enumerate(text)]
    return merge(seed, [w for _, words in best.values() for w in words])


def run() -> None:
    frozen.seal()
    baseline = frozen.candidate
    result = {}
    with frozen.routing(), patch.object(frozen, "candidate", lambda n: supplement(n, baseline)):
        for phase in ("dev", "one", "two"):
            trials = {n: frozen.evaluate(n) for n in names(phase)}
            counts = sum((r["candidate"] for r in trials.values()), Counter())
            result[phase] = dict(counts=counts, interval=paired(trials, "candidate"))
    print(result)
    save(OUT / "bridge.json", result)


if __name__ == "__main__":
    run()
