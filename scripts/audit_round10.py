"""Paired audit of actual literal identities. No enrollment or meeting changes."""
from collections import Counter
import sys
import numpy as np

from scripts.speaker_round10 import OUT, sessions, load
from scripts.identity_round10 import cache, score_data, predict, score
from scripts.accept_round10 import fingerprint
from scripts.cost_round10 import guard
from scripts.speaker_round9 import save


def audit():
    result = guard()
    additions = Counter()
    checks = Counter()
    for phase in ("dev","one","two"):
        rows = load(OUT/f"{phase}-{fingerprint()[:10]}.json")["rows"]
        for n in sessions(phase):
            args,tracks = cache(n,"tile")
            data = score_data(n,tracks)
            ref,known,wi,size,low,v,base,anon,_ = data
            out = predict(*args)
            r = score(out,args,data)
            assert all(rows[n][k]==val for k,val in r.items())
            checks["sessions"]+=1
            before = args[4]
            for s in set(out)-set(before)-{""}:
                y = ref[out[:len(ref)]==s]
                hit = int((y==s).sum())
                wrong = int(((y!="")&(y!=s)).sum())
                additions["correct" if hit>wrong else "wrong"]+=1
                additions["right_cs"]+=hit
                additions["wrong_cs"]+=wrong
            for key,mask in [("all",np.ones(len(wi),bool)),("weak",low)]:
                changed = (out[wi]!=before[wi])&(out[wi]!="")&(args[3][wi]==anon)&mask
                additions[key+"_correct"]+=int(size[changed&(ref[wi]==out[wi])].sum())
                additions[key+"_wrong"]+=int(size[changed&(ref[wi]!=out[wi])].sum())
            checks["gain"]+=int(r["weak"]>r["vweak"])
            checks["loss"]+=int(r["weak"]<r["vweak"])
            checks["tie"]+=int(r["weak"]==r["vweak"])
            checks["no_anchor"]+=int(not args[5])
    result.update(changes=additions,sessions=checks,code=fingerprint())
    save(OUT/"quality.json",result)
    return result


def costs():
    report = {}
    for kind in ("short","mixed","long","quiet"):
        rows = [load(OUT/f"{kind}.{i}.cost") for i in range(4)]
        assert all(r["code"]==fingerprint() for r in rows)
        assert "".join(r["arm"] for r in rows)=="VNNV"
        assert len(set(r["sha"] for r in rows))==1
        assert rows[1]["alias_sha"]==rows[2]["alias_sha"]
        assert rows[1]["supplement_hash"]==rows[2]["supplement_hash"]
        if kind in ("long","quiet"):
            assert all(r["parallel"] for r in rows[1:3])
            serial = OUT/f"serial-{kind}.1.cost"
            if serial.exists():
                previous = load(serial)
                assert all(previous[k]==rows[1][k] for k in ("sha","supplement_hash","alias_sha"))
        def means(k):
            return [sum(r[k] for r in rows if r["arm"]==arm)/2 for arm in "VN"]
        before,after = means("elapsed")
        report[kind] = dict(v=before,trial=after,overhead=after/before-1,
                            passed=after<=1.15*before,write_bytes=means("write_bytes"),
                            alias_peak=max(r.get("alias_peak",0) for r in rows))
    save(OUT/"timing.json",report)
    return report


if __name__=="__main__":
    print(costs() if sys.argv[1:]==["cost"] else audit())
