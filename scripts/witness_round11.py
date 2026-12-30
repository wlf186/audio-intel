"""Frozen recheck using relative local support, without new inference calls."""
import hashlib
from pathlib import Path
import sys
import time
from unittest.mock import patch

import numpy as np

from scripts import speaker_round11 as base, replay_round11 as live, private_round11 as private
from scripts.accept_round11 import natural

original = base.choose


def choose(rows, fraction=.875, **options):
    best = None
    for e in rows:
        if e["votes"]<10 or not base.lab.accept(e,.58,.35,1):
            continue
        if any(y["s"]==e["s"] and y["strength"]>e["strength"]-.06 for y in rows if y is not e):
            continue
        idx = e["idx"]
        idx = idx[(e["local"][idx]/e["score"]).min(1)>=fraction]
        if len(idx)<5:
            continue
        merit = e["quality"]+options.get("stable",1)*e["stable"]
        idx = idx[np.argsort(-merit[idx])[:5]]
        if np.ptp(e["times"][idx])<.05:
            continue
        if best is None or e["strength"]>best[0]["strength"]:
            best = e,idx
    return best if best is not None else original(rows,**options)


def audit():
    options = [{},dict(fraction=.85),dict(fraction=.90),dict(stable=.95),dict(stable=1.05),
               dict(t=.68),dict(t=.72)]
    times = []

    def measured(rows,**kw):
        start = time.perf_counter()
        result = choose(rows,**kw)
        times.append(time.perf_counter()-start)
        return result

    with patch.object(base,"choose",measured):
        results = base.evaluate(options,["dev","one","two"])
        normal = natural()
    passed = [base.real_ok(r) for r in results]
    report = dict(result=results[0],normal=normal,options=options,passed=passed,
                  max_s=max(times),version=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    print(report)
    base.save(base.OUT/"witness.json",report)
    return all(passed) and not normal["wrong"] and max(times)<.1


def diagnostic(rows):
    picked = choose(rows)
    print("evidence",dict(groups=len(rows),unanimous=sum(e["ratio"]==1 for e in rows),
          corroborated=sum(e["votes"]>=10 and base.lab.accept(e,.58,.35,1) for e in rows),
          original=bool(original(rows)),selected=bool(picked)))
    for e in rows:
        if e["votes"]>=10 and base.lab.accept(e,.58,.35,1):
            print("check",dict(reverse=round(float(e["reverse"]),2),agreement=round(float(e["agreement"]),2),
                              relative=int(((e["local"][e["idx"]]/e["score"]).min(1)>=.875).sum()),
                              eligible=bool(original([e]))))
    return picked


if __name__=="__main__":
    if not audit():
        raise ValueError("Public validation failed")
    if len(sys.argv)>1:
        with patch.object(live,"choose",diagnostic):
            print("business gate",private.replay(sys.argv[1:]))
