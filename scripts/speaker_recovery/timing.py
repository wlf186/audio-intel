"""Offline full service-pipeline timings for the independently testable attribution branch."""
import hashlib
import os
import resource
import subprocess
import tempfile
import time
from unittest.mock import patch
from scipy.ndimage import uniform_filter1d
from scripts.speaker_round8.data import D,R,sys,c,np,Path,idle,load
from scripts.speaker_round8.protect import protected
from scripts.speaker_round7.refine import runs


def measure(n,arm):
    from scripts import benchmark_speaker_trial as bench
    from scripts.speaker_round4.timing import sources
    from scripts.speaker_round2 import acoustics
    from asr import pipeline,verification
    process=pipeline.process_job
    verify=verification.verify
    state={}
    def adjudicate(model,people,audio,turns,enhanced,excluded):
        result,status=verify(model,people,audio,turns,enhanced,excluded)
        if arm=="V":
            return result,status
        fresh=state["fresh"]
        check=verify(model,people,audio,fresh,enhanced,excluded)[0] if result else {}
        ids=lambda m:{int(k.split("_")[-1]):v["person_id"] for k,v in m.items()}
        t,bound=protected(turns,fresh,ids(result),ids(check),"conservative")
        state["turns"]=t
        kept={v["person_id"]:v for v in result.values()}
        return {f"Speaker_{k}":kept[s] for k,s in bound.items()},status

    diarize=pipeline.diarize
    def replace(*args,**kw):
        t,m,status=diarize(*args,**kw)
        if arm!="V":
            t=[dict(speaker=f"Speaker_{k}",start=a,end=b) for a,b,k in state["turns"]]
        return t,m,status

    def invoke(ctx):
        if arm!="V":
            start=time.monotonic()
            with tempfile.TemporaryDirectory(dir=D) as tmp:
                path=Path(tmp)
                (path/"model").symlink_to(Path("tmp/splab3/model").resolve())
                env=dict(os.environ,PYTHONPATH=f"{Path('tmp/splab3/extra').resolve()}:{Path.cwd()}")
                subprocess.run([sys.executable,"-Bu","-m","scripts.speaker_recovery.timing","neural",tmp,n],env=env,check=True)
                p=uniform_filter1d(np.load(path/(n+".frames.npy")).astype("f"),11,axis=0)
                state["fresh"]=[[a/100,b/100,k] for a,b,k in runs(np.where(p.max(1)>.35,p.argmax(1),-1))]
            state["neural"]=time.monotonic()-start
        result=process(ctx)
        h=hashlib.sha256(result["text"].encode())
        for s in result["segments"]:
            for w in s["words"]:
                h.update(repr((w["start"],w["end"],w["text"])).encode())
        state["hash"]=h.hexdigest()
        return result

    io=lambda:sum(resource.getrusage(k).ru_oublock*512 for k in (resource.RUSAGE_SELF,resource.RUSAGE_CHILDREN))
    with (patch.object(bench,"ROOT",D),patch.object(bench,"OLD",R),patch.object(bench,"sources",sources),
          patch.object(acoustics,"embedding",lambda x:np.ones(1)),patch.object(verification,"verify",adjudicate),
          patch.object(pipeline,"diarize",replace),patch.object(pipeline,"process_job",invoke)):
        before=io()
        row=bench.run("B",None,n)
        return dict(row,arm=arm,neural=state.get("neural",0),sha=state["hash"],write_bytes=io()-before)


if __name__=="__main__":
    if sys.argv[1]=="neural":
        from scripts.speaker_round3 import neural
        from audio_intel.gpu import gpu_lease
        neural.ROOT=Path(sys.argv[2])
        neural.check=idle
        with gpu_lease():
            neural.run([R/(sys.argv[3]+".wav")])
    else:
        n=sys.argv[1]
        for i,k in enumerate("VNNV"):
            dest=D/f"{n}.{i}.timing"
            if not dest.exists():
                idle()
                row=measure(n,k)
                c.save(dest,row)
                print(row,flush=True)
