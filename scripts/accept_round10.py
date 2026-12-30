"""Frozen, paired identity gates. Private audio is outside selection."""
from collections import Counter,defaultdict
import hashlib
from pathlib import Path
import sys
import numpy as np

from scripts.speaker_round10 import pairs, sessions, OUT, load
from scripts.identity_round10 import cache, select, score, score_data, predict
from scripts.speaker_round9 import save


def controls(phase):
    rows = defaultdict(Counter)
    for db,swap,s,omit,old,e in pairs(phase,"raw","center"):
        new = select([e]).get(0,{}).get("s")
        for key in ("total",f"{db}-{swap}"):
            r = rows[key]
            r["unknown" if omit else "known"]+=1
            for label,value in [("v",old),("trial",new)]:
                if value:
                    r[label+("fa" if omit else "ok" if s==value else "wrong")]+=1
    return rows


def evaluate(phase,mode,options,leave=True):
    rows = {}
    for n in sessions(phase):
        args,tracks = cache(n,mode)
        data = score_data(n,tracks)
        out = predict(*args,**options)
        r = score(out,args,data)
        if leave:
            for trial in sorted(data[1]):
                b,_ = cache(n,mode,trial=trial)
                r.update(score(predict(*b,**options),b,data,trial))
                r["omitted"]+=1
        rows[n] = dict(r)
    return rows


def interval(deltas):
    rng = np.random.default_rng(10010)
    return np.percentile(rng.choice(deltas,(10000,len(deltas))).sum(1),[2.5,97.5]).tolist()


def aggregate(groups):
    rows = [r for group in groups for r in group.values()]
    total = Counter()
    for row in rows:
        total.update(row)
    deltas = [r["weak"]-r["vweak"] for r in rows]
    return dict(total=total,ci=interval(deltas),without_best=sum(deltas)-max(deltas))


def passed(r):
    return r["trialok"]>r["vok"] and all(r.get("trial"+k,0)<=r.get("v"+k,0) for k in ("fa","wrong"))


def gates(report,negatives):
    r = report["total"]
    return dict(weak=r["weak"]>=22775,people=r["correct"]>=151,normal=r["normal"]>=125372,
                weak_errors=r["weakErr"]<=477,all_errors=r["weakErr"]+r["normalErr"]<=3972,
                time=r["time"]<=115541,individual=r["regress"]==0,wrong=r["wrong"]<=1,
                unknown=r["fa"]+r["loo"]<=2 and r["omitted"]==212,ci=report["ci"][0]>0,
                robust=report["without_best"]>0,devices=len(negatives)==2 and all(map(passed,negatives)))


def fingerprint():
    return hashlib.sha256(b"".join(Path("scripts",p+".py").read_bytes() for p in
                          ("speaker_round10","identity_round10","accept_round10"))).hexdigest()


if __name__=="__main__":
    for phase in sys.argv[1:]:
        dest = OUT/f"{phase}-{fingerprint()[:10]}.json"
        if not dest.exists():
            devices = controls(phase)
            print(phase,devices["total"])
            rows = evaluate(phase,"tile",{})
            save(dest,dict(code=fingerprint(),rows=rows,devices=devices))
        print(phase,aggregate([load(dest)["rows"]]))
