"""New enrollment/query combinations after model selection, with reused speakers."""
from collections import Counter, defaultdict

import numpy as np
from asr.verification import decide
from scripts.speaker_round10 import OUT, devices, evidence
from scripts.identity_round10 import select
from scripts.accept_round10 import fingerprint
from scripts.speaker_round9 import save


def check(phase):
    names = devices(phase)
    order = np.random.default_rng(903113).permutation(len(names))

    def read(db,swap):
        with np.load(OUT/f"{phase}-{db}-{swap}.raw.npz") as z:
            assert np.array_equal(z["refs"],names)
            return z["v"].reshape(80,4,2,-1)
    clean = read(99,0)
    results = defaultdict(Counter)
    for db in (5,0):
        noisy = read(db,1)
        for label,reg,probe in [("clean_ref",clean,noisy),("clean_query",noisy,clean)]:
            for j in range(0,len(order),20):
                group = order[j:j+20]
                entries = [(dict(id=names[i],name=names[i]),reg[i,0,0],reg[i,0,0][None],True)
                           for i in group]
                for i in group:
                    s = names[i]
                    v = np.concatenate([reg[group,0],probe[i,1:]])
                    meta = np.array([[h*300,(h+1)*300,0,3,1,0] for h in range(3)])
                    for omit in (None,s):
                        old,_ = decide(list(probe[i,1:,0]),None,[e for e in entries if e[0]["id"]!=omit])
                        rows = evidence(names[group],v,meta,omit,"center")
                        trial = select(rows).get(0,{}).get("s")
                        for key in ("all",f"{db}-{label}"):
                            r = results[key]
                            r["unknown" if omit else "known"]+=1
                            for version,hit in [("v",old and old["person_id"]),("trial",trial)]:
                                if hit:
                                    r[version+("fa" if omit else "ok" if hit==s else "wrong")]+=1
    return results


if __name__=="__main__":
    result = {phase:check(phase) for phase in ("one","two")}
    save(OUT/"extra.json",dict(result=result,code=fingerprint()))
    print(result)
