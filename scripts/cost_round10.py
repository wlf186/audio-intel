"""Measure R9 plus a live anonymous-group alias track inside the timed job."""
from contextlib import ExitStack
from unittest.mock import patch
import hashlib
import sys
import time
import numpy as np

from scripts import speaker_round10 as lab
from scripts.accept_round10 import fingerprint, aggregate, gates
from scripts.identity_round10 import predict
from scripts.speaker_round9 import save
from scripts.check_speaker_identity import intersect
from scripts.speaker_round8.protect import protected


def guard():
    groups = [lab.load(lab.OUT/f"{phase}-{fingerprint()[:10]}.json") for phase in ("dev","one","two")]
    assert all(g["code"]==fingerprint() for g in groups)
    report = aggregate([g["rows"] for g in groups])
    checks = gates(report,[g["devices"]["total"] for g in groups[1:]])
    if not all(checks.values()):
        raise ValueError(checks)
    return dict(report=report,checks=checks)


def live(old,new,ids,turns,bound,post,wav,samples):
    from asr.verification import signal_quality
    from audio_intel.gpu import gpu_lease
    alias = np.full(len(post),"",dtype="U64")
    for a,b,k in intersect(old,turns,ids,bound):
        alias[round(100*a):round(100*b)] = bound[k]
    if not bound:
        return alias,alias
    # No neural track can corroborate a protected, offset-only speaker.
    # The posterior veto on already assigned time still applies.
    if not set(bound).intersection(k for _,_,k in new):
        return alias,predict(None,[],post,lab.frames(turns,len(post)),alias,bound,None)
    refs,clips = [],[]
    for s,paths in samples.items():
        for path in paths:
            x = lab.c.read(path,0,6)
            if signal_quality(x) not in ("short","clipped"):
                refs.append(s)
                clips.append(x)
    data,clips = lab.collect(refs,clips,lab.c.read(wav),post,new)
    if not data["meta"] or len(set(refs))<2:
        return alias,alias
    import torch
    from scripts.speaker_lab.features import model
    from scripts.speaker_round2.encoder import secondary
    with gpu_lease(), torch.inference_mode(False):
        try:
            head = secondary().seg_1
            linear = head.forward

            def project(x):
                # Some ASR worker threads require a versioned tensor at the
                # ERes projection. Keep dtype, device, checkpoint and math.
                with torch.inference_mode(False), torch.no_grad():
                    return linear(x.clone())

            with patch.object(head,"forward",project):
                v = lab.encode(clips,"raw")
        finally:
            model().model.cpu()
    meta = np.asarray(data["meta"])
    rows = lab.evidence(np.array(refs),v,meta,method="center")
    group = lab.frames(turns,len(post))
    out = predict(meta,rows,post,group,alias,bound,lab.frames(old,len(post)))
    return alias,out


def measure(kind,arm,parallel=False):
    from scripts import benchmark_round9 as bench, benchmark_speaker9_hot as hot
    from scripts.cost_limited_speaker_round9 import review
    from scripts.speaker_recovery import timing
    from scripts.speaker_round8.data import samples
    from scripts.speaker_recovery.followup import examples
    from scripts.speaker_recovery.guard import trigger
    from scripts.speaker_round4 import timing as prev
    import torch

    short = kind in ("short","mixed")
    if short:
        n,src = next(examples())[:2] if kind=="short" else next(
            (n,src) for n,src,*_ in samples("dev",["mix0"]) if trigger(n))
    else:
        n=src="CN20200706_L_R001S01C01" if kind=="long" else "CN20200708_L_R002S01C01"
    state = {}
    info = {}
    mod = hot.iterate if short else timing
    smooth = mod.uniform_filter1d
    sources = prev.sources

    def capture(x,*args,**kwargs):
        state["post"] = x
        return smooth(x,*args,**kwargs)

    def remember(name):
        files = sources(name)
        state["samples"] = {s:[path for path,_,_ in paths] for s,paths in files.items()}
        return files

    def review_names(old,new,ids,alt,policy):
        try:
            return apply_names(old,new,ids,alt,policy)
        except Exception:
            import traceback
            traceback.print_exc()
            raise

    def apply_names(old,new,ids,alt,policy):
        turns,bound = protected(old,new,ids,alt,policy)
        t0 = time.monotonic()
        alias,out = live(old,new,ids,turns,bound,state["post"],
                         (lab.D if short else lab.R)/(n+".wav"),state["samples"])
        info.update(alias_s=time.monotonic()-t0,changed=int((out!=alias).sum()),
                    alias_sha=hashlib.sha256(out.tobytes()).hexdigest(),
                    alias_peak=torch.cuda.max_memory_allocated())
        return turns,bound

    with ExitStack() as stack:
        stack.enter_context(patch.object(bench.lab,"OUT",lab.OUT))
        stack.enter_context(patch.object(prev,"sources",remember))
        if arm!="V":
            stack.enter_context(patch.object(mod,"uniform_filter1d",capture))
            stack.enter_context(patch.object(hot if short else timing,"protected",review_names))
        if parallel and not short:
            from functools import partial
            from scripts.overlap_round10 import concurrent
            stack.enter_context(patch.object(timing,"measure",partial(concurrent,timing.measure)))
        if arm!="V" and short:
            r = dict(hot.run(True,(n,src),review),arm=arm)
        else:
            r = bench.measure("short" if short else kind,arm,(n,src))
        assert arm=="V" or info
        return dict(r,**info)


if __name__=="__main__":
    guard()
    kind,index = sys.argv[1:]
    parallel = not kind.startswith("serial-")
    path = lab.OUT/f"{kind}.{index}.cost"
    if not path.exists():
        lab.idle()
        row = measure(kind.removeprefix("serial-"),"VNNV"[int(index)],parallel)
        save(path,dict(row,code=fingerprint(),parallel=parallel))
        print(row)
