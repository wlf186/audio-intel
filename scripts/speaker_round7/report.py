"""Freeze at most one candidate. Resample entire meetings, never individual words."""
import json
from collections import Counter
import numpy as np

from .prepare import D
from scripts.speaker_lab.corpus import save


def summary(rows):
    total = Counter()
    counts = np.zeros((2,5),int)
    for r in rows:
        total.update(r["id"])
        if "chars" in r:
            counts += r["chars"]
    low = counts[1]
    return dict(n=len(rows),der=round(100*float(np.mean([r["der"] for r in rows])),4),
        found=sum(r["found"] for r in rows), rare=sum(r["rare"] for r in rows),
        correct=total["correct"],wrong=total["accepted"]-total["correct"],
        fa=total["fa"],unknown=total["unknown"],seconds=(total["named_frames"]-total["right_frames"])/100,
        chars=counts.tolist(),low=100*int(low[1])/max(1,int(low[0])),
        error=100*int(counts[:,1].sum())/max(1,int(counts[:,0].sum())))


def safe(v,r):
    return (r["correct"]>=v["correct"] and all(r[k]<=v[k] for k in ("wrong","fa","seconds")))


def interval(rows,arm):
    data = np.array([[u["V"]["chars"][1][0],u[arm]["chars"][1][1]-u["V"]["chars"][1][1]]
                     for u in rows if "chars" in u["V"]])
    if not len(data):
        return None
    sample = data[np.random.default_rng(706).integers(len(data),size=(2000,len(data)))].sum(1)
    return np.percentile(100*sample[:,1]/np.maximum(1,sample[:,0]),[2.5,97.5]).tolist()


def report(phase,names,sims,arms):
    rows = {n:json.loads((D/(n+".scores")).read_text()) for n in names+sims}
    zh = [n for n in names if n.startswith(("CN","L_","M_","R"))]
    en = [n for n in names if n.startswith("MTG")]
    groups = dict(sim=sims,near_far=[n for n in sims if "mixed" in n],
        quiet=[n for n in sims if "all" in n],real=zh+en,zh=zh,en=en,
        big=[n for n in zh if rows[n]["V"]["speakers"]>=6],
        stress=[n for n in names if n not in zh+en])
    out = {}
    for g,ns in groups.items():
        if ns:
            out[g] = {k:summary([rows[n][k] for n in ns]) for k in arms}
    for k in arms:
        casts = [{a:summary([rows[n][a] for n in sims if n[0]==s]) for a in arms}
                 for s in sorted(set(n[0] for n in sims))]
        out["sim"][k]["ci"] = interval(casts,k)
        out["zh"][k]["ci"] = interval([rows[n] for n in zh],k)
    save(D/(phase+".json"),out)
    if phase=="dev":
        base = out["sim"]["V"]
        eligible = [k for k in arms[1:] if out["sim"][k]["low"]<base["low"]
                    and all(safe(out[g]["V"],out[g][k]) for g in ("sim","real","stress"))]
        if eligible:
            best = min(eligible,key=lambda k:(out["sim"][k]["low"],out["real"][k]["der"],len(k)))
            (D/"winner").write_text(best)
        print("eligible",eligible)


def diagnostic_summary(rows):
    worst = max(rows,key=lambda r:sum(x[1] for x in r["V"]["chars"]))
    def aggregate(seq,k):
        counts = np.sum([r[k]["chars"] for r in seq],axis=0)
        return dict(chars=counts.tolist(),error=float(counts[:,1].sum()/counts[:,0].sum()*100),
                    low=float(counts[1,1]/counts[1,0]*100))
    out = {}
    for k in worst:
        out[k] = aggregate(rows,k)
        out[k]["without_worst"] = aggregate([r for r in rows if r is not worst],k)
        out[k]["ci"] = interval(rows,k)
        out[k]["der"] = float(np.mean([r[k]["der"] for r in rows])*100)
    return out


if __name__=="__main__":
    rows = [json.loads(p.read_text()) for p in sorted(D.glob("*.diagnostic"))]
    assert len(rows)==6
    save(D/"diagnostics.json",diagnostic_summary(rows))
