"""Additional full-cohort regression including simulation source meetings."""
from collections import Counter
import sys
from unittest.mock import patch
import numpy as np
from scripts.speaker_round8.data import D,R,load,c,idle
from scripts.speaker_round8.gates import compare


def remainder():
    split = load(D/"split.json")
    return [n for s in ("one","two") for n in split[s]["sim"]]


def inference(part):
    from scripts.speaker_round8.names import verify
    from scripts.speaker_round8.base import base
    for n in remainder()[part::4]:
        idle()
        base(n,R)
        verify(n,n,R,["V","N"],"check")


def decode_rest():
    from scripts.speaker_round8 import decode
    for i in range(0,len(remainder()),2):
        subset = {"rest":{"real":remainder()[i:i+2]}}
        with patch.object(decode,"load",lambda f:subset if f==D/"split.json" else load(f)):
            decode.run("rest","real")


def report():
    from scripts.speaker_round8.score import energy
    from scripts.speaker_round8.search import test
    from scripts.speaker_recovery.guard import trigger
    rows = {}
    active = []
    for n in remainder():
        energy(n)
        truth = load(R/(n+".truth.json"))
        rows[n] = {k:test(n,k,None,truth) for k in ("V","adaptive")}
        if trigger(n):
            active.append(n)
    print("additional triggers",active)
    print("additional",compare(rows,"adaptive")["groups"]["real"])
    for phase in ("dev","one","two"):
        for n,v in load(D/(phase+"-V-adaptive-adaptive.json")).items():
            if "low" in v["V"]:
                assert n not in rows
                rows[n] = v
    assert len(rows)==50
    diff = np.array([[v[k]["error"] for k in ("V","adaptive")] for v in rows.values()])
    rng = np.random.default_rng(861)
    a,b = diff[rng.integers(0,len(rows),(10000,len(rows)))].sum(1).T
    interval = np.percentile(100*(1-b/np.maximum(a,1)),[2.5,97.5]).tolist()
    gain = diff[:,0]-diff[:,1]
    result = dict(groups=compare(rows,"adaptive")["groups"]["real"],interval=interval,
                  wins=int(sum(gain>0)),losses=int(sum(gain<0)),without_best=int(gain.sum()-gain.max()))
    print(result)
    c.save(D/"real50.results",dict(rows=rows,summary=result))


if __name__=="__main__":
    if sys.argv[1]=="decode":
        decode_rest()
    elif sys.argv[1]=="report":
        report()
    else:
        inference(int(sys.argv[1]))
