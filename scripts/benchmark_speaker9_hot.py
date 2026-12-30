"""Local trial of overlapping frame extraction and reusing Qwen weights on short ASR."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import os
import resource
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scripts import speaker_round9 as lab, score_round9 as score
from scripts.speaker_round8 import recover, gaps, sweep, select, filter, iterate
from scripts.speaker_round8.protect import protected
from scripts.round9_local import filtered,local
from scripts.round9_final import candidate
from scripts.round9_group import coherent
from scripts.speaker_recovery.followup import examples


def prepare(folder,n,wet):
    x=lab.c.read(folder/(n+".wav"))
    y=lab.c.read(wet)
    arrays={}
    items=[]
    def append(mode,a,b,wave):
        key=str(len(items))
        items.append(dict(mode=mode,start=a,end=b,name=n,wave=key))
        arrays[key]=wave
    prob,power,loud=sweep.level(n)
    for mode in (select.path(n),"gapwet"):
        for a,b in gaps.candidates(n,mode):
            sl=slice(round(a*100),round(b*100))
            if power[sl].mean()>.06*loud or prob[sl].mean()<.28:
                continue
            if mode=="gapwet":
                audio=y[int(a*16000):int(b*16000)]
            else:
                z=filter.suppress(n) if mode=="gapnoisesparse" else x
                v=z[int(a*16000):int(b*16000)]
                audio=np.clip(v*min(25,.06/(v.std()+1e-7)),-.98,.98).astype("f")
            append(mode,a,b,audio)
    for a,b,prob,ratio in lab.windows(n,[],dense=True):
        append("denseG",a,b,filtered(n,a,b,"G"))
        append("denseA",a,b,lab.views(x[round(a*16000):round(b*16000)],"A")["A"])
    assert sum(v.nbytes for v in arrays.values())<8*1024**2
    np.savez(folder/"waveforms.npz",**arrays)
    return items


def run(exact=False, example=None, review=None):
    from asr import pipeline, verification
    from scripts import benchmark_speaker_trial as bench
    from scripts.speaker_round4.timing import sources
    n,src=example or next(examples())[:2]
    state={}
    process=pipeline.process_job
    stage=pipeline.run_stage
    verify=verification.verify
    diarize=pipeline.diarize
    base=lab.D
    dest=lab.OUT
    with tempfile.TemporaryDirectory(dir=dest) as tmp,ExitStack() as stack,ThreadPoolExecutor(1) as pool:
        p=Path(tmp)
        (p/(n+".wav")).symlink_to((base/(n+".wav")).resolve())
        (p/"model").symlink_to(Path("tmp/splab3/model").resolve())
        for mod in (lab,score):
            stack.enter_context(patch.object(mod,"OUT",p))
        for mod in (lab,gaps,sweep,filter,select,iterate):
            stack.enter_context(patch.object(mod,"D",p))
        stack.enter_context(patch.object(gaps,"original",lambda _:state.get("words",[])))
        stack.enter_context(patch.object(lab,"original",lambda _:state["words"]))
        local.cache_clear()
        score.rows.cache_clear()
        sweep.level.cache_clear()
        select.profile.cache_clear()
        filter.suppress.cache_clear()

        def frames():
            env=dict(os.environ,PYTHONPATH=str(Path("tmp/splab3/extra").resolve())+os.pathsep+os.getcwd())
            subprocess.run(
                [sys.executable,"-Bu","-c", """import sys
from pathlib import Path
from scripts.speaker_round3 import neural
from audio_intel.gpu import gpu_lease
neural.ROOT=Path(sys.argv[1])
neural.check=lambda:None
with gpu_lease():
    neural.run([sys.argv[2]])""",str(p),str(p/(n+".wav"))],env=env,check=True)

        def adjudicate(model,people,audio,turns,enhanced,excluded):
            result,status=verify(model,people,audio,turns,enhanced,excluded)
            state["future"].result()
            fresh=iterate.timeline(n,"N")
            check=verify(model,people,audio,fresh,enhanced,excluded)[0] if result else {}
            def identifiers(q):
                return {int(k.split("_")[-1]):v["person_id"] for k,v in q.items()}
            t,bound=protected(turns,fresh,identifiers(result),identifiers(check),"conservative")
            state["bound"]=bound
            state["turns"]=t
            kept={v["person_id"]:v for v in result.values()}
            return {f"Speaker_{k}":kept[s] for k,s in bound.items()},status

        def replace(*args,**kw):
            t,m,status=diarize(*args,**kw)
            return [dict(speaker=f"Speaker_{k}",start=a,end=b) for a,b,k in state["turns"]],m,status

        def extra(op,payload,directory,*args):
            if op=="enhance":
                return stage(op,payload,directory,*args)
            state["future"].result()
            if exact:
                if "request" not in state:
                    from scripts.speaker9_session import session
                    state["request"]=state["resources"].enter_context(session(state))
                return state["request"](op,payload)
            if op=="transcribe":
                wet=directory/"enhanced.wav"
                state["items"]=prepare(p,n,wet if wet.exists() else p/(n+".wav"))
            payload.update(supplement=state["items"],waveforms=str(p/"waveforms.npz"))
            class Child:
                CalledProcessError=subprocess.CalledProcessError
                @staticmethod
                def Popen(cmd,**kw):
                    assert cmd[2]=="asr.stage"
                    cmd[2]="scripts.speaker9_stage"
                    return subprocess.Popen(cmd,**kw)
            with patch.object(pipeline,"subprocess",Child):
                result=stage(op,payload,directory,*args)
            state["items"]=result.pop("supplement")
            return result

        def work(ctx):
            state["future"]=pool.submit(frames)
            result=process(ctx)
            words=[[w["start"],w["end"],w["text"]] for s in result["segments"] for w in s["words"]]
            state["words"]=words
            lab.save(p/(n+".base"),result["segments"])
            if exact:
                wet=ctx.output_dir/"enhanced.wav"
                if not wet.exists():
                    wet=p/(n+".wav")
                stack.enter_context(patch.object(recover,"ranges",lambda *_:(wet,[])))
                stack.enter_context(patch.object(recover,"samples",lambda _:[(n,src,"mix0",0)]))
                stack.enter_context(patch.object(recover,"D",p))
                if score.trigger(n):
                    recover.batch("live",False)
                items=[]
                waves=[]
                for a,b,prob,ratio in lab.windows(n,words,dense=True):
                    raw=lab.c.read(p/(n+".wav"),a,b)
                    for mode,x in [("G",filtered(n,a,b,"G")),("A",lab.views(raw,"A")["A"])]:
                        items.append(dict(name=n,start=a,end=b,mode=mode))
                        waves.append((x,16000))
                from scripts.speaker_round8.decode import settings,resolve_asr_model,asr_aligner_model,gpu_lease
                for op,m in [("transcribe",resolve_asr_model("qwen3-asr-1.7b")),("align",asr_aligner_model())]:
                    if items:
                        with gpu_lease():
                            items=state["request"](op,dict(model_path=str(settings.models_dir/m["name"]),
                                   chunks=items,batch_size=12),waves)["chunks"]
                for mode in "GA":
                    lab.save(p/(n+".dense"+mode),[q for q in items if q["mode"]==mode])
            else:
                for key in (select.path(n),"gapwet","denseG","denseA"):
                    lab.save(p/(n+"."+key),[q for q in state["items"] if q["mode"]==key])
            w=candidate(n)
            if review is not None:
                w = review(n, p, state, w)
            else:
                coherent(state["turns"],w,.4)
            digest=hashlib.sha256(result["text"].encode())
            for a,b,t in words:
                digest.update(repr((a,b,t)).encode())
            state["hash"]=digest.hexdigest()
            state["count"]=len(w)-len(words)
            state["merged"]=hashlib.sha256(repr(w).encode()).hexdigest()
            return result

        def invoke(ctx):
            with ExitStack() as resources:
                state["resources"]=resources
                return work(ctx)

        (p/(n+".v2")).symlink_to((base/(n+".v2")).resolve())
        stack.enter_context(patch.object(bench,"ROOT",dest))
        stack.enter_context(patch.object(bench,"OLD",base))
        stack.enter_context(patch.object(bench,"sources",lambda _:sources(src)))
        stack.enter_context(patch.object(pipeline,"process_job",invoke))
        stack.enter_context(patch.object(pipeline,"run_stage",extra))
        stack.enter_context(patch.object(pipeline,"diarize",replace))
        stack.enter_context(patch.object(verification,"verify",adjudicate))
        def io():
            return sum(resource.getrusage(k).ru_oublock*512 for k in (resource.RUSAGE_SELF,resource.RUSAGE_CHILDREN))
        start=io()
        row=bench.run("B",None,n)
        return dict(row,sha=state["hash"],insertions=state["count"],supplement_hash=state["merged"],cuda_peak=state.get("peak"),write_bytes=io()-start)


if __name__=="__main__":
    method="reuse" if "reuse" in sys.argv else "hot"
    for i in range(2):
        target=lab.OUT/f"{method}.{i}.cost"
        if not target.exists():
            lab.idle()
            row=run(method=="reuse")
            lab.save(target,row)
            print(row)
