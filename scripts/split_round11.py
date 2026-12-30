"""Evaluate a minority speaker inside a much larger original cluster."""
from collections import Counter
from unittest.mock import patch
import hashlib
from pathlib import Path
import sys
import time

import numpy as np
from scripts import witness_round11 as witness
from scripts.witness_round11 import base, live, private, natural


original_trials = base.trials


def confirmed_trials(name):
    standard = base.lab.load(base.lab.D/(name+".check"))["N"]["trials"]
    reduced = base.lab.load(base.OUT/(name+".confirm"))
    if standard["full"]!=reduced["full"]:
        raise ValueError("Different N decisions")
    for kind,target,rows,meta in original_trials(name):
        names = standard[target] if kind=="omit" else reduced[target or kind]
        for e in rows:
            e["confirmed"] = names.get(str(e["k"]))==e["s"]
        yield kind,target,rows,meta


def choose(rows, cap=.5, floor=.55, **options):
    # Prefer a clean, independently supported child of a merged parent.
    for e in sorted(rows,key=lambda row:-row["agreement"]):
        if not e["confirmed"] or e["agreement"]<.8 or e["reverse"]>=cap:
            continue
        if e["votes"]<10 or not base.lab.accept(e,.58,.35,1):
            continue
        if any(y["s"]==e["s"] and y["strength"]>e["strength"]-.06 for y in rows if y is not e):
            continue
        idx = e["idx"]
        idx = idx[(e["clean"][idx]>=floor)&(e["length"][idx]<=np.log(3))]
        merit = e["quality"]+options.get("stable",1)*e["stable"]
        idx = idx[np.argsort(-merit[idx])[:5]]
        if len(idx)>=4 and np.ptp(e["times"][idx])>=.05:
            return e,idx
    return witness.choose(rows,**options)


def stress():
    lab = base.lab
    report = {str(n):Counter() for n in (2,4,8)}
    for phase in ("dev","one","two"):
        for name in lab.sessions(phase):
            args,truth = base.meeting(name)
            old = lab.frames(lab.timeline(name,"V"),len(truth))
            wi,size = args[2:4]
            for kind,target,rows,meta in base.trials(name):
                if kind=="omit":
                    continue
                for n,r in report.items():
                    base.align(rows,meta,args[0],np.where(old<0,-1,old//int(n)))
                    r["total"]+=1
                    r["before"]+=int(base.expose(witness.choose(rows),meta,*args) is not None)
                    out = base.expose(choose(rows),meta,*args)
                    if out is None:
                        continue
                    s,mask,words = out
                    mask &= truth!=""
                    words &= truth[wi]!=""
                    bad = int((mask&(truth!=s)).sum())
                    wrong = (bad*2>=mask.sum() or kind=="empty" or (kind=="only" and s!=target))
                    r.update(selected=1,wrong=int(wrong),bad_cs=bad,cs=int(mask.sum()),
                             chars=int(size[words].sum()),bad=int(size[words&(truth[wi]!=s)].sum()))
    return report


def audit():
    options = [{},dict(cap=.45),dict(cap=.55),dict(floor=.50),dict(floor=.60),
               dict(stable=.95),dict(stable=1.05),dict(t=.68),dict(t=.72)]
    times = []

    def measured(rows,**kw):
        start = time.perf_counter()
        result = choose(rows,**kw)
        times.append(time.perf_counter()-start)
        return result

    with patch.object(base,"choose",measured),patch.object(base,"trials",confirmed_trials):
        results = base.evaluate(options,["dev","one","two"])
        normal = natural()
        merged = stress()
    passed = [base.real_ok(r) for r in results]
    code = hashlib.sha256(Path(__file__).read_bytes()+Path(witness.__file__).read_bytes()).hexdigest()
    report = dict(result=results[0],normal=normal,options=options,passed=passed,stress=merged,
                  max_s=max(times),version=code)
    print(report)
    base.save(base.OUT/"split.json",report)
    return (all(passed) and not normal["wrong"] and max(times)<.1 and
            all(r["total"]==171 and base.acceptable(r) and r["selected"]>=r["before"] for r in merged.values()))


def confirmed(rows,names):
    for e in rows:
        e["confirmed"] = names.get(e["k"])==e["s"]
    return choose(rows)


if __name__=="__main__":
    if not audit():
        raise ValueError("Public validation failed")
    if len(sys.argv)>1:
        print("business gate",private.replay(sys.argv[1:],confirmed))
