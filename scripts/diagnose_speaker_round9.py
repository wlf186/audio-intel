"""Reference-only diagnostic. Never substitute oracle choices for inference."""
from collections import Counter
from scripts.speaker_round9 import D,OUT,load,save,original,norm,names
from scripts.round9_final import candidate
from scripts.round9_anchor import anchored
from scripts.score_round9 import edit,merge
from scripts.speaker_recovery.limit import bound


def proposals(n):
    for folder in (D,OUT):
        for f in folder.glob(n+".*"):
            suffix=f.name[len(n)+1:]
            if suffix in {"dry","oracle","ideal","base"} or suffix.startswith(("dry","ideal","oracle")):
                continue
            if f.suffix in (".wav",".npz",".npy") or f.stat().st_size>1000000:
                continue
            try:
                data=load(f)
            except (ValueError,UnicodeError):
                continue
            if not isinstance(data,list):
                continue
            for row in data:
                if not isinstance(row,dict) or not {"start","end","words"}<=row.keys():
                    continue
                words=[[w["start"],w["end"],w["text"]] for w in row["words"] if norm(w["text"])]
                if words:
                    yield words


def audit(phase):
    r=Counter()
    for n in names(phase):
        base=original(n)
        proposed=candidate(n)
        variants=list(proposals(n))
        for a,b,_,t,v in load(D/(n+".ref")):
            if v!=-44:
                continue
            def inside(seq):
                return [w for w in seq if a<=sum(w[:2])*.5<b]
            def text(seq):
                return "".join(norm(w[2]) for w in seq)
            ref=norm(t)
            old=inside(base)
            current=inside(proposed)
            limit=len(ref)//5
            if edit(ref,text(current))<=limit:
                r["text_ok"]+=1
                continue
            if bound(ref,text(old))>limit:
                r["locked"]+=1
                continue
            choices={tuple(map(tuple,inside(seq))) for seq in variants}
            choices.discard(())
            if edit(ref,text(old))<=limit:
                r["lost"]+=1
            elif any(edit(ref,text(merge(seed,anchored(seed,h))))<=limit for h in choices for seed in (current,old)):
                r["available"]+=1
            elif any(edit(ref,text(h))<=limit for h in choices):
                r["alignment"]+=1
            else:
                r["acoustic"]+=1
    print(phase,r)
    return r


if __name__=="__main__":
    save(OUT/"ceiling.json",{p:audit(p) for p in ["dev","one","two"]})
