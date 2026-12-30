"""VAD-only ablation for a local gain envelope. No transcript or speaker changes."""
import numpy as np
from scipy.signal import butter,sosfilt
from scipy.ndimage import gaussian_filter1d
from funasr import AutoModel
from audio_intel.config import settings
from .scenes import MODES,scene,idle,noise,c,D,SR


def boost(x):
    frames = np.pad(x,(0,(-len(x))%320)).reshape(-1,320)
    level = np.sqrt(np.mean(frames**2,axis=1))
    gain = np.clip(.05/(1e-6+gaussian_filter1d(level,10)),1,16)
    envelope = np.interp(np.arange(len(x)),np.arange(len(gain))*320+160,gain)
    return np.clip(x*envelope,-.99,.99).astype('f')


def run():
    vad = AutoModel(model=str(settings.models_dir/'FSMN-VAD'),device='cpu',disable_update=True,
                    disable_pbar=True,ncpu=1)
    def detect(x):
        result = vad.generate(input=x,fs=SR)
        mask = np.zeros(len(x)//160+1,bool)
        for a,b in result[0]['value'] if result else []:
            mask[round(a/10):round(b/10)] = True
        return mask
    def test(x,base,truth):
        cleaned = sosfilt(butter(2,100,fs=SR,btype='highpass',output='sos'),x)
        result = {}
        for k,mask in [('V',base),('gain',base|detect(boost(x))),('hp',base|detect(boost(cleaned)))]:
            result[k]=[int((truth&~mask).sum()),int((~truth&mask).sum()),int(truth.sum())]
        return result

    for i in range(6):
        target = D/f'{i}.local'
        if target.exists():
            continue
        out = {}
        for mode in MODES:
            idle()
            x,info = scene(i,mode)
            x = (np.floor(x*32768)/32768).astype('f')
            truth = np.zeros(len(x)//160+1,bool)
            base = truth.copy()
            for l,h,_ in info['turns']:
                truth[round(l*100):round(h*100)] = True
            with np.load(D/f'{i}-{mode}.npz') as z:
                for l,h in z['vad']:
                    base[round(l*100):round(h*100)] = True
            out[mode] = test(x,base,truth)
        x = (noise(i,SR*60,230+i)*10**(-44/20)).astype('f')
        mask = np.zeros(len(x)//160+1,bool)
        out['noise'] = test(x,mask,mask)
        c.save(target,out)


if __name__=='__main__':
    run()
