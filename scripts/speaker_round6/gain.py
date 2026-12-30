"""Bound extra waveform memory to two minutes of mono audio."""
import numpy as np
from asr import pipeline


class GainView(pipeline.AudioStore):
    def __init__(self, source):
        self.source = source

    def __len__(self):
        return len(self.source)

    def __getitem__(self, key):
        return np.clip(self.source[key]*8,-.99,.99)


def extra_regions(store):
    view = GainView(store)
    if len(store)<=120*16000:
        view = np.concatenate([view[k:min(k+960000,len(view))] for k in range(0,len(view),960000)])
    return pipeline.run_vad(view,16000)
