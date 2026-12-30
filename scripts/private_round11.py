"""Read-only local first-identity regression. Never persist private matches."""
from contextlib import ExitStack
from pathlib import Path
import sys
from unittest.mock import patch

from scripts import private_speaker_round9 as prior
from scripts import audit_round10 as previous
from scripts.replay_round11 import OUT, cost, lab, predict, version
from scripts.accept_round11 import version as audit_version


def costs():
    report = {}
    for kind in ("long","quiet"):
        rows = [lab.load(OUT/f"{kind}.{i}.cost") for i in range(4)]
        if any(r["version"]!=version() for r in rows):
            raise ValueError("Stale replay")
        v,a,b,w = rows
        ratio = (a["elapsed"]+b["elapsed"])/(v["elapsed"]+w["elapsed"])
        report[kind] = dict(ratio=ratio,passed=ratio<=1.15 and len({r["sha"] for r in rows})==1
                            and a["alias_sha"]==b["alias_sha"] and a["supplement_hash"]==b["supplement_hash"]
                            and [r["arm"] for r in rows]==list("VNNV"))
    return report


def verify():
    cost.guard()
    report = lab.load(OUT/"audit.json")
    if report["version"]!=audit_version() or not report["accepted"]:
        raise ValueError("Quality gate failed")
    with patch.object(previous,"save",lambda *_:None):
        earlier = previous.costs()
    for measurements in (earlier,costs()):
        if not all(r["passed"] for r in measurements.values()):
            raise ValueError("Timing gate failed",measurements)


def replay(jobs):
    verify()
    if len(set(jobs))!=2 or len(jobs)!=2:
        raise ValueError("Expected two different jobs")
    state = {}
    results = []
    original = prior.read
    smooth = prior.uniform_filter1d
    protected = prior.protected
    short = prior.short

    def read(job):
        directory,result,people = original(job)
        state["names"] = {p["id"]:p["name"] for p in people}
        state["samples"] = {p["id"]:[Path(s["audio_path"]) for s in p["samples"]
                                   if s["state"]=="ready" and s["audio_path"]] for p in people}
        state["wav"] = directory/"playback.wav"
        return directory,result,people

    def capture(x,*args,**kwargs):
        state["post"] = x
        return smooth(x,*args,**kwargs)

    def words(*args):
        state["words"] = short(*args)
        return state["words"]

    def review(old,new,ids,alt,policy):
        turns,bound = protected(old,new,ids,alt,policy)
        result = None if ids or bound else predict(old,new,state["post"],state["wav"],state["samples"],state["words"])
        if result:
            s,mask,chars,starts = result
            print(dict(name=state["names"][s],seconds=int(mask.sum())/100,chars=chars,
                       starts=[f"{cs//6000:02}:{cs//100%60:02}" for cs in starts]))
            results.append(s if len(starts)>=3 else None)
        else:
            results.append(None)
        return turns,bound

    with ExitStack() as stack:
        for name,fn in (("read",read),("short",words),("uniform_filter1d",capture),("protected",review)):
            stack.enter_context(patch.object(prior,name,fn))
        prior.run(jobs)
    return len(results)==2 and None not in results and len(set(results))==1


if __name__=="__main__":
    print(costs())
    if sys.argv[1:]:
        print("business gate",replay(sys.argv[1:]))
