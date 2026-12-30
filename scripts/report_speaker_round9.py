"""Verify outcomes without allocating model weights or deleting prior-round data."""
import sys
from pathlib import Path
from statistics import mean
from scripts.speaker_round9 import OUT, D, R, load, save
from scripts.round9_final import seal
from scripts.round9_review import bootstrap


def cleanup() -> None:
    seal()
    if OUT.is_symlink() or OUT.resolve()!=OUT.absolute():
        raise ValueError("Unexpected output path")
    audit=load(OUT/"audit.json")
    for phase in ("mix5","large","fresh"):
        rows=load(OUT/(phase+".final"))["rows"]
        if set(rows)!=set(audit[phase]["rows"]):
            raise ValueError("Incomplete checks")
        for n in rows:
            if Path(n).name!=n or not n.startswith(("large-","fresh-")):
                continue
            for ext in (".wav",".enh.wav",".npz"):
                (OUT/(n+ext)).unlink(missing_ok=True)
    for n in load(OUT/"control.json"):
        if Path(n).name==n and "-clean-" in n and n.startswith("large-"):
            (OUT/(n+".wav")).unlink(missing_ok=True)
    for size in (4,6):
        report=OUT/f"confirm{size}.limited"
        if report.exists():
            for n in load(report)["rows"]:
                if Path(n).name!=n or not n.startswith(f"large-confirm{size}-"):
                    raise ValueError("Unexpected confirmation name")
                for ext in (".wav",".enh.wav",".npz"):
                    (OUT/(n+ext)).unlink(missing_ok=True)
    for n in range(5):
        (OUT/f"negative-{n}.wav").unlink(missing_ok=True)


def timings(kind: str) -> dict:
    rows=[load(OUT/f"{kind}.{i}.cost") for i in range(4)]
    assert [r["arm"] for r in rows]==list("VNNV")
    assert len({r["sha"] for r in rows})==1
    result={}
    for key in ("elapsed","write_bytes"):
        result[key]=[mean(r[key] for r in rows if r["arm"]==a) for a in ("V","N")]
    a,b=result["elapsed"]
    result["overhead"]=100*(b/a-1)
    result["insertions"]=[r["insertions"] for r in rows if r["arm"]=="N"]
    return result


def report() -> None:
    seal()
    quality=load(OUT/"audit.json")
    checks={}
    for phase,size in (("dev",48),("one",96),("two",96),("large",558),("mix5",798),("fresh",288)):
        data=load(OUT/(phase+".final"))
        assert set(data["rows"])==set(quality[phase]["rows"])
        for arm in ("V","candidate"):
            for key in ("total","edits","text","hit"):
                assert sum(r[arm][key] for r in data["rows"].values())==data["summary"][arm][key]
            assert data["summary"][arm]["total"]==size
        a,b=quality[phase]["totals"]
        checks[phase+".names"]=b.get("correct",0)>=a.get("correct",0) and all(
            y.get(k,0)<=x.get(k,0) for x,y in quality[phase]["rows"].values()
            for k in ("wrong","wrong_frames","fa"))
        a,b=[data["summary"][arm] for arm in ("V","candidate")]
        checks[phase+".edits"]=b["edits"]<=a["edits"]
        if phase in {"two","large"}:
            checks[phase+".hit"]=b["hit"]-a["hit"]>=.15*size
        if phase=="fresh":
            checks["fresh.gain"]=data["summary"]["interval"][0]>0
    real=load(OUT/"real.json")
    old=load(D/"real50.results")
    assert len(real["rows"])==50 and set(real["rows"])==set(old["rows"])
    checks["real.attribution"]=all(old["summary"]["groups"]["checks"].values())
    checks["real.net"]=real["ci"][0]>0 and real["without_best"]>0 and real["total"]["multi"]>0
    checks["real.normal"]=real["total"]["normal"]>=0
    full=[r["net"] for n,r in real["rows"].items() if not (R/(n+".words.json")).exists()]
    replay=load(OUT/"refresh/real.json")
    attribution=load(OUT/"refresh/attribution.json")
    assert set(replay["rows"])==set(real["rows"])
    low,v,low2,n,normal,v_normal,normal2,n_normal=attribution["totals"]
    checks["refresh.words"]=low==low2 and normal==normal2 and n<=.8*v and n_normal<=v_normal
    checks["refresh.net"]=replay["ci"][0]>0 and replay["without_best"]>0 and replay["total"]["multi"]>0
    checks["refresh.normal"]=replay["total"]["normal"]>=0 and attribution["without_best"]>0
    checks["refresh.count"]=sum(attribution["added"].values())==replay["total"]["added"]
    negative=load(OUT/"negatives.json")
    checks["negatives"]=len(negative)==5 and not any(negative.values())
    times={kind:timings(kind) for kind in ("short","long","quiet")}
    routes=load(OUT/"routes.json")
    controls=load(OUT/"control.json")
    checks["controls"]=len(controls)==routes.get("clean/recover",0) and all(
        row["insert"]==0 and row["delta"]==0 and row["edits"]==0 for row in controls.values())
    checks["routing"]=routes["mix0/recover"]==routes["mix5/recover"]==routes["all0/unchanged"]==102
    checks["control_history"]=all(
        all(load(D/name)["groups"][group]["checks"].values())
        for name in ["large.results","two.evaluation","one.evaluation","dev.evaluation"]
        for group in ["clean","all0"])
    short=times["short"]
    reference=load(OUT/"reference.0.cost")
    reuse=[load(OUT/f"reuse.{i}.cost") for i in range(2)]
    checks["short.identity"]=all(
        all(r[key]==reference[key] for key in ("sha","insertions","supplement_hash")) for r in reuse)
    short["cold_overhead"]=short["overhead"]
    checks["short.identity"] &= reference["sha"]==load(OUT/"short.0.cost")["sha"]
    short["cold_elapsed"]=short["elapsed"][:]
    short["cold_write_bytes"]=short["write_bytes"][:]
    short["write_bytes"][1]=mean(r["write_bytes"] for r in reuse)
    short["reuse_seconds"]=mean(r["elapsed"] for r in reuse)
    short["elapsed"][1]=short["reuse_seconds"]
    short["overhead"]=100*(short["reuse_seconds"]/short["elapsed"][0]-1)
    times["repeat"]=timings("repeat")
    checks["repeat.identity"]=len({load(OUT/f"repeat.{i}.cost")["supplement_hash"] for i in [1,2,4]})==1
    checks["repeat.identity"] &= load(OUT/"repeat.4.cost")["sha"]==load(OUT/"repeat.0.cost")["sha"]
    checks["fresh.routing"]=routes.get("fresh/recover")==32 and routes.get("short-replies")==50
    for k,r in times.items():
        checks[k+".cost"]=r["overhead"]<=15
    result=dict(timing=times,checks=checks,full_cache=dict(n=len(full),net=sum(full),ci=bootstrap(full)),
                failed=[k for k,v in checks.items() if not v])
    result["refresh"]=dict(totals=replay["total"],ci=replay["ci"],attribution=attribution)
    save(OUT/"summary.json",result)
    print(result)


if __name__=="__main__":
    if sys.argv[1:]==["cleanup"]:
        cleanup()
    else:
        report()
