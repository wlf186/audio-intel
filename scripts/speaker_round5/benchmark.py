"""Run real ASR in a sandbox. Check the production diarizer against cached input."""

from unittest.mock import patch

import numpy as np

from scripts import benchmark_speaker_trial as bench
from scripts.speaker_lab import features
from scripts.speaker_round4.timing import sources
from scripts.speaker_round5.run import (
    ORIGINAL,
    OUT,
    ROOT,
    a,
    check,
    cluster,
    native,
    pipeline,
    save,
)


def timed(n, mode):
    observe = {}
    original = pipeline.diarize

    def capture(*args, **kw):
        result = original(*args, **kw)
        turns, matches, status = result
        observe.update(
            turns=[[t["start"], t["end"], int(t["speaker"].split("_")[-1])] for t in turns],
            names={key: x["person_id"] for key, x in matches.items()},
        )
        return result

    with (
        patch.object(bench, "ROOT", OUT),
        patch.object(bench, "OLD", ROOT),
        patch.object(bench, "sources", sources),
        patch.object(a, "embedding", lambda x: np.ones(1)),
        patch.object(pipeline, "diarize", capture),
        patch.object(pipeline, "_cluster_speakers", cluster if mode == "C" else ORIGINAL),
    ):
        features.model.cache_clear()
        row = bench.run("B", None, n)
    return dict(row, mode=mode, **observe)


def parity(n):
    from scripts.speaker_lab import corpus, evaluate
    from scripts.speaker_round2.match import predict
    from scripts.speaker_round4.common import load
    from scripts.speaker_round4.names import refs

    x = corpus.read(ROOT / (n + ".wav"))
    enh = ROOT / (n + ".enh.wav")
    with (
        np.load(ROOT / (n + ".npz")) as z,
        patch.object(pipeline, "_cluster_speakers", cluster),
        patch.object(a, "embedding", lambda x: np.ones(1)),
    ):
        row, _ = a.cluster(x, native(z), "B", 706)
        entries = evaluate.gallery(refs(n)[0])
        clips = a.probes(x, enh if enh.exists() else None, row, entries)
        names = {f"Speaker_{k}": s for k, s in predict(clips, entries, {}, None)[0].items()}
    for i in (1, 2):
        result = load(OUT / f"{n}.time{i}.json")
        if result["names"] != names or result["turns"] != row["turns"]:
            save(OUT / f"{n}.offline.json", dict(names=names, turns=row["turns"]))
        assert result["names"] == names and result["turns"] == row["turns"], n
    print("parity", n, flush=True)


if __name__ == "__main__":
    names = ["MTG_32100", "R8002_M8002"]
    for n in names:
        for i, k in enumerate("BCCB"):
            check()
            path = OUT / f"{n}.time{i}.json"
            if not path.exists():
                result = timed(n, k)
                save(path, result)
                print(n, k, result["elapsed"], flush=True)
    for n in names:
        parity(n)
    save(OUT / "parity.json", names)
