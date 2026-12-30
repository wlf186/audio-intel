from collections import Counter,defaultdict
from .data import D,R,sys,samples,np,load,c
from .score import metrics,real,simulated,energy
from .iterate import timeline,combine
from .protect import protected


def test(n,policy,words,truth):
    if policy=="adaptive":
        from .select import bypass
        policy="V" if bypass(n) else "conservative"
    item=load(D/(n+".check"))
    orig=timeline(n,"V")
    fresh=timeline(n,"N")
    def decide(trial):
        old,new=[{int(k):v for k,v in item[m]["trials"][trial].items()} for m in ("V","N")]
        if policy=="V":
            return orig,old
        if policy=="N":
            return fresh,new
        if policy=="gate":
            return (fresh,new) if set(old.values())==set(new.values()) else (orig,old)
        return protected(orig,fresh,old,new,policy)
    t,names=decide("full")
    known=set(item["V"]["trials"])-{"full"}
    tab=metrics.table(truth,t)
    ident=metrics.identity(tab,known,names)
    for s in known:
        u,trial=decide(s)
        matrix=metrics.table(truth,u)
        votes=matrix[2][1:,1:]
        for k in set(trial.values()):
            v=votes[:,[j for j,x in enumerate(matrix[1]) if trial.get(x)==k]].sum(1)
            if 2*v[matrix[0].index(s)]>v.sum():
                ident["fa"]+=1
                break
    r=dict(correct=ident["correct"],wrong=ident["accepted"]-ident["correct"],
           fa=ident["fa"],seconds=(ident["named_frames"]-ident["right_frames"])/100,
           n=1,der=100*metrics.separation(tab)["der"])
    if words is not None:
        r.update(simulated(n,t,words,names))
    else:
        h,l=real(n,t)
        r.update(low=int(l[0]),error=int(l[1]),normal=int(h[0]),normal_err=int(h[1]))
    return r


def report(phase,gap,policies):
    data=defaultdict(Counter)
    sim={n:k for n,src,k,room in samples(phase)}
    rows={}
    for n in load(D/"split.json")[phase]["real"]+list(sim):
        group=sim.get(n,"real")
        truth=[t[:3] for t in load(D/(n+".ref"))] if n in sim else load(R/(n+".truth.json"))
        if n not in sim:
            energy(n)
        rows[n]={}
        for k in policies:
            w=combine(n,"base" if k=="V" else gap) if n in sim else None
            r=test(n,k,w,truth)
            rows[n][k]=r
            data[group,k].update(r)
    for (g,k),a in data.items():
        print(g,k,a['n'],round(a['der']/a['n'],2),a['correct'],a['wrong'],a['fa'],round(a['seconds'],2),
              a['error'],a['low'],a['hit'],a['total'],a['edits'])
    c.save(D/f"{phase}-{'-'.join(policies)}-{gap}.json",rows)


if __name__=="__main__":
    report(sys.argv[1],sys.argv[2],sys.argv[3:])
