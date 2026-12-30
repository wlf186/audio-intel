"""V2 voiceprint checks with matched trials and leave-one-out negatives."""
from functools import lru_cache
from unittest.mock import patch
from scripts.speaker_round7.evaluate import lab
from .iterate import timeline
from .data import D,R,np,c,load,samples,idle,sys
from .score import metrics


@lru_cache(2)
def templates(src):
    with patch.object(lab.a,"embedding",lambda x:np.ones(1)):
        return lab.refs(src)[:3]


def verify(n,src,root,arms,phase):
    dest=D/(n+"."+phase)
    if dest.exists():
        return
    idle()
    x=c.read(root/(n+".wav"))
    wet=root/(n+".enh.wav")
    y=c.read(wet) if wet.exists() else None
    truth=lab.reference(n) if root==R else [t[:3] for t in load(D/(n+".ref"))]
    groups,extra,known=templates(src)
    row=load(D/(n+".v2"))
    cache={}
    out={}
    for k in arms:
        turns=timeline(n,k)
        tab=metrics.table(truth,turns)
        clips=lab.probes(dict(row,turns=turns),x,y,"V",cache,lab.f.model())
        trials={}
        for omit in [None]+[s for s in tab[0] if s in known]:
            entries=lab.evaluate.gallery(groups,omit)
            names,_=lab.predict(clips,entries,{},"V")
            trials[omit or "full"]=names
        out[k]=dict(der=lab.score(truth,turns)["der"],trials=trials)
    c.save(dest,out)
    print(n,[round(r['der'],3) for r in out.values()])


if __name__=="__main__":
    phase,i,tag,*arms=sys.argv[1:]
    items=[(n,n,R) for n in load(D/"split.json")[phase]["real"]]+[(n,src,D) for n,src,*_ in samples(phase)]
    for n,src,root in items[int(i)::5]:
        verify(n,src,root,arms,tag)
