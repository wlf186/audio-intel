"""Counterfactual for manual review when the original timeline has no named anchors."""
from collections import Counter
import numpy as np

from scripts.speaker_round10 import OUT, D, R, sessions, load, timeline, evidence
from scripts.speaker_lab import metrics
from scripts.identity_round10 import select
from scripts.accept_round10 import fingerprint
from scripts.speaker_round9 import save


def candidates(rows, alternate):
    return {k:e for k,e in select(rows).items() if alternate.get(k)==e["s"] and
            e["score"].min()>=.57 and e["votes"]>=4 and e["ratio"]>=.7}


def check(n):
    trials = load(D/(n+".check"))
    tab = metrics.table(load(R/(n+".truth.json")),timeline(n,"N"))
    known = set(trials["V"]["trials"])-{"full"}
    data = Counter()
    with np.load(OUT/f"{n}.tile.npz") as z:
        for trial in sorted(known|{"full"}):
            alternate = {int(k):s for k,s in trials["N"]["trials"][trial].items()}
            votes = candidates(evidence(**z,omit=trial,method="center"),alternate)
            for k,e in votes.items():
                column = tab[2][1:,1+tab[1].index(k)]
                majority = tab[0][column.argmax()] if 2*column.max()>column.sum() else None
                if trial!="full":
                    data["removed_accepted"]+=int(majority==trial)
                    continue
                s = e["s"]
                data["candidate"]+=1
                data["correct"]+=int(majority==s)
                hit = int(column[tab[0].index(s)]) if s in tab[0] else 0
                data["wrong_cs"]+=int(column.sum())-hit
                data["exposed_cs"]+=int(column.sum())
                if s not in trials["V"]["trials"]["full"].values():
                    data["novel"]+=1
                    data["novel_correct"]+=int(majority==s)
    return data


if __name__=="__main__":
    sums = Counter()
    for phase in ("dev","one","two"):
        for n in sessions(phase):
            sums.update(check(n))
    print(sums)
    save(OUT/"review.json",dict(trials=sums,code=fingerprint()))
