"""Confirm the joint target and break down improvements per held-out source."""
import hashlib
import sys
from collections import Counter
import numpy as np
from .data import D,load,samples,c,Path
from .gates import compare
from .iterate import combine
from .gaps import original
from .search import report


def seal(phase):
    files=sorted(Path(__file__).parent.glob("*.py"))+[D/"split.json"]
    config={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    target=D/(phase+".seal")
    if target.exists() and load(target)!=config:
        raise RuntimeError("Candidate changed after freezing")
    if not target.exists():
        c.save(target,config)


def run(phase):
    seal(phase)
    for n,*_ in samples(phase):
        base=original(n)
        newer=combine(n,"adaptive")
        iterator=iter(newer)
        if not all(any(r==q for r in iterator) for q in base):
            raise AssertionError("Original word changed")
    report(phase,"adaptive",["V","adaptive"])
    rows=load(D/(phase+"-V-adaptive-adaptive.json"))
    result=compare(rows,"adaptive")
    values=[]
    for n,row in rows.items():
        if "low" in row["V"]:
            values.append([row["V"]["error"],row["adaptive"]["error"]])
    assert len(values)==(10 if phase=="dev" else 12)
    draw=np.random.default_rng(870).integers(len(values),size=(5000,len(values)))
    a,b=np.asarray(values)[draw].sum(1).T
    result["relative_interval"]=np.percentile(100*(1-b/np.maximum(a,1)),[2.5,97.5]).tolist()
    print(result["failures"],result["relative_interval"])
    c.save(D/(phase+".evaluation"),result)


if __name__=="__main__":
    if "seal" in sys.argv:
        seal(sys.argv[1])
    else:
        run(sys.argv[1])
