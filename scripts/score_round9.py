"""Score offline additions, preserving the complete original sequence."""
import sys
from functools import lru_cache
from collections import Counter
import numpy as np
from scripts.speaker_round9 import OUT,D,R,load,norm,original,names,save
from scripts.speaker_round8.score import edit,simulated
from scripts.speaker_round8.iterate import timeline,combine
from scripts.speaker_round8.protect import protected
from scripts.speaker_round8_result import strict_merge
from scripts.speaker_recovery.guard import trigger


def merge(old, extra):
    from bisect import bisect_left
    times=[w[0] for w in old]
    places={}
    for w in sorted(extra):
        a,b,t=w
        if not 0<=a<=b or not norm(t):
            continue
        i=bisect_left(times,a)
        if (i and old[i-1][1]>a) or (i<len(old) and (b>times[i] or a==times[i])):
            continue
        group=places.setdefault(i,[])
        if group and (group[-1][1]>a or group[-1][0]==a):
            continue
        group.append(w)
    result=[]
    for i,w in enumerate(old):
        result.extend(places.get(i,[]))
        result.append(w)
    result.extend(places.get(len(old),[]))
    return strict_merge(old,result)


@lru_cache(256)
def rows(n,m):
    return load(OUT/f"{n}.{m if len(m)>1 else 'local'+m}")


def propose(n,m,old):
    modes=m.split("+")
    extra=[]
    for group in zip(*(rows(n,k) for k in modes),strict=True):
        q=group[0]
        text=norm(q["text"])
        if not text or len(text)>9*(q["end"]-q["start"]) or any(text.count(text[i:i+2])>=3 for i in range(len(text)-1)):
            continue
        votes=sum(norm(r["text"])==text for r in group)
        if len(group)>1 and votes<2:
            continue
        if len(text)==1 and (votes<2 or q["prob"]<.7 or not {"A","D"}<={k[-1] for k in modes}):
            continue
        extra.extend([w["start"],w["end"],w["text"]] for w in q["words"] if q["start"]<=w["start"]<=w["end"]<=q["end"])
    return merge(old,extra)


@lru_cache(100)
def attribution(n):
    trials=load(D/(n+".check"))
    v,q=[{int(k):s for k,s in trials[m]["trials"]["full"].items()} for m in ("V","N")]
    return protected(timeline(n,"V"),timeline(n,"N"),v,q,"conservative")


def real(n,base,words):
    ref=load(R/(n+".trans.json"))
    low=np.load(D/(n+".low.npy"))
    added=Counter(map(tuple,words))-Counter(map(tuple,base))
    r=Counter()
    for (l,h,t),num in added.items():
        active=[z for z in ref if z[0]<=(l+h)/2<z[1]]
        r['added']+=num*len(norm(t))
        if not active:
            r['outside']+=num*len(norm(t))
    for i,(a,b,s,t) in enumerate(ref):
        if not any(a<=(l+h)/2<b for l,h,w in added):
            continue
        if any(j!=i and a<h and b>l for j,(l,h,_,_) in enumerate(ref)):
            continue
        before,after=[''.join(norm(w) for l,h,w in seq if a<=(l+h)/2<b) for seq in (base,words)]
        gain=edit(norm(t),before)-edit(norm(t),after)
        key=("single" if len(norm(t))==1 else "multi") if low[round(50*(a+b))] else "normal"
        r[key]+=gain
        r["improved" if gain>0 else "worse" if gain<0 else "equal"]+=1
    r["net"]=r["single"]+r["multi"]-r["outside"]
    return r


def score(phase,modes):
    stats={m:Counter() for m in modes}
    detail={m:{} for m in modes}
    for n in names(phase):
        base=original(n)
        for m in modes:
            if m=="old":
                w=strict_merge(base,combine(n,"adaptive")) if trigger(n) else base
            else:
                w=propose(n,m,base)
            if phase.startswith("real"):
                r=real(n,base,w)
            else:
                r=simulated(n,*attribution(n)[:1],w,attribution(n)[1])
            stats[m].update(r)
            detail[m][n]=r
    for m,r in stats.items():
        print(phase,m,dict(r) if phase.startswith("real") else [r[k] for k in ("covered","text","hit","edits")])
    save(OUT/(phase+".scores"),detail)


if __name__=="__main__":
    score(sys.argv[1],sys.argv[2:])
