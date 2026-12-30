"""Offline boundary and speaker verification experiments. No reference labels."""

import re

import numpy as np

from scripts.speaker_round12 import activity, identities, render_owners


def boundaries(words, post, penalty=0.05, pause=10, factor=0.05, power=0.5):
    """Speech evidence over each word, with reduced transition costs at competing peaks."""
    if not len(post) or not np.isfinite(post).all():
        raise ValueError("Missing or invalid activity")
    p, turns, _ = activity(post)
    if not turns or not words:
        raise ValueError("Missing timing or activity")
    a, b, mid = np.array(
        [
            (round(w["start"] * 100), round(w["end"] * 100), round((w["start"] + w["end"]) * 50))
            for w in words
        ]
    ).T
    a = a.clip(0, len(p) - 1)
    b = np.clip(b, a + 1, len(p))
    cs = np.vstack([np.zeros(p.shape[1]), p.cumsum(0, dtype=float)])

    def average(left, right):
        lo = left.clip(0, len(p) - 1)
        hi = np.clip(right, lo + 1, len(p))
        return (cs[hi] - cs[lo]) / (hi - lo)[:, None]

    scores = average(a, b)
    evidence = (0.8 * scores + 0.2 * average(mid - 2, mid + 3)) * np.minimum((b - a) / 25, 1.5)[
        :, None
    ] ** power
    owner = evidence.argmax(1)
    confidence = 2 * scores.max(1) - scores.sum(1)
    gap = np.maximum(0, a[1:] - b[:-1])
    cost = penalty * np.maximum(0, 1 - gap / pause)
    change = (np.diff(owner) != 0) & (np.maximum(confidence[1:], confidence[:-1]) > 0.25)
    cost[change] *= factor
    value = evidence[0].copy()
    path = np.empty_like(scores, dtype=int)
    channels = np.arange(len(value))
    for i, fee in enumerate(cost):
        best = value.argmax()
        threshold = value[best] - fee
        path[i] = np.where(value >= threshold, channels, best)
        value = np.maximum(value, threshold) + evidence[i + 1]
    owner[-1] = value.argmax()
    for i in range(len(owner) - 2, -1, -1):
        owner[i] = path[i, owner[i + 1]]
    return owner, turns


def proposal(chunks, post, rows, params=()):
    chunks = [c for c in chunks if c["text"] or c["words"]]
    words = [w for c in chunks for w in c["words"]]
    owner, turns = boundaries(words, post, *params)
    out = render_owners(chunks, words, owner, identities(rows), sentence_span=2, clause_pause=0.4)
    return repair_edges(out, post), turns


def repair_edges(out, post):
    """Attach isolated syllables at unpunctuated edges. Never bridge two pauses."""
    result = []
    for i, s in enumerate(out):
        a, b = round(s["start"] * 100), round(s["end"] * 100)
        region = post[a:b]
        clean = (2 * region[:, int(s["speaker"][8:])] - region.sum(1) > 0.5).sum()
        if (
            clean < 30
            and len(s["words"]) == 1
            and not re.match(r"^[嗯哦啊哎诶唉好对是行]", s["text"])
        ):
            right = out[i + 1] if i + 1 < len(out) else None
            if (
                right
                and len(right["words"]) > 1
                and right["start"] - s["end"] <= 0.081
                and s["text"][-1:].isalnum()
            ):
                right.update(
                    start=s["start"],
                    text=s["text"] + right["text"],
                    words=[dict(s["words"][0], speaker=right["speaker"])] + right["words"],
                )
                continue
            if (
                result
                and len(result[-1]["words"]) > 1
                and s["start"] - result[-1]["end"] <= 0.081
                and result[-1]["text"][-1:].isalnum()
            ):
                left = result[-1]
                left.update(
                    end=s["end"],
                    text=left["text"] + s["text"],
                    words=left["words"] + [dict(s["words"][0], speaker=left["speaker"])],
                )
                continue
        result.append(s)
    return result


def verify(out, post, past, verified, rows, threshold=0.89):
    """Require activity confidence and agreement from independent voiceprint votes."""
    active = post.argmax(1)
    purity = 2 * post.max(1) - post.sum(1)
    valid = (past >= 0) & (purity > 0.45)
    table = np.zeros((post.shape[1], max(int(past.max()) + 1, 1)))
    np.add.at(table, (active[valid], past[valid]), 1)
    share = table / np.maximum(1, table.sum(0))
    reverse = table / np.maximum(1, table.sum(1)[:, None])
    by_id = {e["k"]: e for e in rows}
    for s in out:
        k = int(s["speaker"][8:])
        name = s["speaker_label"]
        if name == f"Speaker {k}":
            continue
        e = by_id[k]
        a = max(0, round(s["start"] * 100))
        if a >= len(post):
            s["speaker_label"] = f"Speaker {k}"
            continue
        b = min(len(post), max(a + 1, round(s["end"] * 100)))
        source = past[a:b]
        match = np.array([verified.get(i) == name for i in range(table.shape[1])])
        compatible = match | (
            np.array([i not in verified for i in range(len(match))])
            & (share[k] >= 0.75)
            & (reverse[k] >= 0.15)
        )
        support = ((source >= 0) & compatible[source]).mean()
        clean = ((active[a:b] == k) & (purity[a:b] > 0.35)).mean()
        confidence = post[a:b, k].mean() - 0.5 * (1 - e["ratio"])
        if np.min(2 * post[a:b, k] - post[a:b].sum(1)) < -0.4:
            s["speaker_label"] = f"Speaker {k}"
            continue
        if b - a < 90 and post[a:b, k].mean() >= 0.82 and e["ratio"] == 1:
            continue
        if (
            support < 0.65
            or clean < 0.5
            or confidence < threshold
            or (b - a < 120 and (support < 0.9 or clean < 0.8))
        ):
            s["speaker_label"] = f"Speaker {k}"


def join_continuations(out, post, *, max_pause=1.8):
    """Repair short tails across a pause only when the owner is unchanged."""
    merged = []

    def small(s):
        return sum(x.isalnum() for x in s["text"]) <= 2

    for s in out:
        if (
            merged
            and s["speaker"] == merged[-1]["speaker"]
            and s["speaker_label"] == merged[-1]["speaker_label"]
        ):
            last = merged[-1]
            gap = s["start"] - last["end"]
            if gap <= max_pause and s["end"] - last["start"] <= 22 and (small(s) or small(last)):
                zone = post[round(last["end"] * 100) : round(s["start"] * 100)]
                k = int(last["speaker"][8:])
                if ((zone.argmax(1) != k) & (zone.max(1) > 0.55)).sum() < 10:
                    last.update(
                        end=s["end"],
                        text=last["text"] + s["text"],
                        words=last["words"] + s["words"],
                    )
                    continue
        merged.append(s.copy())
    return merged


def review(chunks, post, rows, past, verified):
    if len(past) != len(post):
        raise ValueError("Activity and verification timelines differ")
    out, turns = proposal(chunks, post, rows)
    out = join_continuations(out, post)
    verify(out, post, past, verified, rows)
    return out, turns
