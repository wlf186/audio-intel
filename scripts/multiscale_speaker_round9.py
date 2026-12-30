"""Research only. Re-evaluate anonymous weak speech without extending names."""
from collections import Counter
from unittest.mock import patch
import sys

import numpy as np
import torch

from audio_intel.gpu import gpu_lease
from scripts import context_speaker_round9 as context, utterance_speaker_round9 as voice
from scripts import round9_final as frozen, speaker_round9 as lab
from scripts.speaker_round4.extract import model as encoder, extract_feature
from scripts.speaker_round9 import OUT, idle, names, decode, save
from scripts.speaker_round8_result import paired
from scripts.speaker_round3.refine import frames
from scripts.speaker_round7.refine import runs


def embed(n,spans):
    dest=OUT/(n+'.scales.npz')
    if not dest.exists():
        raw=lab.c.read(lab.root(n)/(n+'.wav'))
        filt=context.continuous(n,'filter')
        vectors=[]
        for advanced in (False,True):
            for dur in [1.3,2.55]:
                inputs=[]
                length=round(dur*lab.SR)
                for x in (raw,filt):
                    for a,b in spans:
                        y=x[a*160:b*160]
                        for offset in np.linspace(0,max(0,len(y)-length),3).astype(int):
                            inputs.append(torch.from_numpy(np.resize(y[offset:offset+length],length)))
                net=encoder(advanced)
                f=extract_feature(inputs)[0].cuda()
                y=torch.cat([net(q) for q in f.split(16)]).cpu().numpy().reshape(2,len(spans),3,-1)
                vectors.extend(y.mean(2))
        np.savez(dest,vectors=vectors)
    with np.load(dest) as cache:
        return cache['vectors']


def stabilize(inputs, turns):
    _, original, _, track, spans, _ = inputs
    if turns == original:
        return original
    out = frames(turns, len(track))
    groups = [Counter(out[a:b]).most_common()[0][0] for a,b in spans]
    old = [Counter(track[a:b]).most_common()[0][0] for a,b in spans]
    for i, (a,b) in enumerate(spans):
        if groups[i] != old[i] and groups.count(groups[i]) == 1 and b-a < 280:
            l,h = max(0,a-8), min(len(track),b+8)
            out[l:h] = track[l:h]
    return [[a/100,b/100,j] for a,b,j in runs(out)]


def assign(n, inputs):
    w, t, k, track, spans, mat = inputs
    if len(spans) < 3:
        return t
    alt = voice.decision(inputs, (1,.35,.62))
    if alt == t:
        idle()
        with torch.inference_mode(), gpu_lease():
            vec = embed(n, spans)
        vec /= np.maximum(1e-8,np.linalg.norm(vec,axis=-1,keepdims=True))
        mat = dict(mat)
        mat[12] = np.mean(vec @ vec.transpose(0,2,1),axis=0)
        alt = voice.decision((w,t,k,track,spans,mat),(12,0,.42),merge_only=False)
    return stabilize(inputs, alt)


def regression(phase):
    files = names(phase)
    with frozen.routing():
        decode(files, "K", "dense")
        context.run(phase, ["agc_22_hybrid"])
        with patch.object(voice, "D", lab.root(files[0])):
            voice.vectorize(phase)
            trials = {}
            for n in files:
                inputs = voice.matrices(n)
                turns = assign(n, inputs)
                with patch.object(frozen, "candidate", voice.words), patch.object(frozen, "coherent", return_value=turns):
                    trials[n] = frozen.evaluate(n)
            counts = sum((r["candidate"] for r in trials.values()), Counter())
            result = dict(counts=counts, interval=paired(trials, "candidate"))
            save(OUT / (phase+".scaled"), dict(rows=trials, summary=result))
            print(phase, result)


if __name__ == "__main__":
    frozen.seal()
    for phase in sys.argv[1:]:
        regression(phase)
