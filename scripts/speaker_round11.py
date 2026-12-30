"""First identity in an anonymous meeting. No names are propagated."""
import sys
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np
from scripts import speaker_round10 as lab
from scripts.speaker_round9 import save
from scripts.speaker_lab import metrics
from scripts.check_speaker_identity import word_names

OUT = Path("tmp/splab11")


def rank(refs,v,meta):
    rows = lab.evidence(refs,v,meta,method="center")
    for e in rows:
        mask = (meta[:,2]==e["k"]) & (meta[:,3]>=2) & (meta[:,5]<.25)
        score = e["local"].min(1)
        gap = e["margin"].min(1)
        support = mask & e["hits"] & (gap>0)
        quality = score + .3*gap - .25*meta[:,5]
        idx = np.where(support)[0]
        idx = idx[np.argsort(-quality[idx])]
        e.update(idx=idx,quality=quality,strength=float(e["score"].min()+.2*e["gap"].min()))
    return sorted(rows,key=lambda e:-e["strength"])


def align(rows,meta,group,old):
    for e in rows:
        source = old[group==e["k"]]
        j,num = Counter(source.tolist()).most_common(1)[0]
        e["agreement"] = num/len(source) if j>=0 else 0
        e["reverse"] = num/(old==j).sum() if j>=0 else 0
        e["times"] = meta[:,0]/len(old)
        e["length"] = np.log(np.maximum(1,(meta[:,1]-meta[:,0])/300))
        e["clean"] = meta[:,4]-meta[:,5]
        middle = meta[:,:2].mean(1).astype(int)
        total = np.r_[0,np.cumsum((old==j)&(group==e["k"]))]
        e["stable"] = (total[np.minimum(len(old),middle+1500)]-total[np.maximum(0,middle-1500)])/3000
        e["energy"] = np.log(np.maximum(.00001,meta[:,6]))
    return rows


def choose(rows,t=.7,g=.12,local=.4,count=5,votes=10,rev=.55,spread=.15,duration=0,clean=0,stable=1,energy=-.2,agree=0,bonus=.8):
    for e in sorted(rows,key=lambda x:-(x["strength"]+bonus*x["agreement"])):
        # A large, unanimous margin can compensate for attenuation.
        clear = e["ratio"]==1 and e["gap"].min()>=.35 and e["score"].min()<t
        if not lab.accept(e,.58 if clear else t,g,.7) or e["votes"]<votes or e["reverse"]<(0.25 if clear else rev) or e["agreement"]<agree:
            continue
        if any(other["s"]==e["s"] and other["strength"]>e["strength"]-.06 for other in rows if other is not e):
            continue
        idx = e["idx"]
        merit = e["quality"] + duration*e["length"] + clean*e["clean"] + stable*e["stable"] + energy*e["energy"]
        idx = idx[e["local"][idx].min(1)>=(.25 if clear else local)]
        idx = idx[np.argsort(-merit[idx])[:count]]
        if len(idx)>=4 and np.ptp(e["times"][idx])>=(.05 if clear else spread):
            return e,idx
    return None


def expose(choice,meta,group,confidence,wi,size,anon):
    if not choice:
        return None
    e,idx = choice
    visible = np.zeros(len(group),bool)
    for i in idx:
        a,b = meta[i,:2].astype(int)
        mid = (a+b)//2
        half = int(meta[i,3]*50)-8
        visible[mid-half:mid+half] = True
    visible &= (group==e["k"]) & (confidence>=.55)
    words = visible[wi] & (anon==e["k"])
    if visible.sum()<600 or size[words].sum()<20:
        return None
    return e["s"],visible,words


def trials(n):
    with np.load(lab.OUT/f"{n}.tile.npz") as z:
        refs,v,meta = z["refs"],z["v"],z["meta"]
    names = lab.load(lab.D/(n+".check"))["V"]["trials"]
    enrolled = set(names)-{"full"}
    absent = set(refs)-enrolled
    assert len(absent)==16
    cases = [("full",None,set(refs)),("empty",None,absent)]
    cases.extend(("only",s,absent|{s}) for s in sorted(enrolled-set(names["full"].values())))
    cases.extend(("omit",s,set(refs)-{s}) for s in sorted(enrolled))
    for kind,target,keep in cases:
        mask = np.isin(refs,list(keep))
        matrix = np.concatenate([v[:len(refs)][mask],v[len(refs):]])
        yield kind,target,rank(refs[mask],matrix,meta),meta


def meeting(n):
    turns = lab.timeline(n,"N")
    post = np.load(lab.R/(n+".frames.npy")).astype("f")
    group = lab.frames(turns,len(post))
    confidence = 2*post.max(1)-post.sum(1)
    words = lab.words_for(n)
    wi = np.array([round(50*(a+b)) for a,b,w in words])
    valid = wi<len(group)
    size = np.array([len(lab.norm(w)) for _,_,w in words])[valid]
    anon = np.array(word_names(turns,{k:k for _,_,k in turns},words))[valid]
    people,_,_,_,ref,_ = metrics.table(lab.load(lab.R/(n+".truth.json")),[])
    truth = np.full(len(group),"",dtype="U16")
    y = np.where(ref.sum(0)==1,np.array(people)[ref.argmax(0)],"")
    truth[:len(y)] = y[:len(group)]
    return (group,confidence,wi[valid],size,anon),truth


def evaluate(options,phases,verbose=False):
    results = [defaultdict(Counter) for opt in options]
    for phase in phases:
        for n in lab.sessions(phase):
            args,truth = meeting(n)
            wi,size = args[2:4]
            old = lab.frames(lab.timeline(n,"V"),len(truth))
            covered = set()
            for kind,target,rows,meta in trials(n):
                align(rows,meta,args[0],old)
                for j,opt in enumerate(options):
                    r = results[j][kind]
                    r["total"]+=1
                    choice = choose(rows,**opt)
                    out = expose(choice,meta,*args)
                    if not out:
                        continue
                    s,visible,words = out
                    visible &= truth!=""
                    words &= truth[wi]!=""
                    right = int(((truth==s)&visible).sum())
                    wrong = int(visible.sum())-right
                    bad = int(size[words&(truth[wi]!=s)].sum())
                    ok = right>wrong and (kind!="only" or s==target)
                    r.update(hit=int(ok),wrong=int(not ok),cs=int(visible.sum()),bad_cs=wrong,
                             chars=int(size[words].sum()),bad=bad)
                    if kind=="only" and ok and j not in covered:
                        covered.add(j)
                        r["meetings"]+=1
                    if verbose and (not ok or bad>0 or wrong>50) and kind!="omit":
                        e,idx = choice
                        print(n,kind,s,ok,bad,wrong,e["score"].round(2),e["gap"].round(2),e["votes"],meta[idx,0].astype(int))
    return results


def fingerprint():
    import hashlib
    return hashlib.sha256(b"".join(Path("scripts",name+"_round11.py").read_bytes()
                                  for name in ("speaker","first","device"))).hexdigest()


def acceptable(row):
    return not row["wrong"] and row["bad"]*100<=row["chars"] and row["bad_cs"]*100<=row["cs"]


def real_ok(r):
    return (all(r[k]["total"]==n and acceptable(r[k]) for k,n in
                (("full",50),("empty",50),("only",71),("omit",212)))
            and r["full"]["hit"]>=40 and r["only"]["hit"]>=30 and r["only"]["meetings"]>=18
            and not r["empty"]["hit"])


def check():
    from scripts.first_round11 import evaluate as devices
    from scripts.cost_round10 import guard
    guard()
    options = [{},dict(t=.68),dict(t=.72),dict(stable=.95),dict(stable=1.05)]
    result = evaluate(options,["dev","one","two"])
    controls = {phase:[devices(phase,seed=s) for s in (12581,115901)] for phase in ("dev","one","two")}
    passed = all(r["newright"]>r["vright"] and not r["newfa"] and not r["newwrong"]
                 for phase in ("one","two") for r in controls[phase])
    report = dict(code=fingerprint(),real=result[0],control=controls,
                  stable=[real_ok(r) for r in result],options=options,
                  passed=passed and real_ok(result[0]))
    save(OUT/"public.json",report)
    print(report)


if __name__=="__main__":
    check()
