"""Collect frozen clustering once, before any candidate can see it."""
from unittest.mock import patch
from scripts.speaker_round7.evaluate import lab
from .data import sys,load,D,R,np,samples,idle,c


def base(n,root):
    dest = D/(n+".v2")
    if dest.exists():
        return
    idle()
    x=c.read(root/(n+".wav"))
    with np.load(root/(n+".npz")) as z:
        row=lab.cluster(x,dict(z),"V")
    c.save(dest,row)
    print(n,len(row['turns']))


if __name__=="__main__":
    phase,part=sys.argv[1:]
    items=[(n,D) for n,*_ in samples(phase)]+[(n,R) for n in load(D/"split.json")[phase]["real"]]
    for n,r in items[int(part)::4]:
        base(n,r)
