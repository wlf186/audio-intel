"""Isolated interventions on CAM++ V2. No production writes."""
import sys
import json
import math
from collections import defaultdict, Counter
from unittest.mock import patch
from bisect import bisect_left
from functools import lru_cache

import numpy as np
from asr import pipeline, verification as v
from asr.enhancement import enhance_independent, merge_regions
from scripts.speaker_lab import features as f, metrics,evaluate
from scripts.speaker_round2 import acoustics as a, match
from scripts.speaker_round4.dev import score,reference
from scripts.speaker_round4.names import refs
from scripts.speaker_round4.trial import crop
from scripts.speaker_round5.run import native
from .scenes import c, D, R, idle, scene, noise, MODES

review = v.review_clusters


@lru_cache(maxsize=1)
def frozen_policy() -> dict:
    return json.loads((a.ROOT / "freeze.json").read_text(encoding="utf-8"))["policy"]


def correct(x,y,labels):
    ids,counts = np.unique(labels,return_counts=True)
    if len(ids)<2:
        return labels
    def sim(z):
        means = np.stack([v.unit(z[labels==k].mean(0)) for k in ids])
        return (z/np.maximum(1e-9,np.linalg.norm(z,axis=1,keepdims=True)))@means.T
    raw = sim(x)
    order = raw.argsort(1)
    margin = np.diff(np.take_along_axis(raw,order[:,-2:],axis=1)).ravel()
    pick = np.flatnonzero((ids[order[:,-1]]!=labels)&(margin<.12)&(margin>.015))
    pick = pick[margin[pick].argsort()[::-1][:len(x)//10]]
    out = labels.copy()
    if len(pick):
        wet = sim(y)
        for j in pick:
            i = order[j,-1]
            if counts[ids==labels[j]][0]>5 and wet[j].argmax()==i and wet[j,i]-np.partition(wet[j],-2)[-2]>.05:
                out[j] = ids[i]
    return out


def cluster(x,z,mode,seed=706):
    def fix(raw,labs,chunks):
        labs,noisy = review(raw,labs,chunks)
        if 'B' in mode:
            labs = correct(raw,z['enhanced'],labs)
        return labs,noisy
    with patch.object(v,'review_clusters',fix):
        return a.cluster(x,native(z),'B',seed)[0]


@lru_cache(64)
def virtual(i):
    groups,other = [],{}
    for idx in range(8):
        if idx==7:
            continue
        who = str(i*8+idx)
        raw = c.read(c.ROOT/f'v{who}_1.wav',0,6)
        if idx in [1,3,5]:
            raw = (raw+.3*raw.std()*noise(i,len(raw),800+idx)).astype('f')
        vec,tag = v.analyze_clips(f.model(),[raw])
        if vec is not None:
            groups.append((dict(id=who,name=who),[(dict(id=who),vec,dict(signal=tag))]))
            other[who] = a.embedding(raw)
    return groups,other,set(str(i*8+j) for j in range(7))


def quality(x):
    energy = np.sqrt(np.mean(x[:len(x)//320*320].reshape(-1,320)**2,1))
    lo,hi = np.percentile(energy,[10,90])
    return (1-lo/(hi+1e-9))*min(1,np.mean(energy>.18*hi)/.6)


def ranges(row):
    table = defaultdict(list)
    for l,h,k in row['turns']:
        table[k]
        first,last = round(l*16000),round(h*16000)
        n = last-first
        if n<48000:
            continue
        count = min(n//48000,max(2,math.ceil(n/96000)))
        for j in range(count):
            u,w = first+n*j//count,first+n*(j+1)//count
            ix = bisect_left(row['excluded'],u-23999)
            if ix==len(row['excluded']) or row['excluded'][ix]>=w:
                table[k].append((u,w))
    return table


def probes(row,x,y,mode,cache,model):
    def enc(track,u,w):
        key = track,u,w
        if key not in cache:
            raw = x[u:w]
            if track=='C':
                cache[key] = a.embedding(raw)
            else:
                clip = y[u:w] if track in ('E','wet') else raw
                if track in ('E','gain','hp'):
                    gain = min(8,.065/max(raw.std(),1e-6),.95/max(abs(raw).max(),1e-6))
                    if track=='hp':
                        from scipy.signal import butter,sosfilt
                        clip = sosfilt(butter(2,100,fs=16000,btype='highpass',output='sos'),raw)
                    else:
                        clip = raw if track=='gain' else .75*raw+.25*clip*(raw.std()/max(1e-6,clip.std()))
                    clip = np.clip(clip*gain,-.99,.99).astype('f')
                cache[key] = v.encode(model,clip)
        return cache[key]
    result = {}
    for k,items in ranges(row).items():
        limit = 36 if 'A' in mode else 12
        ids = np.linspace(0,len(items)-1,min(limit,len(items)),dtype=int)
        valid = [items[i] for i in ids if v.signal_quality(x[slice(*items[i])]) not in ('short','clipped')]
        if 'A' in mode and len(valid)>12:
            valid = [max([valid[i] for i in block], key=lambda t:quality(x[slice(*t)]))
                     for block in np.array_split(np.arange(len(valid)),12)]
        branch = mode if mode in ('gain','hp') else 'E' if 'E' in mode and y is not None else 'raw'
        original = [enc(branch,u,w) for u,w in valid]
        clean = None if y is None else [enc('wet',u,w) for u,w in valid]
        result[k] = original,clean,valid,enc
    return result


def predict(clips,entries,extra,mode):
    base = {k:(t[0],t[1],[]) for k,t in clips.items()}
    names,why = match.predict(base,entries,{},None)
    if 'C' not in mode or len(entries)<2:
        return names,why
    matrix = np.stack([e[1] for e in entries])
    for k,(raw,clean,times,enc) in clips.items():
        if why[k]!='low' or len(raw)<3:
            continue
        scores = matrix @ v.unit(np.mean(raw,0))
        best = scores.argmax()
        if scores[best]<.36 or scores[best]-np.partition(scores,-2)[-2]<.09:
            continue
        if any(np.mean((np.argmax(t@matrix.T,axis=1)==best)&((t@matrix.T)[:,best]>=.35))<.7
               for t in (np.stack(raw),np.stack(clean or raw))):
            continue
        e = entries[best]
        if e[0]['id'] in names.values() or np.median(e[2]@v.unit(np.mean(raw,0)))<.38:
            continue
        second = [enc('C',*times[j]) for j in np.linspace(0,len(times)-1,min(len(times),6),dtype=int)]
        found,_ = match.predict({k:(raw,clean,second)},entries,extra,frozen_policy())
        if found.get(k)==e[0]['id']:
            names.update(found)
            why[k]='rescued'
    return names,why


def evaluate_row(row,truth,x,y,templates,mode,cache,start=0):
    groups,extra,known = templates
    t = crop(row['turns'],start)
    ref = crop(truth,start)
    clips = probes(dict(row,turns=t),x,y,mode,cache,f.model())
    table = metrics.table(ref,t)
    def infer(omit=None):
        return predict(clips,evaluate.gallery(groups,omit),extra,mode)
    names,why = infer()
    ident = metrics.identity(table,known,names)
    m = table[2][1:,1:]
    for i,s in enumerate(table[0]):
        if s in known:
            other = infer(s)[0]
            votes = [m[:,[j for j,u in enumerate(table[1]) if other.get(u)==target]].sum(1) for target in set(other.values())]
            ident['fa'] += int(any(2*z[i]>z.sum() for z in votes))
            ident['unknown'] += 1
    stats = score(truth,row['turns'])
    stats.update(id=ident,why=Counter(why.values()),duration=int(table[2][1:].sum())/100)
    if not start:
        _,assignment = metrics.align(m)
        stats['each'] = {}
        for i,s in enumerate(table[0]):
            best = next((j for j,a in assignment.items() if a==i),None)
            cols = [j for j,u in enumerate(table[1]) if names.get(u)==s]
            stats['each'][s] = [int(table[2][i+1].sum()),int(table[2][i+1,0]),int(m[i,best]) if best is not None else 0,
                                int(s in known),int(2*m[i,cols].sum()>m[:,cols].sum())]
    return stats


def simulate(i,mode):
    name = f'{i}-{mode}'
    dest = D/f'{name}.full'
    if dest.exists():
        return
    idle()
    signal,meta = scene(i,mode)
    path = D/f'{name}.raw.wav'
    wet = D/f'{name}.wet.wav'
    c.wav(path,signal)
    x = c.read(path)
    with f.store(path) as store:
        vad = pipeline.run_vad(store,16000)
        rep = enhance_independent(path,wet,vad,lambda *_:None,lambda *_:None,
                                  speech_enhancement=True,background_denoise=True,
                                  speech_enhancement_strength=1.5,background_denoise_strength=.9)
        print(name,rep['status'],rep['reason'],rep['background_denoise'],flush=True)
        assert rep['reason']!='partial_fallback' and rep['status']!='fallback'
        original = np.load(D/f'{name}.npz')['vad']
        assert np.array_equal(original,[[s['start'],s['end']] for s in rep.get('speech_regions',vad)])
        y = c.read(wet) if rep['status']=='applied' else None
        extra = pipeline.run_vad(np.clip(x*8,-.99,.99),16000)
        regions = merge_regions(rep.get('speech_regions',vad),extra)
        desc = f.speaker_windows(store,regions)
        zd = dict(raw=f.windows(store,desc),bounds=np.array([w[:2] for w in desc]),
                  vad=np.array([[r['start'],r['end']] for r in regions]))
    path.unlink()
    wet.unlink(missing_ok=True)
    z = dict(np.load(D/f'{name}.npz'))
    row = cluster(x,z,'V')
    truth = meta['turns']
    tests = dict(V=row,B=cluster(x,z,'B'),D=cluster(x,zd,'V'),oracle=dict(turns=truth,excluded=[]))
    cache = {}
    out = {k:evaluate_row(tests.get(k,row),truth,x,y,virtual(i),k,cache)
           for k in ['V','A','B','C','D','E','gain','hp','oracle','ACE']}
    c.save(dest,out)
    print(name,flush=True)


if __name__=='__main__':
    for mode in MODES:
        simulate(int(sys.argv[1]),mode)
