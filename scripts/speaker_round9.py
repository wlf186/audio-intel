"""Local-only paired weak speech recovery. References stay outside inference."""
import sys
import json
from collections import Counter, defaultdict
from pathlib import Path
from functools import lru_cache

import numpy as np
from scipy.ndimage import uniform_filter1d
from scripts.speaker_round8.data import D, R, SR, c, load, norm, samples, idle
from scripts.speaker_round8.gaps import original
from scripts.speaker_round7.refine import runs

OUT = Path("tmp/splab9")


def save(path, data):
    temp = path.with_suffix(".part")
    temp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf8")
    temp.replace(path)


def root(n):
    return OUT if n.startswith(("large-","fresh-")) else D if (D/(n+".wav")).exists() else R


@lru_cache(1)
def gt():
    import torch
    from asr.gtcrn import GTCRN
    from asr.enhancement import asr_enhancement_model, settings, model_installation
    m = asr_enhancement_model()
    assert model_installation(settings.models_dir, m)["installed"]
    model = GTCRN().eval()
    model.load_state_dict(torch.load(settings.models_dir/m["name"]/m["required_files"][0],
                                     map_location="cpu", weights_only=True)["model"])
    return model


def views(x, modes):
    import torch
    x = x.astype("f")
    def boost(y):
        return np.clip(y*min(25,.06/(y.std()+1e-7)), -.99,.99).astype("f")
    out = {"A":boost(x)}
    if set(modes) <= {"A"}:
        return out
    with torch.inference_mode():
        win = torch.hann_window(512).sqrt()
        gain = min(10**1.2, max(1,.063/(np.sqrt(np.mean(x*x))+1e-9)), max(1,.7/(abs(x).max()+1e-9)))
        z = torch.stft(torch.from_numpy(x*gain),512,256,512,win,return_complex=True)
        mask = []
        hook = gt().mask.register_forward_pre_hook(lambda _, args: mask.append(args[0]))
        try:
            wet = torch.view_as_complex(gt()(torch.view_as_real(z)[None])[0].contiguous())
        finally:
            hook.remove()
        def wave(spec):
            return torch.istft(spec,512,256,512,win,length=len(x)).numpy()/gain
        y = wave(wet)
        out["B"] = boost(.1*x+.9*y)
        out["C"] = boost(.5*x+.5*y)
        magnitude = mask[0][0].norm(dim=0).T
        for m, alpha in zip("DEF",(.25,.5,1.)):
            if m in modes:
                out[m] = boost(wave(z*magnitude.pow(alpha)))
    return out


def windows(n, words, short=False, dense=False):
    folder = root(n)
    x = c.read(folder/(n+".wav"))
    energy = (x[:len(x)//160*160].reshape(-1,160)**2).mean(1)
    p = uniform_filter1d(np.load(folder/(n+".frames.npy")).astype("f"),11,axis=0)[:len(energy)]
    spans = []
    for a,b,k in runs(np.where(p.max(1)>.28,p.argmax(1),-1)):
        if spans and spans[-1][2]==k and a-spans[-1][1]<22:
            spans[-1][1]=b
        else:
            spans.append([a,b,k])
    occupied = np.zeros(len(p),bool)
    for l,h,_ in words:
        i = round(l*100)
        occupied[max(0,i):max(i+1,round(h*100))]=True
    for a,b,k in spans:
        if not 24<=b-a<=950:
            continue
        loud = np.quantile(energy[max(0,a-1500):b+1500],.9)
        strength = float(p[a:b,k].mean())
        ratio = float(energy[a:b].mean()/max(1e-12,loud))
        if short:
            if ratio<=.75 and strength>=.58 and not occupied[a:b].any() and b-a<=400:
                yield max(0,a-12)/100,min(len(p)-1,b+14)/100,strength,ratio
            continue
        if ratio>.12 or strength<.35 or (not dense and occupied[a:b].mean()>.55):
            continue
        if b-a<70 and (strength<.6 or occupied[a:b].any()):
            continue
        yield max(0,a-15)/100,min(len(p)-1,b+18)/100,strength,ratio


def decode(names, modes, tag="local"):
    from asr import stage
    from scripts.speaker_round8.decode import settings, resolve_asr_model, asr_aligner_model, gpu_lease
    items = []
    pending = {}
    from scripts.round9_local import filtered
    from scripts.round9_confidence import confidence
    for n in names:
        missing = [m for m in modes if not (OUT/f"{n}.{tag}{m}").exists()]
        if not missing:
            continue
        pending[n]=missing
        weights={}
        if tag=="mix":
            for q,v in zip(load(OUT/f"{n}.confA"),load(OUT/f"{n}.confH"),strict=True):
                weights[q["start"],q["end"]]=q["confidence"]/max(1e-7,q["confidence"]+v["confidence"])
        for a,b,p,r in windows(n,original(n),tag=="short",tag=="dense"):
            if tag=="pad":
                a,b=max(0,a-.24),min(b+.24,len(np.load(root(n)/(n+".frames.npy"),mmap_mode="r"))/100-.01)
            for m in missing:
                items.append(dict(start=a,end=b,name=n,mode=m,prob=p,ratio=r,weight=weights.get((a,b))))
    if not pending:
        return
    print("decode",len(items),len(pending))
    @lru_cache(2)
    def audio(n,a,b):
        d = views(c.read(root(n)/(n+".wav"),a,b),set(modes)&set("ABCDEF"))
        for m in set(modes)&set("GHIJKL"):
            d[m]=filtered(n,a,b,m)
        return d
    def read(rows):
        out=[]
        for q in rows:
            d=audio(q["name"],q["start"],q["end"])
            if tag=="mix":
                alpha=q["weight"]
                y=filtered(q["name"],q["start"],q["end"],"H")
                x=alpha*d["A"][:len(y)]+(1-alpha)*y
            else:
                x=d[q["mode"]]
            out.append((x,SR))
        return out
    for op,m in [("transcribe",resolve_asr_model("qwen3-asr-1.7b")),("align",asr_aligner_model())]:
        if items:
            idle()
            with gpu_lease(), confidence() as probs:
                items=getattr(stage,op).__wrapped__(dict(chunks=items,batch_size=12,
                    model_path=str(settings.models_dir/m["name"])),read)["chunks"]
                if op=="transcribe":
                    for q,value in zip(items,probs,strict=True):
                        q["confidence"]=value
    for n,ms in pending.items():
        for m in ms:
            save(OUT/f"{n}.{tag}{m}",[q for q in items if q["name"]==n and q["mode"]==m])


def names(phase):
    if phase=="mix5":
        return sorted(f.stem for f in D.glob("*-mix5-*.ref"))
    if phase.startswith("real"):
        split=load(D/"split.json")[phase[4:]]
        return sorted(set(split["real"]+split["sim"]))
    if phase=="large":
        return sorted(f.stem for f in D.glob("large-*-mix0-*.ref"))
    return [n for n,*_ in samples(phase,["mix0"])]


if __name__=="__main__":
    decode(names(sys.argv[1]),*sys.argv[2:])
