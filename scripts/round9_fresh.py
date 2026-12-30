"""New, text-disjoint mixtures from historical sessions for frozen checks only."""
import sys
from collections import defaultdict
from unittest.mock import patch
from scripts.speaker_round9 import D,R,OUT,c,save,load,norm,idle
from scripts.speaker_round8.data import order
from scripts.check_speaker_large import scene


def fresh():
    used={norm(t) for f in D.glob("*.ref") for a,b,s,t,v in load(f)}
    group=load(D/"split.json")["two"]
    index=0
    for n in sorted(set(group["sim"]+group["real"])):
        clips=defaultdict(list)
        records=load(R/(n+".trans.json"))
        for a,b,s,t in records:
            if 1<=b-a<=7 and 3<=len(norm(t))<=30 and norm(t) not in used:
                if sum(l<b and h>a for l,h,_,_ in records)==1:
                    clips[s].append([a,b,t])
        people={s:sorted(v,key=lambda w:order("round9"+n+str(w[0])))[:3] for s,v in clips.items() if len(v)>=3}
        if len(people)<4:
            continue
        for room in (0,1):
            yield f"fresh-{index}-mix0-{room}",n,people,room
        index+=1


def prepare():
    import subprocess,os
    files=[]
    for key,n,people,room in fresh():
        dest=OUT/(key+".wav")
        if not dest.exists():
            idle()
            x,t=scene(n,people,"mix0",room)
            c.wav(dest,x)
            save(OUT/(key+".ref"),t)
        if not (OUT/(key+".frames.npy")).exists():
            files.append(str(dest))
    if files:
        env=dict(os.environ,PYTHONPATH=str((OUT.parent/"splab3/extra").resolve())+os.pathsep+os.getcwd())
        subprocess.run([sys.executable,"-Bu","-m","scripts.round9_large",*files],env=env,check=True)


def baseline():
    from scripts.speaker_lab import features
    from scripts.speaker_round8 import base,decode,names,iterate
    features.ROOT=OUT
    data=list(fresh())
    with patch.object(base,"D",OUT), patch.object(iterate,"D",OUT), patch.object(names,"D",OUT):
        for key,n,*_ in data:
            idle()
            features.prepare(key)
            base.base(key,OUT)
            names.verify(key,n,OUT,["V","N"],"check")
    with patch.object(decode,"D",OUT),patch.object(decode,"samples",lambda _:data):
        decode.run("fresh","base")


if __name__=="__main__":
    prepare()
    baseline()
