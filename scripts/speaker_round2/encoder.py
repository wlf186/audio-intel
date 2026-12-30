"""Independent CPU speaker verifier. Only read the isolated lab manifest."""

from functools import lru_cache
import hashlib
import json
from pathlib import Path

import torch
import numpy as np
from funasr.models.eres2net.eres2netv2 import ERes2NetV2
from funasr.models.campplus.utils import extract_feature
from asr.verification import unit
from scripts.speaker_round2.data import ROOT


@lru_cache(1)
def secondary():
    info = json.loads((Path(__file__).parent / "audio_intel/model_manifest.json").read_text())["models"][0]
    if (ROOT / ".complete").read_text().strip() != info["revision"]:
        raise ValueError("Missing model revision")
    name = info["required_files"][0]
    path = ROOT / name
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != info["sha256"][name]:
            raise ValueError("Invalid model")
    model = ERes2NetV2()
    model.load_state_dict(torch.load(path, map_location="cpu", weights_only=True), strict=True)
    return model.eval()


@torch.inference_mode()
def embedding(samples):
    model = secondary()
    x = torch.from_numpy(np.ascontiguousarray(samples, dtype="float32"))
    return unit(model(extract_feature([x])[0])[0].numpy())
