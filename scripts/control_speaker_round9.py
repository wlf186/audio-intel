"""Replay clean recordings which reach local recovery under the acoustic gate."""
import subprocess
import sys
import os
import numpy as np
from scripts.speaker_round9 import D,OUT,c,save,load,decode,original
from scripts.check_speaker_large import cases,scene
from scripts.route_speaker_round9 import branch
from scripts.round9_final import candidate,coherent,score,metric,iterate
from scripts.round9_compare import routing


def prepare():
    keys=[]
    missing=[]
    for n,src,people,k,room in cases():
        if k!="clean":
            continue
        x,_=scene(src,people,k,room)
        x=np.floor(x*32768).clip(-32768,32767).astype("f")/32768
        if branch(x)=="unchanged":
            continue
        keys.append(n)
        dest=OUT/(n+".wav")
        if not dest.exists():
            c.wav(dest,x)
        if not (OUT/(n+".frames.npy")).exists():
            missing.append(str(dest))
    if missing:
        env=dict(os.environ,PYTHONPATH=str((OUT.parent/"splab3/extra").resolve())+os.pathsep+os.getcwd())
        subprocess.run([sys.executable,"-Bu","-m","scripts.round9_large",*missing],env=env,check=True)
    decode(keys,"GA","dense")
    out={}
    with routing():
        for n in keys:
            base=original(n)
            words=candidate(n)
            t,ids=score.attribution(n)
            if words!=base:
                t=coherent(t,words,.4)
            baseline=load(D/(n+".result"))["A"]
            after=metric.simulated(n,t,words,ids)
            out[n]=dict(insert=len(words)-len(base),delta=after["hit"]-baseline["hit"],
                        edits=after["edits"]-baseline["edits"])
    save(OUT/"control.json",out)
    print(out)


if __name__=="__main__":
    prepare()
