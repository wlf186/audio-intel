"""Read-only paired regression. Recompute all three variants on frozen fourth-round features."""

import sys
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import numpy as np

from asr import pipeline
from asr import verification as v
from scripts.speaker_lab import corpus, evaluate, metrics
from scripts.speaker_round2 import acoustics as a
from scripts.speaker_round2.match import predict
from scripts.speaker_round4.common import ROOT, load, save
from scripts.speaker_round4.dev import reference, score
from scripts.speaker_round4.names import refs, score_names
from scripts.speaker_round4.trial import crop, digest
from scripts.speaker_round5.stable import stable_cluster

OUT = Path("tmp/splab5")
ORIGINAL = pipeline._cluster_speakers


def check():
    if time.time() - int((OUT / "start").read_text()) > 7200:
        raise TimeoutError()


def cluster(vectors, speakers, backend):
    if speakers is not None or len(vectors) < pipeline.SHORT_DIARIZATION_WINDOW_LIMIT:
        return ORIGINAL(vectors, speakers, backend)
    return stable_cluster(vectors, backend)


def identity(ref, t, clips, groups, known, policy):
    table = metrics.table(ref, t)

    def match(omit):
        entries = evaluate.gallery(groups, omit)
        if not entries:
            return {}, dict.fromkeys(clips, "empty")
        with patch.object(v, "decide", policy):
            return predict(clips, entries, {}, None)

    names, reasons = match(None)
    result = metrics.identity(table, known, names)
    for i, s in enumerate(table[0]):
        if s not in known:
            continue
        other = match(s)[0]
        m = table[2][1:, 1:]
        counts = [
            m[:, [j for j, u in enumerate(table[1]) if other.get(u) == target]].sum(1)
            for target in set(other.values())
        ]
        result["fa"] += int(any(2 * x[i] > x.sum() for x in counts))
        result["unknown"] += 1
    return result, names, reasons


def no_veto(raw, clean, entries):
    # Retain the original branch's threshold even when disabling the enhanced vote.
    return v.decide_saved(raw, raw if clean is not None else None, entries)


def narrower(raw, clean, entries):
    match, reason = v.decide_saved(raw, clean, entries)
    if reason != "close":
        return match, reason
    scores = np.stack([e[1] for e in entries]) @ v.unit(np.mean(raw, axis=0))
    best = int(scores.argmax())
    if scores[best] - np.partition(scores, -2)[-2] < 0.06:
        return None, reason
    person, center, refs_, weak = entries[best]
    if np.median(refs_ @ v.unit(np.mean(raw, axis=0))) < 0.38:
        return None, "inconsistent"
    for branch in (raw, clean):
        if branch is None:
            continue
        votes = np.stack(branch) @ np.stack([e[1] for e in entries]).T
        if np.mean((votes.argmax(1) == best) & (votes[:, best] >= 0.35)) < 0.7:
            return None, "mixed"
    return {"person_id": person["id"]}, "accepted"


def native(z):
    # FunASR smooth calls round(x, 2). np.float64 and float disagree on ties.
    return dict(bounds=z["bounds"].astype(object), vad=z["vad"].astype(object), raw=z["raw"])


def trial(n, seal):
    check()
    out = OUT / (n + ".paired.json")
    if out.exists():
        assert load(out)["seal"] == seal
        return
    x = corpus.read(ROOT / (n + ".wav"))
    with np.load(ROOT / (n + ".npz")) as z, patch.object(pipeline, "_cluster_speakers", cluster):
        data = native(z)
        row, _ = a.cluster(x, data, "B", 706)
    ref = reference(n)
    t = row["turns"]
    r = score(ref, t)
    r.update(turns=t, seal=seal)
    start = 101 if n.startswith("MTG") else 361 if n.startswith("R") else 0
    row["turns"] = crop(t, start)
    enh = ROOT / (n + ".enh.wav")
    # Round-four helpers also compute an ERes branch. Its return value is
    # never used by N1. Bypass that model and discard the auxiliary track.
    with patch.object(a, "embedding", lambda x: np.ones(1)):
        templates = refs(n)
        groups, _, known, _ = templates
        entries = evaluate.gallery(groups)
        clips = a.probes(x, enh if enh.exists() else None, row, entries)
        encode = v.encode
        with patch.object(v, "encode", lambda m, x: encode(m, x[:48000])):
            shorter = a.probes(x, enh if enh.exists() else None, row, entries)
    r["names"] = {}
    with patch.object(v, "decide_saved", v.decide, create=True):
        for k, policy in [("N1", v.decide), ("three", v.decide), ("gap", narrower), ("enh", no_veto)]:
            res, names, why = identity(
                crop(ref, start), row["turns"], shorter if k == "three" else clips, groups, known, policy
            )
            r["names"][k] = res
            if k == "N1":
                r.update(
                    mapping=names,
                    reasons=Counter(why.values()),
                    excluded=len(known - set(e[0]["id"] for e in entries)),
                )
    paired = {"seal": seal, "C": r}
    for mode, policy in [("A", "V1"), ("B", "N1")]:
        baseline, centers = a.cluster(x, data, mode, 706)
        current = score(ref, baseline["turns"])
        current["turns"] = baseline["turns"]
        with patch.object(a, "embedding", lambda x: np.ones(1)):
            current["names"], pred = score_names(
                crop(ref, start),
                dict(baseline, turns=crop(baseline["turns"], start)),
                x,
                enh if enh.exists() else None,
                templates,
                [policy],
                centers if mode == "A" else None,
            )
        current["mapping"] = pred[policy]
        paired[mode] = current
    save(out, paired)
    print(n, flush=True)


if __name__ == "__main__":
    seal = digest()
    assert seal == load(ROOT / "freeze.json")["hash"]
    names = sum(load(ROOT / "split.json")["groups"].values(), [])
    for n in names[int(sys.argv[1]) :: int(sys.argv[2])]:
        trial(n, seal)
