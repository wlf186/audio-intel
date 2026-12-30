"""Check display names under full enrollment and held-out identities."""
from collections import Counter
from scripts.round9_final import sandbox, routing, candidate, seal, coherent
from scripts.check_speaker_identity import intersect
from scripts.speaker_round8.protect import protected
from scripts.speaker_round8.score import metrics,match
from scripts.speaker_round8.iterate import timeline
from scripts.round9_policy import short
from scripts import score_round9 as score
from scripts.speaker_round9 import load,save,OUT,D,R,norm,original


def verify(n,src,review=None):
    original_turns=timeline(n,"V")
    new=timeline(n,"N")
    ref=[z[:3] for z in load(src/(n+".ref"))]
    check=load(src/(n+".check"))
    known=set(check["V"]["trials"])-{"full"}
    words=candidate(n)
    out=[Counter(),Counter()]
    for trial in sorted(known|{"full"}):
        v,q=[{int(k):s for k,s in check[m]["trials"][trial].items()} for m in ("V","N")]
        t,ids=protected(original_turns,new,v,q,"conservative")
        clipped=intersect(original_turns,t,v,ids)
        grouped=coherent(t,words,.4) if review is None else review(t,words,ids)
        clipped=intersect(clipped,grouped,ids,ids)
        for r,turns,people in [(out[0],original_turns,v),(out[1],clipped,ids)]:
            tab=metrics.table(ref,turns)
            if trial=="full":
                info=metrics.identity(tab,known,people)
                r.update(correct=info["correct"],wrong=info["accepted"]-info["correct"],
                         wrong_frames=info["named_frames"]-info["right_frames"])
            else:
                grid=tab[2][1:,1:]
                for s in set(people.values()):
                    w=grid[:,[j for j,k in enumerate(tab[1]) if people.get(k)==s]].sum(1)
                    if 2*w[tab[0].index(trial)]>w.sum():
                        r["fa"]+=1
                        break
    return out


def added_words():
    result=Counter()
    for n in load(OUT/"real.json")["rows"]:
        old=original(n)
        words=short(n,old)
        fresh=Counter(map(tuple,words))-Counter(map(tuple,old))
        turns,_=score.attribution(n)
        truth=load(R/(n+".truth.json"))
        _,mapping,*_=match(old,turns,truth)
        from asr.speaker_index import SpeakerIndex
        idx=SpeakerIndex([dict(start=a,end=b,speaker=str(k)) for a,b,k in turns])
        for (l,h,t),count in fresh.items():
            speakers=[s for a,b,s in truth if a<=(l+h)/2<b]
            if len(speakers)==1:
                key="right" if speakers[0]==mapping.get(idx.speaker_at(l,h)) else "wrong"
            else:
                key="overlap" if speakers else "outside"
            result[key]+=len(norm(t))*count
    return result


def main():
    seal()
    report={}
    for phase,size in [("dev",8),("one",16),("two",16),("large",62),("mix5",102),("fresh",32)]:
        data=load(OUT/(phase+".final"))
        assert len(data["rows"])==size
        with (sandbox() if phase=="fresh" else routing()):
            rows={n:verify(n,OUT if phase=="fresh" else D) for n in data["rows"]}
        groups=[sum((r[i] for r in rows.values()),Counter()) for i in range(2)]
        report[phase]=dict(totals=groups,rows=rows)
        print(phase,groups)
    report["added"]=added_words()
    print(report["added"])
    save(OUT/"audit.json",report)


if __name__=="__main__":
    main()
