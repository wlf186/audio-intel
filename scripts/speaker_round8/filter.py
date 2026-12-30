"""Estimate the stationary background from pauses. No access to clean audio."""
from functools import lru_cache
from scipy import signal
from scipy.ndimage import uniform_filter1d
from .data import c,np,SR,D,R


@lru_cache(1)
def suppress(n):
    root=D if (D/(n+".frames.npy")).exists() else R
    p=np.load(root/(n+".frames.npy")).max(1)
    x=c.read(root/(n+".wav"))
    if len(x)>180*SR:
        raise ValueError("Use short development windows")
    _,_,z=signal.stft(x,SR,nperseg=480,noverlap=320,nfft=512)
    power=np.square(abs(z))
    indices=np.flatnonzero(p[:z.shape[1]]<.1)
    if len(indices)<50:
        return x
    floor=np.median(power[:,indices],axis=1,keepdims=True)/.693
    local=uniform_filter1d(power,7,axis=1)
    mask=np.maximum(.08,1-floor/np.maximum(local,1e-14))
    _,y=signal.istft(z*mask,SR,nperseg=480,noverlap=320,nfft=512)
    return y[:len(x)].astype("f")
