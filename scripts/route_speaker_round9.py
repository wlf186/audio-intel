"""Verify which evaluation branch is eligible from audio only."""
from collections import Counter
import numpy as np
from scripts.speaker_round9 import D,R,OUT,load,save,SR,c
from scripts.speaker_round8.data import samples
from scripts.check_speaker_large import cases,scene


def branch(wave: np.ndarray) -> str:
    if len(wave)>=300*SR:
        return "short-replies"
    power=np.mean(wave[:len(wave)//160*160].reshape(-1,160)**2,axis=1)
    if not len(power):
        return "unchanged"
    lo,hi=np.quantile(power,[.1,.9])
    spread=10*np.log10(max(hi,1e-12)/max(lo,1e-12))
    return "recover" if 15<=spread<32 else "unchanged"


def verify() -> None:
    result=Counter()
    for n in load(D/"real50.results")["rows"]:
        import soundfile as sf
        assert sf.info(R/(n+".wav")).duration>=300
        result["short-replies"]+=1
    for phase in ("dev","one","two"):
        for n,src,k,room in samples(phase):
            result[k+"/"+branch(c.read(D/(n+".wav")))]+=1
    for n,src,people,k,room in cases():
        x,_=scene(src,people,k,room)
        result[k+"/"+branch(np.floor(x*32768).clip(-32768,32767).astype("f")/32768)]+=1
    for n in load(OUT/"fresh.final")["rows"]:
        result["fresh/"+branch(c.read(OUT/(n+".wav")))]+=1
    print(result)
    save(OUT/"routes.json",result)


if __name__=="__main__":
    verify()
