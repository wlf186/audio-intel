from functools import lru_cache
from audio_intel.config import settings


@lru_cache(1)
def model():
    from funasr import AutoModel
    return AutoModel(model=str(settings.models_dir/"FSMN-VAD"),device="cpu",disable_update=True,disable_pbar=True,ncpu=1)


def detect(x):
    result=model().generate(input=x,fs=16000)
    return [[a/1000,b/1000] for a,b in result[0]["value"]] if result else []
