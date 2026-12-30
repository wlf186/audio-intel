"""Measure known additive noise before AAC. Use no labels at inference."""
import numpy as np
from scipy.signal import welch
from unittest.mock import patch
from .scenes import D,SR,c,background,noise
from . import scenes
from .results import load


def energy(x):
    f,p = welch(x,SR,nperseg=2048)
    return [float(p[f<250].sum()/p.sum()),float(p[(f>=250)&(f<4000)].sum()/p.sum())]


def run():
    rows = []
    for j in range(2):
        vals = []
        for i in range(6):
            duration = round((load(D/f'{i}-mixed0.json')['turns'][-1][1]+1)*SR)
            with patch.object(scenes,'background',return_value=background(j)):
                y = noise(i,duration,501+i)*10**(-44/20)
            low,band = energy(y)
            vals.append([low*100,band*100,10*np.log10(band*np.mean(y**2))])
        rows.append(np.mean(vals,axis=0).round(3).tolist())
    c.save(D/'bands.json',rows)


if __name__=='__main__':
    run()
