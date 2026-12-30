"""Compare retrospective extensions with immutable prior and current extra words."""
import sys
from contextlib import contextmanager
from unittest.mock import patch
from scripts.score_round9 import OUT,D,load,original,merge,rows,Counter,strict_merge,combine,trigger,attribution,simulated,names,save
from scripts.round9_anchor import anchored,norm
from scripts.speaker_round8 import select, iterate, sweep


@contextmanager
def routing():
    # Previous mixtures were cleaned. Only route waveform/posterior reads.
    with patch.object(select,"R",OUT),patch.object(iterate,"R",OUT),patch.object(sweep,"R",OUT):
        yield


def extend(n,seed,mode="denseG",minimum=1):
    extra=[]
    for item in rows(n,mode):
        a,b=item["start"],item["end"]
        new=[[w['start'],w['end'],w['text']] for w in item['words'] if norm(w['text']) and a<=w['start']<=w['end']<=b]
        text="".join(norm(w) for l,h,w in new)
        if len(text)<2 or len(text)>9*(b-a) or any(text.count(text[i:i+2])>=3 for i in range(len(text)-1)):
            continue
        existing=[w for w in seed if a<=(w[0]+w[1])/2<b]
        if existing:
            if sum(norm(w) in text for l,h,w in existing)<minimum:
                continue
            new=anchored(existing,new)
        extra.extend(new)
    return merge(seed,extra)


def run(phase):
    summary={}
    with routing():
        for n in names(phase):
            base=original(n)
            seed=strict_merge(base,combine(n,"adaptive")) if trigger(n) else base
            t,k=attribution(n)
            variants=[seed,extend(n,seed),extend(n,seed,minimum=2),extend(n,base)]
            summary[n]=[simulated(n,t,w,k) for w in variants]
    for i in range(4):
        r=Counter()
        for results in summary.values():
            r.update(results[i])
        print(phase,i,r["text"],r["hit"],r["edits"])
    save(OUT/(phase+".extensions"),summary)


if __name__=="__main__":
    for phase in sys.argv[1:]:
        run(phase)
