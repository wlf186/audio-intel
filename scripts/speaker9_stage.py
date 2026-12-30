"""Offline timing child. Keep the main ASR batch intact and reuse its model once."""
import sys
from unittest.mock import patch

from asr import stage


def main():
    import numpy as np
    from qwen_asr import Qwen3ASRModel, Qwen3ForcedAligner
    operation=sys.argv[1]
    cls={"transcribe": Qwen3ASRModel,"align":Qwen3ForcedAligner}[operation]
    load=cls.from_pretrained
    method=getattr(stage,operation)
    cached=[]

    def reuse(*args,**kwargs):
        if not cached:
            cached.append(load(*args,**kwargs))
        return cached[0]

    def run(payload):
        result=method(payload)
        extra=payload["supplement"]
        if extra:
            with np.load(payload["waveforms"],allow_pickle=False) as arrays:
                def read(items):
                    return [(arrays[q["wave"]],16000) for q in items]
                task=dict(model_path=payload["model_path"],chunks=extra,batch_size=12,
                          compute_device=payload["compute_device"])
                result["supplement"]=method.__wrapped__(task,read)["chunks"]
        return result

    with patch.object(cls,"from_pretrained",side_effect=reuse),patch.object(stage,operation,run):
        stage.main()


if __name__=="__main__":
    main()
