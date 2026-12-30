"""Background counterfactuals on public enrollment and disjoint query devices."""
import json
from collections import Counter
import numpy as np
import soundfile as sf
from .scenes import R, D, c, noise, rms, idle
from scripts.speaker_lab.features import model
from asr import verification as v


def probe(x,room,seed):
    if room is None:
        return x
    return (x+noise(room,len(x),seed)*rms(x)).astype('f')


def run():
    keys = [s for s in sorted(json.loads((R/'devices.json').read_text()))
            if sf.info(R/f'vp{s}.wav').frames>=80000 and sf.info(R/f'q{s}.wav').frames>=144000]
    keys = list(np.random.default_rng(612).permutation(keys)[:32])
    assert len(keys)==32
    rows = []
    for i,s in enumerate(keys):
        idle()
        ref = c.read(R/f'vp{s}.wav',0,5)
        query = c.read(R/f'q{s}.wav',0,9)
        rows.append([(v.encode(model(),probe(ref,r,i+200)),
                      [v.encode(model(),t) for t in np.split(probe(query,r,i+900),3)])
                     for r in (i%2,1-i%2,None)])
    results = {}
    for k,l,h in [('clean',2,2),('clean_noisy',2,0),('noisy_clean',0,2),('same',0,0),('changed',0,1)]:
        counts = Counter()
        gallery = [(dict(id=i,name=str(i)),r[l][0],r[l][0][None,:],True) for i,r in enumerate(rows)]
        matrix = np.stack([e[1] for e in gallery])
        for i,r in enumerate(rows):
            clips = r[h][1]
            top = int((matrix@v.unit(np.mean(clips,0))).argmax())
            counts['top1'] += int(top==i)
            counts['other_room'] += int(top%2!=i%2)
            hit,_ = v.decide(clips,None,gallery)
            counts['correct'] += int(hit is not None and hit['person_id']==i)
            counts['wrong'] += int(hit is not None and hit['person_id']!=i)
            counts['unknown'] += int(v.decide(clips,None,gallery[:i]+gallery[i+1:])[0] is not None)
        results[k] = counts
    c.save(D/'pairs.json',results)


if __name__=='__main__':
    run()
