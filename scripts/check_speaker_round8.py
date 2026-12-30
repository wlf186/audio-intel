"""Reproduce decisions on recorded inference outputs, without GPU inference."""
import json
import sys
from collections import Counter

import numpy as np
from scripts.speaker_round8.data import load,D,samples
from scripts.speaker_round8.gates import compare
from scripts.speaker_round8.iterate import combine
from scripts.speaker_round8.gaps import original


def audit(phase):
    rows=load(D/(phase+"-V-adaptive-adaptive.json"))
    names=load(D/"split.json")[phase]["real"]
    assert set(rows)==set(names)|{n for n,*_ in samples(phase)}
    checks=compare(rows,"adaptive")
    for n,*_ in samples(phase):
        w=original(n)
        newer=combine(n,"adaptive")
        it=iter(newer)
        assert all(any(r==q for r in it) for q in w)
    change=np.array([[rows[n][k]["error"] for k in ("V","adaptive")] for n in names])
    v,r=change.sum(axis=0)
    gain=change[:,0]-change[:,1]
    print(phase,"errors",v,r,"leave best out",gain.sum()-gain.max(),"wins/ties/losses",
          int(sum(gain>0)),int(sum(gain==0)),int(sum(gain<0)))
    print("rejections",checks["failures"])
    for room in (0,1):
        m=[rows[n] for n,_,_,j in samples(phase,["mix0"]) if j==room]
        print("room",room,[sum(x[k]["hit"] for x in m) for k in ("V","adaptive")],
              sum(x['V']['total'] for x in m))


if __name__=="__main__":
    for p in sys.argv[1:]:
        audit(p)
