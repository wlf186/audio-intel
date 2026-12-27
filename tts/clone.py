"""Separate the end of the clone reference from the start of generated speech."""
from __future__ import annotations

from typing import Any


# Two frames of the pinned 12.5 Hz codec give the final phoneme 160 ms to decay.
REFERENCE_SILENCE_FRAMES = 2


def create_prompt(model: Any, reference: dict[str, Any]) -> list[Any]:
    import numpy as np
    import torch

    path = reference["reference_audio_path"]
    prompts = model.create_voice_clone_prompt(
        ref_audio=path, ref_text=reference["reference_text"], x_vector_only_mode=False,
    )
    if len(prompts) != 1:
        raise RuntimeError("Expected one voice-clone prompt per reference")
    prompt = prompts[0]
    if getattr(prompt, "ref_code", None) is None:
        return prompts

    # Encode the silence in context once per reference. Keep the original codes
    # and speaker embedding even if re-encoding the longer input changes them.
    tokenizer = model.model.speech_tokenizer
    rate = tokenizer.get_input_sample_rate()
    padding = REFERENCE_SILENCE_FRAMES * tokenizer.get_encode_downsample_rate()
    audio = tokenizer.load_audio(path, target_sr=rate)
    padded = tokenizer.encode(np.pad(audio, (0, padding)), sr=rate).audio_codes[0]
    if len(padded) != len(prompt.ref_code) + REFERENCE_SILENCE_FRAMES:
        raise RuntimeError("Unexpected padded clone reference length")

    # Qwen uses ref_code for both generation and decoding, then trims the
    # entire reference. Padding only at decode time allows a generated tail.
    prompt.ref_code = torch.cat((prompt.ref_code, padded[-REFERENCE_SILENCE_FRAMES:]), dim=0)
    return prompts
