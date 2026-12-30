"""One admission rule for every iteration, with per-meeting breakdown."""
from collections import Counter
from .data import D,load,sys,c


def compare(rows,arm):
    groups={}
    failures=[]
    for group in ("real","mix0","mix5","all0","clean"):
        pairs=[v for k,v in rows.items() if (group=="real" and "low" in v["V"]) or f"-{group}-" in k]
        if not pairs:
            failures.append("missing "+group)
            continue
        v,r=[sum((Counter(p[k]) for p in pairs),Counter()) for k in ["V",arm]]
        checks=dict(names=r["correct"]>=v["correct"],false_names=r["wrong"]<=v["wrong"],
                    unknown=r["fa"]<=v["fa"],wrong_seconds=r["seconds"]<=v["seconds"]+1e-6)
        if group=="real":
            worst=max(p["V"]["error"]-p[arm]["error"] for p in pairs)
            checks.update(weak=r["low"]==v["low"] and v["error"]>0 and r["error"]<=.8*v["error"],
                          robust=v["error"]-r["error"]>worst,
                          normal=r["normal_err"]<=v["normal_err"])
        else:
            checks.update(edit=r["edits"]<=v["edits"],complete=r["total"]==v["total"])
            if group=="mix0":
                checks["retrieval"]=r["hit"]-v["hit"]>=.15*v["total"]
            if group in ("all0","clean"):
                checks["der"]=r["der"]<=v["der"]
                checks["hit"]=r["hit"]>=v["hit"]
        groups[group]=dict(base=v,result=r,checks=checks)
        failures.extend(group+"."+k for k,ok in checks.items() if not ok)
    return dict(groups=groups,failures=failures)


if __name__=="__main__":
    phase,arm,gap=sys.argv[1:]
    src=D/f"{phase}-V-{arm}-{gap}.json"
    rows=load(src)
    expected=42 if phase=="dev" else 76
    if len(rows)!=expected:
        raise ValueError("Incomplete phase")
    report=compare(rows,arm)
    print(report["failures"])
    c.save(src.with_suffix(".summary"),report)
