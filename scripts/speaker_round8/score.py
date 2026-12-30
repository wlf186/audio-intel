"""Reference data is only accessed by the scorer."""
import collections
from scripts.speaker_lab import metrics
from asr.speaker_index import SpeakerIndex
from .data import D,R,np,load,norm
from .gaps import original
from scripts.speaker_round7.refine import runs


def edit(a,b):
    last=list(range(len(b)+1))
    for i,x in enumerate(a):
        row=[i+1]
        for j,y in enumerate(b):
            row.append(min(last[j]+(x!=y),last[j+1]+1,row[j]+1))
        last=row
    return last[-1]


def match(words,turns,truth):
    idx=SpeakerIndex([dict(start=a,end=b,speaker=str(k)) for a,b,k in turns])
    labels=[idx.speaker_at(a,b) for a,b,w in words]
    speakers,ids,grid,_,ref,_=metrics.table(truth,[[a,b,k] for (a,b,w),k in zip(words,labels)])
    _,m=metrics.align(grid[1:,1:])
    lookup={s:speakers[m[i]] if i in m else None for i,s in enumerate(ids)}
    return labels,lookup,speakers,ref


def simulated(n,turns,words,names=None):
    ref=load(D/(n+".ref"))
    truth=[t[:3] for t in ref]
    labels,m,_,_=match(words,turns,truth)
    scores=collections.Counter()
    for a,b,s,t,level in ref:
        if level==-24 and "mix" in n:
            continue
        toks=[(norm(w),k) for (l,h,w),k in zip(words,labels) if a<=(l+h)/2<b]
        pred="".join(w for w,k in toks)
        correct=sum(len(w) for w,k in toks if m[k]==s)
        wrong=any(names and int(k) in names and names[int(k)]!=s for w,k in toks)
        ok=edit(norm(t),pred)<=.2*len(norm(t))
        scores.update(dict(total=1,covered=int(bool(pred)),text=int(ok),
                           hit=int(ok and correct>=.90*len(pred) and not wrong),chars=len(norm(t)),
                           edits=edit(norm(t),pred),assigned=correct,words=len(pred)))
    return scores


def real(n,turns):
    words=original(n)
    truth=load(R/(n+".truth.json"))
    labels,m,speakers,ref=match(words,turns,truth)
    active=np.where(ref.sum(0)==1,ref.argmax(0),-1)
    low=np.load(D/(n+".low.npy"))
    count=np.zeros((2,2),int)
    for (a,b,w),k in zip(words,labels):
        i=round(50*(a+b))
        if i<len(active) and active[i]>=0:
            count[int(low[i])] += len(norm(w))*np.array([1,m[k]!=speakers[active[i]]])
    return count


def energy(n):
    from .data import c
    dest=D/(n+".low.npy")
    if dest.exists():
        return
    x=c.read(R/(n+".wav"))
    truth=load(R/(n+".truth.json"))
    ref=metrics.table(truth,[])[4]
    spans=runs(np.where(ref.sum(0)==1,ref.argmax(0),-1))
    energy=[np.mean(x[a*160:b*160]**2) for a,b,k in spans]
    low=np.zeros(max(len(x)//160+200,len(ref[0])+200),bool)
    q=np.quantile(energy,.25)
    for (a,b,k),e in zip(spans,energy):
        low[a:b]=e<=q
    np.save(dest,low)
