"""Retrospective weak-utterance clustering. Named spans are protected."""
from collections import Counter, defaultdict
from unittest.mock import patch

import numpy as np
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.ndimage import binary_closing, uniform_filter1d
from scipy.optimize import linear_sum_assignment
from scipy.spatial.distance import squareform

from scripts import round9_final as frozen
from scripts.round9_compare import extend
from scripts.bridge_speaker_round9 import supplement
from scripts.context_speaker_round9 import continuous, level
from scripts.round9_group import coherent
from scripts.score_round9 import attribution
from scripts.speaker_lab.features import model
from scripts.speaker_round3.refine import frames
from scripts.speaker_round7.refine import runs
from scripts.speaker_round8_result import paired
from scripts.speaker_round9 import D, OUT, c, names, save, idle, root

baseline = frozen.candidate


def words(n):
    return extend(n, supplement(n, baseline), "agc_22_hybrid")


def vectorize(phase):
    batch=[]
    for n in names(phase):
        target=OUT/(n+'.utterances.npz')
        if target.exists():continue
        w=words(n)
        t,k=attribution(n)
        track=frames(coherent(t,w,.4),round(max(b for a,b,_ in t)*100)+1)
        p,e,loud=level(n)
        length=min(len(p),len(e),len(track))
        probability=uniform_filter1d(p,11)[:length]
        energy=uniform_filter1d(e,13)[:length]
        weak=energy<.13*loud
        active=binary_closing(probability>.32,structure=np.ones(28)) & weak
        spans=[]
        for a,b,_ in runs(np.where(active,1,-1)):
            if b-a<70 or b-a>900:continue
            if not any(a<=50*(l+h)<b for l,h,_ in w):continue
            spans.append((a,b))
        wave=c.read(D/(n+'.wav'))
        filtered=continuous(n,'filter')
        wet=c.read(D/(n+'.enh.wav')) if (D/(n+'.enh.wav')).exists() else wave
        for a,b in spans:
            for x in (wave,filtered,wet):
                y=x[a*160:b*160]
                batch.append((n,a,b,np.clip(y*min(30,.08/(y.std()+1e-7)),-.99,.99).astype('f')))
        if not spans:np.savez(target,spans=[],vec=[])
    samples=defaultdict(list)
    spans=defaultdict(list)
    for i in range(0,len(batch),12):
        items=batch[i:i+12]
        out=model().generate(input=[item[-1] for item in items],cache={},is_final=True,batch_size=12)
        for (n,a,b,_),r in zip(items,np.concatenate([rr['spk_embedding'].detach().numpy() for rr in out]),strict=True):
            samples[n].append(r.reshape(-1))
            if (a,b) not in spans[n]:spans[n].append((a,b))
    for n in samples:np.savez(OUT/(n+'.utterances.npz'),vec=np.stack(samples[n]).reshape(-1,3,192),spans=spans[n])

def matrices(n):
    w=words(n)
    t,k=attribution(n)
    t=coherent(t,w,.4)
    p,e,loud=level(n)
    track=frames(t,min(len(p),len(e)))
    with np.load(OUT/(n+'.utterances.npz')) as data:
        spans=data['spans']
        vec=data['vec']
    if len(spans)<3:return w,t,k,track,spans,{}
    prob=uniform_filter1d(np.load(root(n)/(n+'.frames.npy')).astype('f'),11,axis=0)
    group=np.stack([prob[a:b].mean(0) for a,b in spans])
    def sim(x):
        y=x/np.maximum(np.linalg.norm(x,axis=-1,keepdims=True),1e-6)
        return y@y.T
    mat={}
    for i in range(3):
        mat[i]=sim(vec[:,i])
    mat[3]=(mat[0]+mat[1]+mat[2])/3
    mat[4]=sim(group)
    return w,t,k,track,spans,mat

def decision(data,params, *, merge_only=True):
    w,t,k,track,spans,m=data
    if not m:return t
    view,beta,cut=params
    dist=np.clip(1-((1-beta)*m[view]+beta*m[4]),0,2)
    labels=fcluster(linkage(squareform(dist,checks=False),method='average'),1-cut,criterion='distance')
    old=np.array([Counter(track[a:b]).most_common()[0][0] for a,b in spans])
    if merge_only and len(set(old)) <= len(set(labels)):
        return t
    if np.array_equal(np.equal.outer(old, old), np.equal.outer(labels, labels)):
        return t
    out=track.copy()
    index={}
    x=np.unique(old)
    y=np.unique(labels)
    score=np.array([[sum(b-a for (a,b),i,j in zip(spans,old,labels) if i==u and j==v) for u in x] for v in y])
    left,right=linear_sum_assignment(-score)
    for l,h in zip(left,right):
        if score[l,h]>0 and x[h]>=0 and x[h] not in k:index[y[l]]=x[h]
    for (a,b),lab in zip(spans,labels):
        if any(i in k for i in set(track[a:b])):continue
        l,h=max(0,a-8),min(len(out),b+8)
        out[l:h]=np.where(np.isin(track[l:h],list(k)),out[l:h],index.get(lab,100+lab))
    return [[a/100,b/100,j] for a,b,j in runs(out)]


def regression():
    frozen.seal()
    results = {}
    for phase in ("dev", "one", "two"):
        idle()
        vectorize(phase)
        trials = {}
        for n in names(phase):
            inputs = matrices(n)
            turns = decision(inputs, (3, .15, .42))
            with patch.object(frozen, "candidate", words), patch.object(frozen, "coherent", return_value=turns):
                trials[n] = frozen.evaluate(n)
        counts = sum((r["candidate"] for r in trials.values()), Counter())
        results[phase] = dict(counts=counts, interval=paired(trials, "candidate"))
    save(OUT / "utterance.json", results)
    print(results)


if __name__ == "__main__":
    regression()
