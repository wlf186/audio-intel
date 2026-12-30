"""Check whether background alone generates a recovery proposal."""
import sys
import os
import subprocess
from unittest.mock import patch
import numpy as np
from scripts.speaker_round9 import OUT,SR,c,save
from scripts import speaker_round9 as lab
from scripts.speaker_round6.scenes import noise
from scripts.round9_policy import short


def run():
    t=np.arange(60*SR)/SR
    examples=[np.zeros(len(t)),np.sin(t*100*np.pi),noise(0,len(t),901),noise(1,len(t),902)]
    examples.append(np.where((t%3)<.2,np.exp(-50*(t%3))*np.sin(600*t),0))
    keys=[]
    for i,x in enumerate(examples):
        n=f"negative-{i}"
        keys.append(n)
        c.wav(OUT/(n+".wav"),x.astype("f")*.01)
    env=dict(os.environ,PYTHONPATH=str((OUT.parent/"splab3/extra").resolve())+os.pathsep+os.getcwd())
    subprocess.run([sys.executable,"-Bu","-m","scripts.round9_large",*[str(OUT/(n+".wav")) for n in keys]],env=env,check=True)
    with patch.object(lab,"root",lambda n:OUT),patch.object(lab,"original",lambda n:[]):
        lab.decode(keys,"AD","short")
        counts={n:len(short(n,[])) for n in keys}
    save(OUT/"negatives.json",counts)
    print(counts)


if __name__=="__main__":
    run()
