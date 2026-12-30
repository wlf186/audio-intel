"""Round-two acoustic measurements, without using probe annotations for decisions."""

from collections import defaultdict
from functools import lru_cache
import json
import sys
import time
from unittest.mock import patch

import numpy as np
from funasr.models.campplus.cluster_backend import ClusterBackend
from funasr.models.campplus.utils import postprocess
from asr import verification as v, pipeline
from scripts.speaker_lab import candidates, corpus, evaluate
from scripts.speaker_lab.features import model
from scripts.speaker_round2.data import ROOT, BED, check
from scripts.speaker_round2.encoder import embedding

OLD = corpus.ROOT
DEV = sorted(p.name.split(".")[0] for p in OLD.glob("R*.truth.json")) + corpus.ICSI[2:]
SIM = [
    f"val{i:02}"
    for i in [
        0,
        6,
        12,
        18,
        19,
        24,
        29,
        30,
        31,
        32,
        33,
        34,
        35,
        36,
        42,
        48,
        49,
        50,
        51,
        52,
        53,
        54,
        55,
        56,
        57,
        58,
        59,
        60,
    ]
]


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def directory(name):
    return OLD if name in DEV + SIM else ROOT


def truth(name):
    return load(directory(name) / f"{name}.truth.json")


def sources(name):
    root = directory(name)
    rows = defaultdict(list)
    if name in SIM:
        rng = np.random.default_rng(456 + int(name[-2:]) // 6)
        people = rng.permutation(np.arange(24, 48))[:20]
        for i, s in enumerate(people):
            seconds = [1.5, 2.5, 4, 5, 6, 8, 10, 12][i % 8] if i < 12 else 5
            for j in range(1 + (i >= 12) + (i >= 18)):
                rows[str(s)].append((OLD / f"v{s}_1.wav", seconds * j, seconds * (j + 1)))
        return rows
    sessions = BED[:2] if name in BED else corpus.ICSI[:2] if name in corpus.ICSI else [name]
    for session in sessions:
        for path in sorted(root.glob(f"{session}_*.wav")):
            rows[path.stem.split("_")[-2]].append((path, 0, None))
    if name.startswith("R"):
        present = set(rows) | {s for a, b, s in truth(name)}
        for path in sorted(root.glob("R*_M*_*_*.wav")):
            s = path.stem.split("_")[-2]
            if s not in present and (s in rows or len(rows) < 20):
                rows[s].append((path, 0, None))
    return rows


@lru_cache(512)
def reference(path, start, end):
    x = corpus.read(path, start, end)
    if len(x) < 16000:
        return None
    raw, vector, tag = evaluate.reference(path, start, end, None, 0)
    return raw, vector, tag, embedding(x[:96000]) if vector is not None else None


def gallery(name):
    old, groups, extra = [], [], {}
    for person, recordings in sorted(sources(name).items()):
        ref, rows, second = [], [], []
        for path, a, b in recordings:
            data = reference(path, a, b)
            if data is None:
                continue
            raw, vector, tag, other = data
            ref.append(raw)
            if vector is not None:
                source = path.stem.rsplit("_", 2)[0]
                rows.append((dict(id=f"{path.stem}-{a}", source_job_id=source), vector, dict(signal=tag)))
                second.append(other)
        p = dict(id=person, name=person)
        if ref:
            old.append((p, v.unit(np.mean(ref, 0))))
        if rows:
            groups.append((p, rows))
            extra[person] = v.unit(np.mean(second, 0))
    return old, groups, extra


def cluster(audio, cache, mode, seed):
    x, bounds, vad = (cache[k] for k in ("raw", "bounds", "vad"))
    chunks = [[a, b, None] for a, b in bounds]
    regions = [[a, b, None] for a, b in vad]
    np.random.seed(seed)
    long = len(x) >= 2048
    threshold = 0.90 if long and mode in ("new", "split") else 0.78
    strategy = "C" if mode in ("new", "split", "fixed") else mode
    labels = candidates.cluster(x, strategy, threshold, ClusterBackend(merge_thr=threshold).cpu())
    initial = len(set(labels))
    noise = np.zeros(len(x), bool)
    if mode != "A":
        labels, noise = v.review_clusters(x, labels, chunks)
    if long and mode in ("new", "split"):
        labels = candidates.split(x, labels)
    reviewed = len(set(labels))
    if mode == "new":
        # V2's merge checks already require independent turn embeddings. Veto
        # a pair if their strongest complete turns have contradictory evidence.
        original = pipeline._accepted_auto_merges

        def conservative(pairs, centers):
            return original(
                [
                    (a, b)
                    for a, b in pairs
                    if a in centers and b in centers and centers[a] @ centers[b] >= 0.78
                ],
                centers,
            )

        with patch.object(pipeline, "_accepted_auto_merges", conservative):
            labels = pipeline._refine_auto_speaker_labels(audio, chunks, regions, labels, x, model(), 16)
    else:
        labels = pipeline._refine_auto_speaker_labels(audio, chunks, regions, labels, x, model(), 16)
    turns, centers = postprocess(chunks, regions, labels, x, return_spk_center=True)
    return dict(
        turns=[[float(a), float(b), int(k)] for a, b, k in turns],
        initial=initial,
        reviewed=reviewed,
        refined=len(set(labels)),
        windows=len(x),
        excluded=sorted(round(bounds[i, 0] * 16000) for i in np.flatnonzero(noise)),
    ), centers


def probes(audio, enhanced, row, entries):
    # Capture the exact variable-length clips selected by the deployed V2 verifier.
    original = v.encode
    signals = {}
    result = {}
    labels = iter(sorted({k for a, b, k in row["turns"]}))

    def record(m, x):
        vec = original(m, x)
        signals[id(vec)] = x
        return vec

    def observe(raw, clean, people):
        label = next(labels)
        pick = np.linspace(0, len(raw) - 1, min(6, len(raw)), dtype=int)
        second = [embedding(signals[id(raw[i])]) for i in pick]
        result[label] = (raw, clean, second)
        signals.clear()
        return None, "low"

    with (
        patch.object(v, "encode", record),
        patch.object(v, "decide", observe),
        patch.object(v, "gallery", return_value=(entries, 0, 0)),
    ):
        v.verify(model(), [], audio, row["turns"], enhanced, row["excluded"])
    return result


def pack(items):
    return {
        str(k): [np.asarray(x).tolist() if x is not None else None for x in tracks]
        for k, tracks in items.items()
    }


def measure(name, modes, seed=706):
    check()
    root = directory(name)
    path = root / f"{name}.mono.wav"
    audio = corpus.read(path if path.exists() else root / f"{name}.wav")
    enhanced = root / f"{name}.enh.wav"
    with np.load(root / f"{name}.npz") as data:
        cache = {k: data[k] for k in ("raw", "bounds", "vad")}
    for mode in modes:
        dest = ROOT / f"{name}.{mode}.{seed}.json"
        if dest.exists():
            continue
        start = time.monotonic()
        row, centers = cluster(audio, cache, mode, seed)
        row["seconds"] = time.monotonic() - start
        row["centers"] = centers.tolist()
        if mode != "A" and seed == 706 and mode != "fixed":
            _, groups, _ = gallery(name)
            entries = evaluate.gallery(groups)
            row["clips"] = pack(probes(audio, enhanced if enhanced.exists() else None, row, entries))
        corpus.save(dest, row)
        print(name, mode, round(time.monotonic() - start, 2), flush=True)


if __name__ == "__main__":
    names = (
        DEV + SIM if sys.argv[1] == "dev" else sorted(p.name.split(".")[0] for p in ROOT.glob("*.truth.json"))
    )
    for n in names[int(sys.argv[2]) :: int(sys.argv[3])]:
        measure(n, ["A", "B", "fixed", "new"] if n in DEV + SIM else ["A", "B", "new"])
