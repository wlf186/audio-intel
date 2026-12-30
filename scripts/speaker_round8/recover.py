"""Skip baseline-covered or loud proposals before decoding."""
import sys
from .data import D,R,c,np,samples,load
from .select import path,bypass,profile
from .decode import ranges,decode
from .sweep import level
from .gaps import candidates


def batch(phase,real):
    inputs=load(D/"split.json")[phase]["real"] if real else [n for n,*_ in samples(phase)]
    pending=[]
    root=R if real else D
    for n in inputs:
        if bypass(n) or profile(n)[0]<15:
            continue
        wet,_=ranges(root,n)
        p,power,loud=level(n)
        for mode in [path(n),"gapwet"]:
            dest=D/(n+"."+mode)
            if dest.exists():
                continue
            items=[]
            for a,b in candidates(n,mode):
                sl=slice(round(a*100),round(b*100))
                if power[sl].mean()>.06*loud or p[sl].mean()<.28:
                    continue
                items.append(dict(name=n,start=a,end=b,file=str(wet if mode=="gapwet" else root/(n+".wav")),
                                  mode=mode,boost=mode!="gapwet"))
            if not items:
                c.save(dest,[])
            pending.extend(items)
    if not pending:
        return
    print(len(pending),sum(r["end"]-r["start"] for r in pending))
    rows=decode(decode(pending,"transcribe",12),"align",12)
    for n,m in set((q["name"],q["mode"]) for q in rows):
        c.save(D/(n+"."+m),[q for q in rows if q["name"]==n and q["mode"]==m])


if __name__=="__main__":
    batch(sys.argv[1],"real" in sys.argv)
