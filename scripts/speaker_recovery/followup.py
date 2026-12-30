"""New phrase stress test on historical sources. No modification of sealed splits."""
from collections import Counter
import hashlib
import sys
from unittest.mock import patch

import numpy as np
from scipy import signal
from scripts.speaker_round8.data import D, R, SR, c, load, order, noise, rms, turns, idle
from scripts.speaker_round8.gaps import original
from scripts.speaker_round8.iterate import combine
from .guard import trigger


def sources():
    old = {n for item in load(D/"split.json").values() for n in item["sim"]}
    for f in sorted(R.glob("*.trans.json")):
        n = f.name.split(".")[0]
        speakers = turns(n)
        used = sorted(speakers,key=order)[:4] if n in old else []
        rest = {s:v[3:] if s in used else v for s,v in speakers.items()}
        ids = sorted([s for s in rest if len(rest[s])>=3],key=lambda s:order("extra"+n+s))[:4]
        if len(ids)>=3:
            yield n, {s:rest[s] for s in ids}


def examples():
    for i,(n,people) in enumerate(sources()):
        for room in (0,1):
            yield f"extra-{i}-mix0-{room}", n, people, room


def create(n, people, room):
    rng = np.random.default_rng(int.from_bytes(order("extra"+n)[:4],"little"))
    selected = {s:[rows[j] for j in rng.permutation(len(rows))[:3]] for s,rows in people.items()}
    frames,truth = [np.zeros(SR)],[]
    for j in range(3):
        for i in rng.permutation(len(people)):
            s = list(people)[i]
            a,b,t = selected[s][j]
            y = c.read(R/(n+".wav"),a,b)
            if i>=len(people)-2:
                ir = rng.normal(size=4800)*np.exp(-np.arange(4800)/1550)*.025
                ir[0] = 1
                y = signal.fftconvolve(y,ir)[:len(y)]
                level = -44
            else:
                level = -24
            start = sum(map(len,frames))/SR
            frames.extend([y*10**(level/20)/rms(y),np.zeros(7200)])
            truth.append([start,start+len(y)/SR,s,t,level])
    x = np.concatenate(frames)
    bg = noise(room,len(x),int.from_bytes(order("extra"+n)[4:8],"little"))
    return (x+bg*10**(-44/20)).astype("f"),truth


def evaluate(items):
    from scripts.speaker_round8.search import test
    results = {}
    for n,src,people,room in items:
        v = original(n)
        w = combine(n,"adaptive") if trigger(n) else v
        old = iter(w)
        assert all(any(t==q for q in old) for t in v)
        truth = [t[:3] for t in load(D/(n+".ref"))]
        results[n] = dict(V=test(n,"V",v,truth), guarded=test(n,"adaptive",w,truth))
    for size in (3,4,0):
        group = [results[n] for n,_,people,_ in items if not size or size==len(people)]
        for arm in ("V","guarded"):
            print(size,arm,sum((Counter(r[arm]) for r in group),Counter()))
    c.save(D/"extra.results",results)


def run(action,index=0):
    items = list(examples())
    if action=="prepare":
        files = [*D.parent.parent.glob("scripts/speaker_round8/*.py"),*D.parent.parent.glob("scripts/speaker_recovery/*.py")]
        seal = {str(f):hashlib.sha256(f.read_bytes()).hexdigest() for f in files}
        if not (D/"extra.seal").exists():
            c.save(D/"extra.seal",seal)
        assert load(D/"extra.seal")==seal
        print(len(items))
        for name,n,people,room in items:
            if not (D/(name+".wav")).exists():
                idle()
                x,t = create(n,people,room)
                c.save(D/(name+".ref"),t)
                c.wav(D/(name+".wav"),x)
    elif action=="frames":
        from scripts.speaker_round3 import neural
        from audio_intel.gpu import gpu_lease
        neural.ROOT = D
        neural.check = idle
        files = [D/(n+".wav") for n,*_ in items]
        for i in range(0,len(files),8):
            idle()
            with gpu_lease():
                neural.run(files[i:i+8])
    elif action=="features":
        from scripts.speaker_lab import features
        from scripts.speaker_round8.base import base
        features.ROOT = D
        for n,*_ in items[index::4]:
            idle()
            features.prepare(n)
            base(n,D)
    elif action=="names":
        from scripts.speaker_round8.names import verify
        for n,src,*_ in items[index::4]:
            verify(n,src,D,["V","N"],"check")
    elif action=="decode":
        from scripts.speaker_round8 import decode, recover
        cases = [(n,src,"mix0",room) for n,src,_,room in items]
        with patch.object(decode,"samples",lambda p:cases):
            decode.run("extra","base")
        with patch.object(recover,"samples",lambda p:cases):
            recover.batch("extra",False)
    elif action=="evaluate":
        evaluate(items)
    else:
        raise ValueError(action)


if __name__=="__main__":
    run(sys.argv[1],int(sys.argv[2]) if len(sys.argv)>2 else 0)
