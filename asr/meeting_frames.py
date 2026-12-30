"""Isolated offline frame model. Invoked only from the ASR executor."""

import sys
from pathlib import Path
import numpy as np
import soundfile as sf
import torch
from transformers import AutoModelForAudioFrameClassification, AutoProcessor
from audio_intel.config import settings
from audio_intel.gpu import gpu_lease
from audio_intel.model_registry import models_for, model_installation


@torch.inference_mode()
def run(path: Path, destination: Path) -> None:
    from importlib.metadata import version
    if version("transformers") != "5.27.1":
        raise RuntimeError("Unexpected meeting runtime")
    info = next(m for m in models_for("asr") if m["name"] == "Nemotron-3-Diarization")
    if not model_installation(settings.models_dir, info)["installed"]:
        raise ValueError("Meeting model unavailable")
    root = settings.models_dir / info["name"]
    x, sr = sf.read(path, dtype="float32")
    if x.ndim != 1 or sr != 16000 or len(x) > 4500 * sr:
        raise ValueError("Invalid meeting input")
    processor = AutoProcessor.from_pretrained(root, local_files_only=True)
    model = AutoModelForAudioFrameClassification.from_pretrained(
        root, local_files_only=True
    ).eval()
    inputs = processor(x, sampling_rate=sr, return_tensors="pt")
    with gpu_lease():
        y = model.cuda()(**inputs.to("cuda")).logits[0].sigmoid().cpu().numpy()
    if not np.isfinite(y).all() or abs(len(y) - len(x) / 160) > 3:
        raise ValueError("Invalid frame output")
    np.save(destination, y.astype("float16"))


if __name__ == "__main__":
    run(Path(sys.argv[1]), Path(sys.argv[2]))
