"""Literal identity, anonymous attribution, and transcription recovery scored separately."""
from collections import Counter,defaultdict
from .iterate import timeline,combine
from .score import metrics,simulated,real,energy
from .data import D,R,load,np,c,sys,samples


def identity(truth,t,trials):
    tab=metrics.table(truth,t)
    known=set(trials)-{"full"}
    convert=lambda d:{int(k):v for k,v in d.items()}
    names=convert(trials["full"])
    stats=metrics.identity(tab,known,names)
    for s in known:
        other=convert(trials[s])
        m=tab[2][1:,1:]
        for k in set(other.values()):
            v=m[:,[j for j,x in enumerate(tab[1]) if other.get(x)==k]].sum(1)
            if 2*v[tab[0].index(s)]>v.sum():
                stats["fa"]+=1
                break
    return dict(correct=stats["correct"],wrong=stats["accepted"]-stats["correct"],
                fa=stats["fa"],seconds=(stats["named_frames"]-stats["right_frames"])/100),names


def report(phase,tag,gap):
    data=defaultdict(Counter)
    sim={n:k for n,src,k,room in samples(phase)}
    rows={}
    for n in load(D/"split.json")[phase]["real"]+list(sim):
        file=D/(n+"."+tag)
        if not file.exists():
            continue
        group=sim.get(n,"real")
        truth=[a[:3] for a in load(D/(n+".ref"))] if n in sim else load(R/(n+".truth.json"))
        rows[n]={}
        for arm,item in load(file).items():
            t=timeline(n,arm)
            result,names=identity(truth,t,item["trials"])
            result.update(n=1,der=item["der"]*100)
            if n in sim:
                words=combine(n,"base" if arm=="V" else gap)
                result.update(simulated(n,t,words,names))
            elif (D/(n+".real")).exists() or (R/(n+".words.json")).exists():
                energy(n)
                h,l=real(n,t)
                result.update(low=int(l[0]),error=int(l[1]),normal=int(h[0]),normal_err=int(h[1]))
            rows[n][arm]=result
            data[group,arm].update(result)
    for (g,k),a in data.items():
        print(g,k,a['n'],round(a['der']/a['n'],2),a['correct'],a['wrong'],a['fa'],round(a['seconds'],2),
              a['error'],a['low'],a['hit'],a['total'],a['edits'])
    c.save(D/f"{phase}-{tag}-{gap}.json",rows)


if __name__=="__main__":
    report(*sys.argv[1:])
