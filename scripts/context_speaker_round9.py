"""Regression probe. Local gain compression with longer acoustic context."""
from collections import Counter
from functools import lru_cache
from unittest.mock import patch

import numpy as np
from scipy import signal
from scipy.ndimage import maximum_filter1d, uniform_filter1d

from scripts import round9_final as frozen
from scripts.bridge_speaker_round9 import supplement
from scripts.round9_compare import extend
from scripts.speaker_round8.decode import stage, settings, resolve_asr_model, asr_aligner_model, gpu_lease
from scripts.speaker_round8.sweep import level
from scripts.speaker_round8_result import paired
from scripts.speaker_round9 import OUT, SR, c, idle, root, names, save, decode


@lru_cache(12)
def continuous(n,kind):
    x=c.read(root(n)/(n+'.wav'))
    z=signal.stft(x,SR,nperseg=480,noverlap=320,nfft=512)[2]
    power=abs(z)**2
    p=np.load(root(n)/(n+'.frames.npy')).max(1)
    ix=np.flatnonzero(p[:power.shape[1]]<.1)
    if len(ix)<20:ix=np.argsort(power.sum(0))[:50]
    floor=np.maximum(np.median(power[:,ix],axis=1,keepdims=True)/.693,1e-13)
    peak=maximum_filter1d(uniform_filter1d(power.sum(0),16),24)
    normgain=np.sqrt(np.quantile(peak,.92)/np.maximum(peak,1e-11)).clip(.3,18)
    if kind=="raw":mask=1
    else:
        snr=uniform_filter1d(power/floor,7,axis=1)
        mask=(1-1/np.maximum(snr,1e-7)).clip(.07,1)
        if kind=='hybrid':
            confidence=(normgain/5).clip(0,1)
            mask=1-(1-mask)*confidence
    y=signal.istft(z*mask*normgain**.88,SR,nperseg=480,noverlap=320,nfft=512)[1]
    return np.clip(y*min(8,.065/(y.std()+1e-8)),-.99,.99).astype('f')

def chunks(n,method):
    _,duration,kind=method.split('_')
    duration=int(duration)
    p,e,loud=level(n)
    quiet=uniform_filter1d(e,14)<.16*loud
    activity=uniform_filter1d(p,10)
    edges=[0]
    while min(len(quiet),len(p))-edges[-1]>duration*130:
        mid=edges[-1]+duration*100
        ix=np.arange(mid-240,mid+240).clip(0,min(len(quiet),len(p))-1)
        cost=activity[ix]+.01*np.abs(ix-mid)/100+1-quiet[ix]
        edges.append(int(ix[cost.argmin()]))
    edges.append(min(len(quiet),len(p))-1)
    for a,b in zip(edges,edges[1:]):
        if np.sum(quiet[a:b] & (activity[a:b]>.38))<35:continue
        yield a/100,b/100

def run(phase,methods):
    pending=[]
    for n in names(phase):
        for m in methods:
            if (OUT/(n+"."+m)).exists():continue
            items=[dict(name=n,mode=m,start=a,end=b) for a,b in chunks(n,m)]
            if not items:save(OUT/(n+'.'+m),[])
            pending.extend(items)
    def read(items):
        return [(continuous(q['name'],q['mode'].split('_')[-1])[round(q["start"]*SR):round(q["end"]*SR)],SR) for q in items]
    if pending:
        for op,m in [('transcribe',resolve_asr_model('qwen3-asr-1.7b')),('align',asr_aligner_model())]:
            idle()
            with gpu_lease():
                pending=getattr(stage,op).__wrapped__(dict(chunks=pending,batch_size=10,model_path=str(settings.models_dir/m['name'])),read)['chunks']
        for n,m in set((q['name'],q['mode']) for q in pending):
            save(OUT/(n+'.'+m),[q for q in pending if q['name']==n and q['mode']==m])

def regression() -> None:
    frozen.seal()
    baseline = frozen.candidate
    results = {}

    def alternative(n):
        return extend(n, supplement(n, baseline), "agc_22_hybrid")

    for phase in ("dev", "one", "two"):
        decode(names(phase), "K", "dense")
        run(phase, ["agc_22_hybrid"])
        with frozen.routing(), patch.object(frozen, "candidate", alternative):
            trials = {n: frozen.evaluate(n) for n in names(phase)}
        counts = sum((r["candidate"] for r in trials.values()), Counter())
        results[phase] = dict(counts=counts, interval=paired(trials, "candidate"))
    print(results)
    save(OUT / "context.json", results)


if __name__ == "__main__":
    regression()
