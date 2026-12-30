"""Start the independent frame job during audio preparation, as on short clips."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch
import numpy as np

from scripts.speaker_recovery import timing


def concurrent(original, name, arm):
    from asr import pipeline,verification

    if arm=="V":
        return original(name,arm)
    process = pipeline.process_job
    diarize = pipeline.diarize
    verify = verification.verify
    state = {}

    def extract():
        start = time.monotonic()
        with tempfile.TemporaryDirectory(dir=timing.D) as tmp:
            path = Path(tmp)
            (path/"model").symlink_to(Path("tmp/splab3/model").resolve())
            env = dict(os.environ,PYTHONPATH=os.pathsep.join([str(Path("tmp/splab3/extra").resolve()),os.getcwd()]))
            timing.subprocess.run([sys.executable,"-Bu","-m","scripts.speaker_recovery.timing",
                                   "neural",tmp,name],env=env,check=True)
            p = timing.uniform_filter1d(np.load(path/(name+".frames.npy")).astype("f"),11,axis=0)
            turns = [[a/100,b/100,k] for a,b,k in timing.runs(np.where(p.max(1)>.35,p.argmax(1),-1))]
        state["neural"] = time.monotonic()-start
        return turns

    def invoke(ctx):
        with ThreadPoolExecutor(max_workers=1) as pool:
            state["pending"] = pool.submit(extract)
            result = process(ctx)
            state["pending"].result()
            return result

    def adjudicate(model,people,audio,old,enhanced,excluded):
        result,status = verify(model,people,audio,old,enhanced,excluded)
        new = state["pending"].result()
        second = verify(model,people,audio,new,enhanced,excluded)[0] if result else {}
        def ids(matches):
            return {int(k.rsplit("_",1)[1]):v["person_id"] for k,v in matches.items()}
        turns,bound = timing.protected(old,new,ids(result),ids(second),"conservative")
        state["turns"] = [dict(start=a,end=b,speaker=f"Speaker_{k}") for a,b,k in turns]
        known = {v["person_id"]:v for v in result.values()}
        return {f"Speaker_{k}":known[s] for k,s in bound.items()},status

    def replace(*args,**kwargs):
        _,matches,status = diarize(*args,**kwargs)
        return state["turns"],matches,status

    # Reuse the original timer and hash checks. Its serial neural step is
    # replaced by the future inside invoke, and remains inside timed work.
    with ExitStack() as stack:
        stack.enter_context(patch.object(pipeline,"process_job",invoke))
        stack.enter_context(patch.object(pipeline,"diarize",replace))
        stack.enter_context(patch.object(verification,"verify",adjudicate))
        row = original(name,"V")
    return dict(row,arm=arm,neural=state["neural"])
