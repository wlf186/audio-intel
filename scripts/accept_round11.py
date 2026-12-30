"""Include all exploratory combinations and the final predeclared replicate."""
import hashlib
from pathlib import Path
from collections import Counter

from scripts.speaker_round11 import OUT, check, lab, save, fingerprint
from scripts.first_round11 import evaluate


def version():
    return hashlib.sha256(fingerprint().encode()+Path(__file__).read_bytes()).hexdigest()


def device_ok(r,expected):
    return (r["present"]==r["empty"]==expected and r["newright"]>r["vright"]
            and not r["newfa"] and not r["newwrong"])


def run():
    check()
    report = lab.load(OUT/"public.json")
    accepted = report["passed"] and all(report["stable"])
    for phase in ("dev","one","two"):
        primary = [Counter(x) for x in report["control"][phase]]
        history = sum((evaluate(phase,seed=s) for s in range(110003,110015)),Counter())
        frozen = sum((evaluate(phase,seed=s) for s in range(110015,110025)),Counter())
        report[phase] = dict(history=history,frozen=frozen)
        print(phase,history,frozen)
        if phase!="dev":
            accepted &= (all(device_ok(r,40) for r in primary) and device_ok(frozen,400)
                         and not history["newwrong"] and not history["newfa"])
    report["natural"] = natural()
    print("natural",report["natural"])
    accepted &= not report["natural"]["wrong"]
    report.update(accepted=accepted,version=version())
    save(OUT/"audit.json",report)
    print("validation",accepted)




def natural():
    """Count actual first-identity opportunities without hiding any V2 matches."""
    from scripts.speaker_round11 import meeting, trials, align, choose, expose
    seen = Counter()
    for phase in ("dev","one","two"):
        for n in lab.sessions(phase):
            old,ids,_,_,_,bound,_ = lab.context(n)
            if ids or bound:
                seen["unchanged"] += 1
                continue
            seen["anonymous"] += 1
            args,truth = meeting(n)
            _,_,rows,meta = next(trials(n))
            align(rows,meta,args[0],lab.frames(old,len(truth)))
            out = expose(choose(rows),meta,*args)
            if out:
                name,mask,_ = out
                named = truth[mask & (truth!="")]
                seen["hit" if (named==name).sum()>len(named)/2 else "wrong"] += 1
    return seen


if __name__=="__main__":
    run()
