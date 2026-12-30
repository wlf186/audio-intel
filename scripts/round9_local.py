"""Estimate coloured noise only on locally inactive frames."""
from functools import lru_cache
import numpy as np
from scipy import signal
from scipy.ndimage import uniform_filter1d
from scripts.speaker_round9 import c, root, SR


@lru_cache(2)
def local(n, block):
    folder=root(n)
    offset=max(0,block-15)
    x=c.read(folder/(n+".wav"),offset,block+56)
    p=np.load(folder/(n+".frames.npy"),mmap_mode="r")[offset*100:(block+56)*100].max(1)
    z=signal.stft(x,SR,nperseg=480,noverlap=320,nfft=512)[2]
    energy=np.abs(z)**2
    gaps=np.flatnonzero(p[:z.shape[1]]<.1)
    if len(gaps)<30:
        gaps=np.argsort(energy.sum(0))[:40]
    floor=np.maximum(1e-14,np.median(energy[:,gaps],axis=1,keepdims=True)/.693)
    ratio=energy/floor
    scale=np.clip(uniform_filter1d(np.quantile(ratio,.28,axis=0)/.329,19),.45,1.75)
    return offset,z,ratio,scale


def filtered(n,a,b,mode):
    offset,z,r,scale=local(n,int(a//30)*30)
    start=round((a-offset)*100)
    end=round((b-offset)*100)
    l=max(0,start-25)
    sl=slice(l,end+25)
    power=r[:,sl]
    if mode!="G":
        power=power/scale[sl]
    sn=uniform_filter1d(power,7,axis=1)
    mask=np.clip(1-1/np.maximum(sn,1e-9),.08,1)
    if mode=="I":
        mask=np.sqrt(mask)
    if mode=="J":
        mask=np.maximum(.04,1-1.35/np.maximum(sn,1e-9))
    if mode=="K":
        mask=mask*np.linspace(1,3,len(mask))[:,None]
    if mode=="L":
        colour=np.median(np.abs(z)**2/np.maximum(r,1e-10),axis=1,keepdims=True)
        mask=mask*np.clip((np.median(colour)/np.maximum(colour,1e-12))**.25,.3,3.)
    y=signal.istft(z[:,sl]*mask,SR,nperseg=480,noverlap=320,nfft=512)[1]
    x=y[(start-l)*160:(end-l)*160]
    return np.clip(x*min(25,.06/(x.std()+1e-7)),-.99,.99).astype("f")
