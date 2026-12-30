"""Rehydrate deterministic mixtures on demand, keeping round eight immutable."""
import sys
import os
import subprocess
from scripts.speaker_round9 import OUT, D, load, c, idle


def prepare(condition="mix0"):
    from scripts.check_speaker_large import cases, scene
    files=[]
    for n,src,people,kind,room in cases():
        if kind!=condition:
            continue
        dest=OUT/(n+".wav")
        if not dest.exists():
            idle()
            x,t=scene(src,people,kind,room)
            assert t==load(D/(n+".ref"))
            c.wav(dest,x)
        if not (OUT/(n+".frames.npy")).exists():
            files.append(str(dest))
    if files:
        model=OUT/"model"
        target=OUT.parent/"splab3/model"
        if not model.exists():
            model.symlink_to(target.resolve())
        assert model.resolve()==target.resolve()
        env=dict(os.environ,PYTHONPATH=str((OUT.parent/"splab3/extra").resolve())+os.pathsep+os.getcwd())
        subprocess.run([sys.executable,"-Bu","-m","scripts.round9_large",*files],env=env,check=True)


if __name__=="__main__":
    if len(sys.argv)==1 or sys.argv[1]=="mix5":
        prepare(*sys.argv[1:])
    else:
        from scripts.speaker_round3 import neural
        from audio_intel.gpu import gpu_lease
        neural.ROOT=OUT
        neural.check=idle
        idle()
        with gpu_lease():
            neural.run(sys.argv[1:])
