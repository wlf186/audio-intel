import hashlib
import sys
from functools import lru_cache

import numpy as np
import torch
from funasr.models.campplus.model import CAMPPlus
from funasr.models.campplus.utils import extract_feature
from scipy.signal import butter, sosfilt

from asr.pipeline import run_vad
from audio_intel.gpu import gpu_lease
from scripts.speaker_lab import corpus, features
from scripts.speaker_round4.common import ROOT, Path, check, ids, load


@lru_cache
def model(adv):
    if not adv:
        import copy

        return copy.deepcopy(features.model().model).eval().cuda()
    m = load(Path(__file__).parent / "audio_intel/model_manifest.json")["models"][0]
    f = ROOT / "adv" / m["required_files"][0]
    assert (f.parent / ".complete").read_text().strip() == m["revision"] and hashlib.sha256(
        f.read_bytes()
    ).hexdigest() == m["sha256"][f.name]
    net = CAMPPlus(feat_dim=80, embedding_size=192)
    net.load_state_dict(torch.load(f, map_location="cpu", weights_only=True))
    return net.eval().cuda()


def high(x):
    y = sosfilt(butter(2, 90, fs=16000, btype="high", output="sos"), x)
    return (y * min(4, 0.9 / max(1e-6, np.abs(y).max()))).astype("float32")


@torch.inference_mode()
def windows(audio, vad, dur, step, adv):
    b = []
    for start, end in vad:
        a = start
        while a + dur < end + step:
            b.append((a, min(end, a + dur)))
            a += step
    if not b:
        b = list(vad)
    v = []
    net = model(adv)
    for i in range(0, len(b), 64):
        xx = [
            torch.from_numpy(np.resize(audio[int(a * 16000) : int(e * 16000)], round(dur * 16000)))
            for a, e in b[i : i + 64]
        ]
        v.append(net(extract_feature(xx)[0].cuda()).cpu().numpy())
    return np.array(b), np.concatenate(v)


def run(n, dev):
    check()
    f = ROOT / (n + ".extra.npz")
    if f.exists():
        return
    src = ROOT / (n + ".wav")
    x = corpus.read(src)
    with features.store(src) as store:
        raw = np.array([(r["start"], r["end"]) for r in run_vad(store, 16000)])
    with np.load(ROOT / (n + ".npz")) as z:
        vad = z["vad"]
    d = dict(vad=raw)
    with gpu_lease():
        for name, sig, seg, dur, step, adv in [
            ("adv", x, raw, 1.5, 0.75, True),
            ("long", x, vad, 2.0, 1.0, False),
            ("short", x, vad, 0.75, 0.375, False),
            ("plain", x, raw, 1.5, 0.75, False),
            ("high", high(x), vad, 1.5, 0.75, False),
        ]:
            if not dev and name != "adv":
                continue
            d[name + "b"], d[name] = windows(sig, seg, dur, step, adv)
    np.savez(f.with_suffix(".tmp.npz"), **d)
    f.with_suffix(".tmp.npz").replace(f)
    print(n, flush=True)


if __name__ == "__main__":
    features.ROOT = ROOT
    for p in sys.argv[1:]:
        for n in ids(p):
            if (ROOT / (n + ".npz")).exists():
                run(n, True)
