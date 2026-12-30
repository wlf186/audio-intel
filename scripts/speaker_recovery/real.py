"""Measure insertions on long recordings separately from frozen attribution."""
from collections import Counter
from functools import lru_cache
import sys
from unittest.mock import patch

import numpy as np
from scipy import signal
from scipy.ndimage import uniform_filter1d

from scripts.speaker_round8 import filter as noise_filter
from scripts.speaker_round8.data import D, R, SR, c, load, norm
from scripts.speaker_round8.gaps import original
from scripts.speaker_round8.iterate import combine
from scripts.speaker_round8.recover import batch
from scripts.speaker_round8.score import edit
from scripts.speaker_round8.select import profile


class LocalFilter:
    """Apply the same filter locally, with 30 s of context each side."""
    def __init__(self, n):
        self.path = R / (n + ".wav")
        self.p = np.load(R / (n + ".frames.npy"), mmap_mode="r").max(1)

    @lru_cache(2)
    def window(self, index, end):
        start = max(0, index-30)
        x = c.read(self.path, start, min(len(self.p)/100, end+30))
        _, _, z = signal.stft(x, SR, nperseg=480, noverlap=320, nfft=512)
        power = np.square(abs(z))
        indices = np.flatnonzero(self.p[start*100:start*100+z.shape[1]] < .1)
        if len(indices) < 50:
            return x
        floor = np.median(power[:, indices], axis=1, keepdims=True) / .693
        local = uniform_filter1d(power, 7, axis=1)
        mask = np.maximum(.08, 1-floor/np.maximum(local, 1e-14))
        _, y = signal.istft(z*mask, SR, nperseg=480, noverlap=320, nfft=512)
        return y[:len(x)].astype("f")

    def __getitem__(self, sl):
        index = sl.start // (30*SR) * 30
        end = max(index+30, (sl.stop+SR-1)//SR)
        off = max(0, index-30)*SR
        return self.window(index, end)[sl.start-off:sl.stop-off]


def audit(n):
    ref = load(R / (n+".trans.json"))
    base = original(n)
    words = combine(n, "adaptive")
    result = Counter()
    old = iter(words)
    assert all(any(r == w for r in old) for w in base)
    added = Counter(map(tuple, words)) - Counter(map(tuple, base))
    for (a,b,w), num in added.items():
        count = len(norm(w))*num
        result["insert"] += count
        if not any(l <= (a+b)/2 < h for l,h,_,_ in ref):
            result["outside"] += count
    for i,(a,b,s,t) in enumerate(ref):
        if not any(a <= (l+h)/2 < b for l,h,w in added):
            continue
        if any(j!=i and a<h and b>l for j,(l,h,_,_) in enumerate(ref)):
            continue
        x,y = ["".join(norm(w) for l,h,w in group if a<=(l+h)/2<b) for group in (base,words)]
        d,e = edit(norm(t),x),edit(norm(t),y)
        result.update({"solo":len(y)-len(x), "ref":len(norm(t)), "before":d, "after":e,
                       "improved":int(e<d), "worse":int(e>d), "same":int(e==d)})
    return result


if __name__=="__main__":
    for phase in sys.argv[1:]:
        with patch.object(noise_filter, "suppress", lru_cache(1)(LocalFilter)):
            batch(phase,True)
        total = Counter()
        for n in load(D/"split.json")[phase]["real"]:
            if profile(n)[0] >= 15:
                total.update(audit(n))
        print(phase,total)
        c.save(D/(phase+".insertions"),total)
