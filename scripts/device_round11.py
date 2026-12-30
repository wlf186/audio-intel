"""Cross-device acoustic controls with fixed galleries and new test combinations."""
import numpy as np
from scripts import speaker_round10 as lab


def generate(phase,root,wet=False):
    from audio_intel.gpu import gpu_lease
    names = np.random.default_rng(11001).permutation(lab.devices(phase))
    for condition in range(4):
        path = root/f"{str(wet) if wet else ''}{phase}{condition}.npz"
        if path.exists():
            continue
        clips = []
        lab.idle()
        for i,s in enumerate(names):
            x = lab.c.read(lab.R/f"vp{s}.wav",2,8)
            q = lab.c.read(lab.R/f"q{s}.wav",0,15)
            rng = np.random.default_rng(11100+i)
            if condition:
                room = i%2
                x = x+lab.noise(room,len(x),30010+i)*lab.rms(x)*.4
                ir = rng.normal(size=4000)*np.exp(-np.arange(4000)/1200)*.012
                ir[0] = 1
                from scipy.signal import fftconvolve
                q = fftconvolve(q,ir)[:len(q)]
                if condition==3:
                    q[:96000]*=.2
                q += lab.noise(room^(condition!=1),len(q),50000+i)*lab.rms(q)*(.56 if condition!=2 else 1)
            if wet=="full":
                clips.extend([x.astype("f"),q.astype("f")])
                continue
            clips.extend([x.astype("f"),*np.split(q.astype("f"),5)])
        with gpu_lease():
            if wet=="adv":
                import torch
                from scripts.speaker_round4.extract import model,extract_feature
                net = model(True)
                with torch.inference_mode():
                    arrays = []
                    step = 6
                    for batch in [clips[::step], [x for i,x in enumerate(clips) if i%step]]:
                        data = []
                        for i in range(0,len(batch),24):
                            xx = [torch.from_numpy(x) for x in batch[i:i+24]]
                            data.append(net(extract_feature(xx)[0].cuda()).cpu().numpy())
                        arrays.append(np.concatenate(data).reshape(80,-1,192))
                    v = lab.unit(np.concatenate(arrays,1))
            else:
                v = lab.encode(clips,"raw").reshape(80,2 if wet=="full" else 6,2,-1)
        with path.with_suffix(".part").open("wb") as f:
            np.savez(f,v=v,names=names)
        path.with_suffix(".part").replace(path)


if __name__=="__main__":
    from scripts.speaker_round11 import OUT
    import sys
    phase = sys.argv[1]
    generate(phase,OUT)
    generate(phase,OUT,"full")
    generate(phase,OUT,"adv")
