"""Cache CAM++ windows. No reference labels are used in feature extraction."""
from functools import lru_cache
import hashlib
import sys
import time

import numpy as np
import soundfile as sf
from funasr import AutoModel

from asr.enhancement import enhance_independent
from asr.pipeline import run_vad
from audio_intel.config import settings
from audio_intel.audio_store import AudioStore, speaker_windows, window_audio
from audio_intel.verification import policy
from scripts.speaker_lab.corpus import ROOT, RATE, read, wav


@lru_cache(1)
def model():
    return AutoModel(model=str(settings.models_dir/'CAM++'), device='cpu', disable_update=True, disable_pbar=True)


def windows(audio, descriptors):
    outputs = []
    for start in range(0, len(descriptors), 16):
        samples = [window_audio(audio, window) for window in descriptors[start:start+16]]
        batch = model().generate(input=samples, cache={}, is_final=True, batch_size=16)
        outputs.extend(item['spk_embedding'].detach().cpu().numpy() for item in batch)
    return np.concatenate(outputs)


def store(path):
    audio = AudioStore(ROOT/'spill', memory_limit_bytes=512*1024**2)
    with sf.SoundFile(path) as f:
        assert f.samplerate == RATE
        for block in f.blocks(RATE*30, dtype='float32'):
            audio.append(block)
    audio.sealed = True
    return audio


def prepare(name):
    started = time.monotonic()
    src = ROOT/f'{name}.wav'
    target = ROOT/f'{name}.enh.wav'
    dest = ROOT/f'{name}.npz'
    with src.open('rb') as f:
        key = hashlib.file_digest(f, 'sha256').hexdigest()+policy()+'/6-1.5-0.9'
    if dest.exists():
        with np.load(dest) as cache:
            if cache['key'] == key and (target.exists() or not cache.get('applied', True)):
                return
    if sf.info(src).samplerate != RATE:
        normalized = ROOT/f'{name}.mono.wav'
        wav(normalized, read(src))
        src = normalized
    with store(src) as audio:
        vad = run_vad(audio, RATE)
        report = enhance_independent(src, target, vad, lambda *_: None, lambda *_: None,
                                     speech_enhancement=True, background_denoise=True,
                                     speech_enhancement_strength=1.5, background_denoise_strength=.9)
        if report['status'] not in ('applied', 'bypassed'):
            raise ValueError(report['reason'])
        applied = report['status'] == 'applied'
        vad = report.get('speech_regions', vad)
        desc = speaker_windows(audio, vad)
        if not desc:
            raise ValueError(f'{name}: no speech detected')
        raw = windows(audio, desc)
    enhanced = raw
    if applied:
        with store(target) as clean:
            enhanced = windows(clean, desc)
    temp = dest.with_suffix('.tmp.npz')
    np.savez(temp, applied=applied, key=key, raw=raw, enhanced=enhanced, bounds=[w[:2] for w in desc],
             vad=[[v['start'], v['end']] for v in vad])
    temp.replace(dest)
    print('features', name, len(desc), round(time.monotonic()-started, 1), flush=True)


if __name__ == '__main__':
    for name in sys.argv[1:]:
        prepare(name)
