"""Require recurring missed speech before launching a second decode."""
from scripts.speaker_round8.data import D, load, samples
from scripts.speaker_round8.select import profile
from scripts.speaker_round8.gaps import original
from scripts.speaker_round8.sweep import level
from scipy.ndimage import uniform_filter1d
from scripts.speaker_round7.refine import runs
import numpy as np


def uncovered(n):
    p, x, loud = level(n)
    size = min(len(p), len(x))
    mask = (uniform_filter1d(p[:size], 11) > .35) & (uniform_filter1d(x[:size], 9) < .06*loud)
    for a, b, _ in original(n):
        mask[max(0,round(a*100)-10):round(b*100)+10] = False
    missing = sum(b-a for a,b,_ in runs(np.where(mask,0,-1)) if b-a>=70)
    return missing/max(size,1)


def trigger(n):
    return 15 <= profile(n)[0] < 32 and uncovered(n) >= .05


if __name__=="__main__":
    for phase,items in load(D/"split.json").items():
        for kind in ["real", "mix0", "mix5"]:
            names = items["real"] if kind=="real" else [n for n,*_ in samples(phase,[kind])]
            xs = [uncovered(n) for n in names if profile(n)[0]>=15]
            print(phase,kind,len(xs),sum(x>=.05 for x in xs),np.round(np.percentile(xs,[0,50,100]),3))
