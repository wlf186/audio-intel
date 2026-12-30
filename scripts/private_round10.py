"""Read-only replay. No job text, samples, names or embeddings saved by this module."""
from collections import Counter
from contextlib import ExitStack
from pathlib import Path
import sys
from unittest.mock import patch

import numpy as np

from scripts import private_speaker_round9 as prior
from scripts.audit_round10 import costs
from scripts.cost_round10 import guard, live
from scripts.speaker_round10 import collect, encode, evidence, c
from scripts.identity_round10 import select
from scripts.review_round10 import candidates


def diagnose(samples,post,wav,new,alt):
    from audio_intel.gpu import gpu_lease
    from asr.verification import signal_quality
    refs,clips = [],[]
    for s,paths in samples.items():
        for path in paths:
            x = c.read(path,0,6)
            if signal_quality(x) not in ("short","clipped"):
                refs.append(s)
                clips.append(x)
    data,clips = collect(refs,clips,c.read(wav),post,new)
    if len(set(refs))<2 or not data["meta"]:
        return dict(no_evidence=True)
    with gpu_lease():
        vectors = encode(clips,"raw")
    meta = np.array(data["meta"])
    rows = evidence(np.asarray(refs),vectors,meta,method="center")
    strong = select(rows)
    reasons = Counter()
    for e in rows:
        for key,bad in (("score",e["score"].min()<.57),("gap",e["gap"].min()<.06 or e["gap"].mean()<.2),
                        ("votes",e["votes"]<4 or e["ratio"]<.7),
                        ("reference",e["ref"].min()<.3 or e["risk"]>=.72)):
            if bad:
                reasons[key]+=1
    agreed = candidates(rows,alt)
    return dict(dual=len(strong),corroborated=len(agreed),groups_with_evidence=len(rows),
                reasons=dict(reasons))


def replay(jobs):
    guard()
    if not all(row["passed"] for row in costs().values()):
        raise RuntimeError("Cost gate failed")
    state = {}
    original = prior.read
    smooth = prior.uniform_filter1d
    protected = prior.protected

    def read(job):
        directory,result,people = original(job)
        state["samples"] = {p["id"]:[Path(s["audio_path"]) for s in p["samples"]
                                   if s["state"]=="ready" and s["audio_path"]] for p in people}
        state["wav"] = directory/"playback.wav"
        return directory,result,people

    def capture(x,*args,**kwargs):
        state["post"] = x
        return smooth(x,*args,**kwargs)

    def review(old,new,ids,alt,policy):
        from scripts.speaker_lab.features import model
        turns,bound = protected(old,new,ids,alt,policy)
        wav,post,samples = state["wav"],state["post"],state["samples"]
        before,out = live(old,new,ids,turns,bound,post,wav,samples)
        detail = diagnose(samples,post,wav,new,alt)
        model().model.cpu()
        print(dict(gallery=len(samples),prior=len(set(before)-{""}),trial=len(set(out)-{""}),
                   changed_cs=int((before!=out).sum()),no_anchor=not bound,**detail))
        return turns,bound

    with ExitStack() as stack:
        stack.enter_context(patch.object(prior,"protected",review))
        stack.enter_context(patch.object(prior,"uniform_filter1d",capture))
        stack.enter_context(patch.object(prior,"read",read))
        prior.run(jobs)


if __name__=="__main__":
    replay(sys.argv[1:])
