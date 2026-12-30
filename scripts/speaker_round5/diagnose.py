"""Trace reductions in correct identifications to the new dominant group."""

from unittest.mock import patch

import numpy as np

from scripts.speaker_round5.run import (
    OUT,
    ROOT,
    a,
    corpus,
    crop,
    evaluate,
    load,
    metrics,
    native,
    predict,
    reference,
    refs,
    save,
    v,
)


def evidence(ref, turns, mapping):
    speakers, ids, grid = metrics.table(ref, turns)[:3]
    m = grid[1:, 1:]
    out = {}
    for i, name in enumerate(speakers):
        assigned = [j for j, k in enumerate(ids) if mapping.get(str(k)) == name]
        j = int(m[i].argmax())
        out[name] = dict(
            correct=bool(2 * m[i, assigned].sum() > m[:, assigned].sum()),
            dominant=str(ids[j]),
            share=float(m[i, j] / max(1, m[:, j].sum())),
            seconds=grid[i + 1].sum().item() / 100,
            covered=float(m[i, j] / max(1, grid[i + 1].sum())),
        )
    return out


def losses():
    for n in sum(load(ROOT / "split.json")["groups"].values(), []):
        b = load(OUT / f"{n}.paired.json")["B"]
        c = load(OUT / f"{n}.paired.json")["C"]
        if b["names"]["N1"]["correct"] <= c["names"]["N1"]["correct"]:
            continue
        start = 101 if n.startswith("MTG") else 361 if n.startswith("R") else 0
        ref = crop(reference(n), start)
        before = evidence(ref, crop(b["turns"], start), b["mapping"])
        after = evidence(ref, crop(c["turns"], start), c["mapping"])
        assert sum(s["correct"] for s in after.values()) == c["names"]["N1"]["correct"]
        for name, old in before.items():
            if old["correct"] and not after[name]["correct"]:
                row = dict(turns=crop(c["turns"], start))
                with (
                    patch.object(a, "embedding", lambda x: np.ones(1)),
                    np.load(ROOT / (n + ".npz")) as cache,
                ):
                    from scripts.speaker_round5.run import cluster, pipeline

                    x = corpus.read(ROOT / (n + ".wav"))
                    with patch.object(pipeline, "_cluster_speakers", cluster):
                        original, _ = a.cluster(x, native(cache), "B", 706)
                    assert original["turns"] == c["turns"]
                    row["excluded"] = original["excluded"]
                    entries = evaluate.gallery(refs(n)[0])
                    enh = ROOT / (n + ".enh.wav")
                    clips = a.probes(x, enh if enh.exists() else None, row, entries)
                    guesses, why = predict(clips, entries, {}, None)
                    assert {str(k): x for k, x in guesses.items()} == c["mapping"]
                    group = int(after[name]["dominant"])
                    raw, clean, _ = clips[group]
                    reason = why[group]
                    restored = False
                    if clean:
                        match, _ = v.decide(raw, raw, entries)
                        restored = bool(match and match["person_id"] == name)
                    yield dict(
                        meeting=n,
                        before=old,
                        after=after[name],
                        reason=reason,
                        clips=len(raw),
                        without_veto=restored,
                    )


if __name__ == "__main__":
    save(OUT / "losses.json", list(losses()))
