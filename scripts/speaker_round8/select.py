"""Scope secondary decoding by acoustic evidence only."""
from functools import lru_cache

from .data import D,R,SR,c,np
from .sweep import level


@lru_cache(32)
def profile(n):
    p,energy,loud=level(n)
    dynamic=10*np.log10(max(1e-12,loud)/max(np.quantile(energy,.10),1e-12))
    root=D if (D/(n+".frames.npy")).exists() else R
    x=c.read(root/(n+".wav"),0,120)
    frames=x[:len(x)//320*320].reshape(-1,320)
    # Estimate noise colour in the quietest fifth of the recording.
    power=np.mean(frames**2,axis=1)
    silence=frames[power<=np.quantile(power,.2)]
    psd=np.median(np.abs(np.fft.rfft(silence*np.hanning(320)))**2,axis=0)
    band=psd[5:81].sum()/max(psd.sum(),1e-12)
    return dynamic,band


def bypass(n):
    dynamic,band=profile(n)
    return dynamic>=32 and len(level(n)[0])<30000


def path(n):
    return "gapnoisesparse" if profile(n)[1]>=.2 else "gapsparseraw"
