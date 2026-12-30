"""Frozen validation, separating anonymous word assignments from displayed identities."""
import sys
import hashlib
from contextlib import ExitStack,contextmanager
from unittest.mock import patch
from pathlib import Path
from collections import Counter
from scripts import score_round9 as score
from scripts import speaker_round9 as lab
from scripts import check_speaker_large as large
from scripts.speaker_round8 import decode, filter, gaps, iterate, recover, search, select, sweep
from scripts.speaker_round8 import score as metric
from scripts.speaker_round8_result import paired
from scripts.round9_compare import routing,extend
from scripts.round9_group import coherent
from scripts.speaker_round9 import D,OUT,load,save,names,original


@contextmanager
def sandbox():
    with ExitStack() as stack:
        for mod in [lab,score,large,decode,filter,gaps,iterate,recover,search,select,sweep,metric]:
            stack.enter_context(patch.object(mod,"D",OUT))
        yield


def fresh_decode():
    from scripts.round9_fresh import fresh
    data=[(n,src,"mix0",room) for n,src,_,room in fresh()]
    with sandbox(),patch.object(recover,"samples",lambda _:data):
        recover.batch("fresh",False)
        lab.decode([n for n,*_ in data],"GA","dense")


def candidate(n):
    base=original(n)
    seed=score.strict_merge(base,iterate.combine(n,"adaptive")) if score.trigger(n) else base
    words=extend(n,extend(n,seed),"denseA")
    return score.strict_merge(base,words)


def evaluate(n):
    base=original(n)
    words=candidate(n)
    old=iterate.timeline(n,"V")
    t,k=score.attribution(n)
    grouped=coherent(t,words,.4)
    ref=load(score.D/(n+".ref"))
    truth=[r[:3] for r in ref]
    # The anonymous group may change. Only original, independently agreed
    # names can remain visible. Supplemental words are always anonymous.
    trials=load(score.D/(n+".check"))
    v={int(i):s for i,s in trials["V"]["trials"]["full"].items()}
    from asr.speaker_index import SpeakerIndex
    def index(turns):
        return SpeakerIndex([dict(start=a,end=b,speaker=str(i)) for a,b,i in turns])
    before,after,final=index(old),index(t),index(grouped)
    labels,m,*_=metric.match(words,grouped,truth)
    aliases={}
    for a,b,w in base:
        s=v.get(int(before.speaker_at(a,b)))
        if s and s==k.get(int(after.speaker_at(a,b)))==k.get(int(final.speaker_at(a,b))):
            aliases[a,b,w]=s
    r=Counter()
    for a,b,s,text,level in ref:
        if level==-24:
            continue
        toks=[(lab.norm(w[2]),i,aliases.get(tuple(w))) for w,i in zip(words,labels) if a<=(w[0]+w[1])/2<b]
        pred="".join(w for w,i,x in toks)
        correct=sum(len(w) for w,i,x in toks if m[i]==s)
        wrong=any(x and x!=s for w,i,x in toks)
        edits=metric.edit(lab.norm(text),pred)
        ok=bool(pred) and edits<=.2*len(lab.norm(text))
        r.update(total=1,hit=int(ok and correct>=.9*len(pred) and not wrong),text=int(ok),
                 covered=int(bool(pred)),edits=edits,wrong_named_chars=sum(len(w) for w,i,x in toks if x and x!=s))
    return dict(V=search.test(n,"V",base,truth),candidate=r)


def seal():
    files=[*Path("scripts").glob("round9_*.py"),Path(lab.__file__),Path(score.__file__)]
    hashes={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in files}
    dest=OUT/"frozen.json"
    if not dest.exists():
        save(dest,hashes)
    if hashes!=load(dest):
        raise ValueError("Frozen candidate changed")


def run(phase):
    with (sandbox() if phase=="fresh" else routing()):
        keys=sorted(f.stem for f in OUT.glob("fresh*.ref")) if phase=="fresh" else names(phase)
        assert keys
        rows={n:evaluate(n) for n in keys}
    out={}
    for arm in ("V","candidate"):
        total=Counter()
        for r in rows.values():
            total.update(r[arm])
        out[arm]={k:total[k] for k in ("total","hit","text","edits","wrong_named_chars") if k in total}
    if phase!="mix5":
        out["interval"]=paired(rows,"candidate")
    print(phase,out)
    save(OUT/(phase+".final"),dict(rows=rows,summary=out))


if __name__=="__main__":
    for phase in sys.argv[1:]:
        if phase=="prepare":
            fresh_decode()
        else:
            seal()
            run(phase)
