"""Isolated offline frame inference. No identifiers or reference turns as input."""

import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from transformers import AutoModelForAudioFrameClassification, AutoProcessor

from audio_intel.gpu import gpu_lease
from scripts.speaker_round3.fetch import MODEL, ROOT, check


@torch.inference_mode()
def run(files):
    root = ROOT / "model"
    if (root / ".complete").read_text().strip() != MODEL["revision"]:
        raise ValueError("invalid revision")
    p = AutoProcessor.from_pretrained(root, local_files_only=True)
    model = AutoModelForAudioFrameClassification.from_pretrained(root, local_files_only=True).eval().cuda()
    for path in files:
        path = Path(path)
        dest = ROOT / (path.name.split(".")[0] + ".frames.npy")
        if dest.exists():
            continue
        check()
        start = time.monotonic()
        with sf.SoundFile(path) as f:
            if f.samplerate != 16000 or f.channels != 1:
                raise ValueError(path)
            # Use overlapping local windows only for recordings longer than 80 minutes.
            parts = []
            for offset in range(0, len(f), 4500 * 16000):
                pad = 30 * 16000
                left = max(0, offset - pad)
                f.seek(left)
                x = f.read(4500 * 16000 + pad + offset - left, dtype="float32")
                inputs = p(x, sampling_rate=16000, return_tensors="pt").to("cuda")
                y = model(**inputs).logits[0].sigmoid().cpu().numpy()
                if not np.isfinite(y).all() or abs(len(y) - len(x) / 160) > 3:
                    raise ValueError(y.shape)
                a = (offset - left) // 160
                # Independent parts are aligned to global CAM++ labels downstream.
                parts.append(y[a : a + 450000].astype("float16"))
            res = np.concatenate(parts)
        with dest.with_suffix(".part").open("wb") as h:
            np.save(h, res)
        Path(h.name).replace(dest)
        print(
            dest,
            res.shape,
            round(time.monotonic() - start, 2),
            torch.cuda.max_memory_allocated() // 2**20,
            flush=True,
        )


if __name__ == "__main__":
    with gpu_lease():
        run(sys.argv[1:])
