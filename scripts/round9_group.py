"""Evaluate bounded local consolidation of anonymous speech."""
import numpy as np
from scripts.round9_compare import routing, extend
from scripts.score_round9 import original, strict_merge, combine, trigger, attribution, simulated, names, Counter
from asr.speaker_index import SpeakerIndex


def coherent(turns, words, gap):
    from scripts.speaker_round7.refine import runs
    from scripts.speaker_round3.refine import frames
    length=round(max(b for a,b,k in turns)*100)+1
    labels=frames(turns,length)
    chunks=[]
    for l,h,_ in words:
        if chunks and l-chunks[-1][1]<gap:
            chunks[-1][1]=max(h,chunks[-1][1])
        else:
            chunks.append([l,h])
    out=labels.copy()
    for l,h in chunks:
        if not .5<h-l<9:
            continue
        a,b=round(l*100),round(h*100)+1
        seg=labels[a:b]
        counts=np.bincount(seg[seg>=0])
        if len(counts) and counts.max()>.60*(b-a):
            out[a:b]=counts.argmax()
    return [[l/100,h/100,k] for l,h,k in runs(out)]


def screen(phase):
    with routing():
        stats={}
        for n in names(phase):
            v=original(n)
            seed=strict_merge(v,combine(n,'adaptive')) if trigger(n) else v
            t,k=attribution(n)
            for ms in ['G','K','A','GA','GK','GKA']:
                w=seed
                for m in ms:
                    w=extend(n,w,'dense'+m)
                for gap in [0,.25,.4]:
                    tt=coherent(t,w,gap) if gap else t
                    stats.setdefault((ms,gap),Counter()).update(simulated(n,tt,w,k))
        for ms in ['G','K','A','GA','GK','GKA']:
            s=stats[ms,0]
            print(phase,ms,s['text'],s['hit'],s['edits'],*[stats[ms,g]['hit'] for g in [.25,.4]])


if __name__=="__main__":
    import sys
    for phase in sys.argv[1:]:
        screen(phase)
