"""Measure the offline candidate with live V2 words and fresh frame inference."""
import sys
import os
import subprocess
import tempfile
from contextlib import ExitStack
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch
from scripts import speaker_round9 as lab, score_round9 as score
from scripts.speaker_round8 import recover, gaps, select, sweep, filter
from scripts.speaker_recovery import timing
from scripts.round9_final import candidate
from scripts.round9_policy import short
from scripts.round9_group import coherent
from scripts.speaker_round8.data import R,D,idle
from scripts.speaker_recovery.followup import examples


def measure(kind,arm,example=None):
    from asr import pipeline
    from scripts.speaker_round4 import timing as prev
    from scripts.speaker_round8.data import samples
    n,src=next(examples())[:2] if kind in ("short","reference") else next(samples("dev",["clean"]))[:2]
    folder=D
    if kind in ("long","quiet"):
        folder=R
        n=src="CN20200706_L_R001S01C01" if kind=="long" else "CN20200708_L_R002S01C01"
    if example:
        n,src=example
    original=pipeline.process_job
    sources=prev.sources
    extra={}
    with tempfile.TemporaryDirectory(dir=lab.OUT) as tmp, ExitStack() as stack:
        p=Path(tmp)
        (p/(n+".wav")).symlink_to((folder/(n+".wav")).resolve())

        def neural(args,**kw):
            code="""from pathlib import Path
import sys
from scripts.speaker_round3 import neural
from audio_intel.gpu import gpu_lease
neural.ROOT=Path(sys.argv[1])
neural.check=lambda:None
with gpu_lease():
    neural.run([sys.argv[2]])"""
            subprocess.run([sys.executable,"-Bu","-c",code,args[-2],str(p/(n+".wav"))],**kw)
            os.link(Path(args[-2])/(n+".frames.npy"),p/(n+".frames.npy"))

        def invoke(ctx):
            result=original(ctx)
            if arm=="V" or kind=="clean":
                return result
            words=[[w["start"],w["end"],w["text"]] for s in result["segments"] for w in s["words"]]
            for mod in (lab,score):
                stack.enter_context(patch.object(mod,"OUT",p))
            for mod in (gaps,select,sweep,recover,filter,lab):
                stack.enter_context(patch.object(mod,"D",p))
            stack.enter_context(patch.object(lab,"original",lambda _:words))
            stack.enter_context(patch.object(score,"original",lambda _:words))
            stack.enter_context(patch.object(gaps,"original",lambda _:words))
            stack.enter_context(patch.object(lab,"root",lambda _:p))
            lab.save(p/(n+".base"),result["segments"])
            score.rows.cache_clear()
            sweep.level.cache_clear()
            select.profile.cache_clear()
            filter.suppress.cache_clear()
            if kind in ("long","quiet"):
                lab.decode([n],"AD","short")
                w=short(n,words)
            else:
                wet=ctx.output_dir/"enhanced.wav"
                if not wet.exists():
                    wet=folder/(n+".wav")
                stack.enter_context(patch.object(recover,"ranges",lambda *_:(wet,[])))
                stack.enter_context(patch.object(recover,"samples",lambda _:[(n,src,"mix0",0)]))
                if score.trigger(n):
                    recover.batch("live",False)
                lab.decode([n],"GA","dense")
                w=candidate(n)
                turns=[[s["start"],s["end"],int(s["speaker"].split("_")[-1])] for s in result["segments"]]
                if turns:
                    coherent(turns,w,.4)
            score.strict_merge(words,w)
            extra["insertions"]=len(w)-len(words)
            import hashlib
            extra["supplement_hash"]=hashlib.sha256(repr(w).encode()).hexdigest()
            return result

        stack.enter_context(patch.object(pipeline,"process_job",invoke))
        stack.enter_context(patch.object(prev,"sources",lambda _:sources(src)))
        stack.enter_context(patch.object(timing,"R",folder))
        stack.enter_context(patch.object(timing,"D",lab.OUT))
        stack.enter_context(patch.object(timing,"subprocess",SimpleNamespace(run=neural)))
        return dict(timing.measure(n,arm),**extra)


if __name__=="__main__":
    kind=sys.argv[1]
    for i,arm in enumerate("N" if kind=="reference" else "VNNV"):
        dest=lab.OUT/f"{kind}.{i}.cost"
        if not dest.exists():
            idle()
            row=measure(kind,arm)
            lab.save(dest,row)
            print(row)
