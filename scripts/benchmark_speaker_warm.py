"""Measure the incremental cost of cached requests with resident stage models."""
from statistics import median
from time import monotonic
from unittest.mock import patch

from scripts.speaker_round8.data import D, c, idle, load
from scripts.speaker_round8.decode import decode
from scripts.speaker_round8.select import path
from audio_intel.gpu import gpu_lease


def main():
    import gc
    import torch
    from qwen_asr import Qwen3ASRModel, Qwen3ForcedAligner
    task = load(D/"short.cost")
    n = task["name"]
    fresh = [{k:v for k,v in row.items() if k not in ("language","words","text")}
             for key in [path(n),"gapwet"] for row in load(D/(n+"."+key))]
    results = {}
    for op, cls in [("transcribe",Qwen3ASRModel),("align",Qwen3ForcedAligner)]:
        idle()
        cache = []
        original = cls.from_pretrained

        def reuse(*args, **kwargs):
            if not cache:
                cache.append(original(*args, **kwargs))
            return cache[0]

        costs = []
        with patch.object(cls,"from_pretrained",side_effect=reuse):
            for i in range(4):
                start = monotonic()
                rows = decode(fresh,op,12)
                torch.cuda.synchronize()
                costs.append(monotonic()-start)
        cache.clear()
        gc.collect()
        torch.cuda.empty_cache()
        results[op] = costs
        fresh = rows
    results["median_cost"] = sum(median(v[1:]) for v in results.values())
    results["percent"] = 100*results["median_cost"]/task["baseline"]["elapsed"]
    print(results)
    c.save(D/"short.warm",results)


if __name__=="__main__":
    main()
