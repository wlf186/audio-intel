"""Separate frozen ASR coverage from word assignment errors."""
import json
import numpy as np
from asr.pipeline import combine_vad
from scripts.speaker_lab import metrics
from scripts.speaker_lab.corpus import save
from .prepare import S, D, cases


def measure(n):
    truth = json.loads((S/(n+".json")).read_text())["turns"]
    with np.load(S/(n+".npz")) as z:
        chunks = combine_vad([dict(start=a,end=b) for a,b in z["vad"]],max(b for a,b,s in truth)+1)
    people,_,_,_,ref,hyp = metrics.table(truth,[[c["start"],c["end"],0] for c in chunks])
    weak = [i for i,s in enumerate(people) if "all" in n or int(s)%8>=4]
    mask = (ref.sum(0)==1)&np.isin(ref.argmax(0),weak)
    words = json.loads((D/(n+".words.json")).read_text())
    no_words = 0
    for a,b,s in truth:
        if people.index(s) in weak and not any(a<=(l+r)/2<b for l,r,_ in words):
            no_words += 1
    return dict(duration=int(mask.sum())/100,outside=int((mask&(hyp==0)).sum())/100,
                turns_without_word=no_words)


if __name__=="__main__":
    save(D/"coverage.json",{n:measure(n) for n in cases("dev")+cases("held") if (D/(n+".words.json")).exists()})
