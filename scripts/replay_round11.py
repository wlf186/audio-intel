"""Offline, bounded replay for anonymous meetings. Only timing summaries persist."""
from contextlib import ExitStack
import hashlib
from pathlib import Path
import sys
import time
from unittest.mock import patch
import numpy as np
from scripts import cost_round10 as cost
from scripts.speaker_round11 import OUT, lab, save, rank, align, choose, expose, word_names, fingerprint


def predict(old,new,post,wav,samples,words):
    from asr.verification import signal_quality
    from audio_intel.gpu import gpu_lease
    from scripts.speaker_lab.features import model
    from scripts.speaker_round2.encoder import secondary
    import torch

    refs,clips = [],[]
    for s,paths in samples.items():
        for path in paths:
            x = lab.c.read(path,0,6)
            if signal_quality(x) not in ("short","clipped"):
                refs.append(s)
                clips.append(x)
    data,clips = lab.collect(refs,clips,lab.c.read(wav),post,new,tiles=False)
    if len(data["meta"])<10 or len(set(refs))<2:
        return None
    with gpu_lease(), torch.inference_mode(False):
        try:
            head = secondary().seg_1
            linear = head.forward

            def project(x):
                with torch.inference_mode(False), torch.no_grad():
                    return linear(x.clone())

            with patch.object(head,"forward",project):
                v = lab.encode(clips,"raw")
        finally:
            model().model.cpu()
    meta = np.asarray(data["meta"])
    group = lab.frames(new,len(post))
    rows = align(rank(np.asarray(refs),v,meta),meta,group,lab.frames(old,len(post)))
    choice = choose(rows)
    if not choice:
        return None
    wi = np.array([round(50*(a+b)) for a,b,w in words],dtype=int)
    size = np.array([len(lab.norm(w)) for _,_,w in words])
    anon = np.array(word_names(new,{k:k for _,_,k in new},words))
    good = (wi>=0)&(wi<len(post))
    result = expose(choice,meta,group,2*post.max(1)-post.sum(1),wi[good],size[good],anon[good])
    if result:
        s,mask,tokens = result
        times = wi[good][tokens]
        starts = times[np.r_[True,np.diff(times)>300]]
        return s,mask,int(size[good][tokens].sum()),starts.tolist()


def timing(kind,arm):
    from scripts import benchmark_round9 as bench
    state = {}
    short = bench.short

    def capture(*args):
        state["words"] = short(*args)
        return state["words"]

    def record(old,new,ids,turns,bound,post,wav,samples):
        state["args"] = old,new,post,wav,samples
        empty = np.zeros(len(post),dtype=bool)
        return empty,empty

    with patch.object(lab,"OUT",OUT),patch.object(cost,"live",record),patch.object(
            cost,"protected",lambda old,new,*args:(new,{})),patch.object(bench,"short",capture):
        r = cost.measure(kind,arm,True)
        if arm!="V":
            start = time.monotonic()
            result = predict(*state["args"],state["words"])
            elapsed = time.monotonic()-start
            r.update(elapsed=r["elapsed"]+elapsed,alias_s=elapsed,changed=int(result[1].sum()) if result else 0,
                     alias_sha=hashlib.sha256((result[0].encode()+result[1].tobytes()) if result else b"").hexdigest())
            r.pop("alias_peak",None)
    return r


def version():
    return hashlib.sha256(Path(__file__).read_bytes()+Path("scripts/speaker_round11.py").read_bytes()).hexdigest()


if __name__=="__main__":
    cost.guard()
    for kind in sys.argv[1:]:
        for i,arm in enumerate("VNNV"):
            path = OUT/f"{kind}.{i}.cost"
            if path.exists() and lab.load(path)["version"]==version():
                continue
            lab.idle()
            row = timing(kind,arm)
            save(path,dict(row,version=version()))
            print(row)
