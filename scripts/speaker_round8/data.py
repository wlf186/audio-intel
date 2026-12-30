"""Session-disjoint paired speech with human references, for scoring only."""
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
import numpy as np
from scipy import signal
from scripts.speaker_round6.scenes import noise, rms, c, R, SR
from scripts.speaker_round7.prepare import idle

D = Path("tmp/splab8")
load = lambda path: json.loads(path.read_text())
norm = lambda t: "".join(re.findall(r"[\u3400-\u9fffa-z0-9]",re.sub(r"<[^>]*>", "", t.lower())))
order = lambda n: hashlib.sha256(("round8"+n).encode()).digest()


def turns(n):
    rows = load(R/(n+".trans.json"))
    selected = defaultdict(list)
    for a,b,s,t in rows:
        if a>0 and 1.2<=b-a<=6 and 4<=len(re.findall(r"[\u3400-\u9fff]",t))<=25:
            if sum(h>a-.15 and l<b+.15 for l,h,_,_ in rows)==1:
                selected[s].append([a,b,t])
    return {s:v for s,v in selected.items() if len(v)>=3}


def split():
    old = load(R/"split.json")
    dev = old["words"] + old["development"][-1]
    rest = sorted(set(f.stem.split(".")[0] for f in R.glob("*.trans.json"))-set(dev),key=order)
    sim = [n for n in rest if len(turns(n))>=4][:16]
    real = [n for n in rest if n not in sim]
    assert len(sim)==16 and len(real)==24
    return dict(dev=dict(real=dev,sim=[n for n in dev if len(turns(n))>=4]),
                one=dict(real=real[::2],sim=sim[::2]),two=dict(real=real[1::2],sim=sim[1::2]))


def scene(n,mode,room):
    rng = np.random.default_rng(int.from_bytes(order(n)[:4],"little"))
    speakers = turns(n)
    ids = sorted(speakers,key=order)[:4]
    frames = [np.zeros(SR)]
    truth = []
    for j in range(3):
        for i in rng.permutation(4):
            s = ids[i]
            a,b,t = speakers[s][j]
            y = c.read(R/(n+".wav"),a,b)
            if i>=2:
                ir = rng.normal(size=4800)*np.exp(-np.arange(4800)/1550)*.025
                ir[0] = 1
                y = signal.fftconvolve(y,ir)[:len(y)]
            level = -24 if mode=="clean" or (mode.startswith("mix") and i<2) else -39 if mode=="mix5" else -44
            y = y*10**(level/20)/rms(y)
            start = sum(map(len,frames))/SR
            frames.extend([y,np.zeros(7200)])
            truth.append([start,start+len(y)/SR,s,t,level])
    x = np.concatenate(frames)
    bg = noise(room,len(x),int.from_bytes(order(n)[4:8],"little"))
    return (x+bg*10**((-64 if mode=="clean" else -44)/20)).astype("f"),truth


def samples(phase, modes=("mix0","mix5","all0","clean")):
    for i,n in enumerate(load(D/"split.json")[phase]["sim"]):
        for k in modes:
            for room in (0,1):
                yield f"{phase}-{i}-{k}-{room}",n,k,room


if __name__=="__main__":
    stage = sys.argv[1]
    if not (D/"split.json").exists():
        c.save(D/"split.json",split())
    for name,n,k,room in samples(stage):
        if (D/(name+".wav")).exists():
            continue
        idle()
        x,t = scene(n,k,room)
        c.save(D/(name+".ref"),t)
        c.wav(D/(name+".wav"),x)
