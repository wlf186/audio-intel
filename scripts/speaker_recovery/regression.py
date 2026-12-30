"""Post-selection regression only. Never replace sealed reports."""
import sys
from .guard import trigger
from scripts.speaker_round8.data import D, load, samples, c
from scripts.speaker_round8.iterate import combine
from scripts.speaker_round8.gaps import original
from scripts.speaker_round8.search import test
from scripts.speaker_round8.gates import compare


def replay(phase):
    rows = load(D/(phase+"-V-adaptive-adaptive.json"))
    activated = []
    for n in load(D/"split.json")[phase]["real"]:
        if trigger(n):
            activated.append(n)
    for n, *_ in samples(phase):
        w = combine(n,"adaptive") if trigger(n) else original(n)
        truth = [r[:3] for r in load(D/(n+".ref"))]
        rows[n]["adaptive"] = test(n,"adaptive",w,truth)
    metrics = compare(rows,"adaptive")
    metrics["real_triggers"] = activated
    c.save(D/(phase+".guard"),metrics)
    print(phase,activated,metrics["failures"])
    for g in ["mix0","mix5"]:
        a = metrics["groups"][g]
        print(g,[(r["hit"],r["edits"]) for r in [a["base"],a["result"]]])


if __name__=="__main__":
    for phase in sys.argv[1:]:
        replay(phase)
