"""Meeting-local recovery on the frozen R14 word stream. No enrollment updates."""

from collections import Counter, defaultdict
import numpy as np
from scripts.speaker_round14 import prior_name
from asr.meeting_rules import unit


def restore(lines, post, base, rows, verified, meta, vectors, past):
    """Input lines are the aligned, gallery-independent word owners from R14.

    All timing windows below use centiseconds. Gallery IDs are opaque, as in the
    R11 offline evaluator. Only the display label may change.
    """
    if len(post) != len(past) or len(meta) != len(vectors):
        raise ValueError("Inconsistent activity or embedding timeline")
    by = {e["k"]: e for e in rows}
    anchors = defaultdict(Counter)
    volume = Counter()
    old = iter(prior_name(s) for s in base for w in s["words"])
    info = []
    margin = 2 * post - post.sum(1)[:, None]
    for line in lines:
        k = int(line["speaker"][8:])
        a, b = round(line["start"] * 100), round(line["end"] * 100)
        purity = float(margin[a:b, k].mean()) if b > a else 0
        labels = Counter(next(old) for w in line["words"])
        labels.pop("", None)
        if purity > 0.55 and len(labels) == 1 and b - a >= 80:
            anchors[k].update(labels)
        volume[k] += sum(c.isalnum() for c in line["text"])
        info.append((line, k, a, b, purity, labels))
    # Build each temporary reference once. Newly recovered names never vote.
    channels = {}
    for k, e in by.items():
        name = e["s"]
        others = [r for r in rows if r["s"] == name and r["k"] != k]
        if any(r["score"].mean() >= e["score"].mean() - 0.05 and r["ratio"] > 0.6 for r in others):
            continue
        if e["score"].min() <= 0.42 or e["gap"].min() <= 0.08 or e["ratio"] < 0.8 or e["votes"] < 2:
            continue
        mask = (meta[:, 2] == k) & (meta[:, 3] > 0)
        use = (
            mask & (meta[:, 3] >= 2) & (meta[:, 5] < 0.2) & e["hits"] & (e["margin"].min(1) > 0.08)
        )
        match = None
        if use.sum() >= 2:
            center = unit(vectors[use].mean(0))
            match = np.einsum("imd,md->im", vectors, center).mean(1)
        channels[k] = (
            e["hits"][mask].mean(),
            meta[mask, 5].mean(),
            max([r["votes"] for r in others] or [0]),
            match,
        )
    result = []
    for line, k, a, b, purity, labels in info:
        out = dict(line, speaker_label=f"Speaker {k}")
        result.append(out)
        if k not in channels or b <= a:
            continue
        e = by[k]
        name = e["s"]
        if set(labels) - {name}:
            continue
        hit, crowd, duplicate, similarity = channels[k]
        idx = np.array([round(50 * (w["start"] + w["end"])) for w in line["words"]])
        confidence = margin[(idx[:, None] + [-10, 0, 10]).clip(0, len(post) - 1), k].mean(1)
        conf = confidence.min()
        contested_fraction = np.mean(margin[a:b, k] < 0)
        owner = past[a:b]
        old_ids = Counter(owner[owner >= 0])
        agree = max(old_ids.values(), default=0) / (b - a)
        match = any(verified.get(t) == name for t in old_ids)
        span = (meta[:, 2] == k) & (meta[:, 0] < b) & (meta[:, 1] > a)
        local = e["local"][span].min() if span.any() else -1
        prior = labels[name] / len(line["words"])
        gap = e["gap"].min()
        short = volume[k] < 800
        duration = b - a
        # Existing names and first-time matches need different corroboration.
        anchored = bool(anchors[k][name])
        unique = duplicate < e["votes"]
        unanimous = e["ratio"] == 1
        consistent = unanimous and hit > 0.9
        clear = purity > 0.7 and conf > 0.25 and duration < 300
        unanimous_short_track = (
            unanimous
            and e["score"].min() > 0.5
            and gap > 0.15
            and e["votes"] >= 3
            and crowd < 0.3
            and volume[k] < 500
            and purity > 0.35
        )
        if anchored:
            if (
                e["ratio"] < 0.95
                and e["votes"] < 13
                and not (gap > 0.2 and e["score"].min() > 0.6 and crowd > 0.15)
            ):
                continue
            clean = consistent and gap > 0.3
            broad = (clean or short or crowd < 0.12) and (
                prior or name in verified.values() or crowd < 0.1
            )
            accept = (
                (broad and (purity > 0.1 or prior))
                or (prior and purity > 0.55 and conf > 0.5)
                or clear
            )
            if contested_fraction >= 0.3 and duration >= 130:
                accept = False
            if (prior > 0.9 and post[a:b, k].mean() > 0.91 and agree > 0.9) or (
                duration < 120 and purity > 0.4
            ):
                accept = True
            if not prior and gap < 0.3 and not match:
                continue
        else:
            if e["score"].mean() < 0.5 or gap <= 0.15:
                continue
            accept = (
                unique
                and crowd <= 0.3
                and (
                    (purity > 0.8 and conf > 0.5 and duration < 250)
                    or (short and purity > 0.5)
                    or (
                        hit > 0.8
                        and crowd < 0.25
                        and purity > 0.66
                        and conf > 0.2
                        and duration < 450
                    )
                )
            )
            if duration > 150 and not match and confidence.max() < 0.85:
                accept = False
        if not prior:
            if (
                contested_fraction > 0.05
                or (not match and agree < 0.85)
                or (
                    local < 0.45
                    and crowd > 0.12
                    and not (anchored and duration < 120 and purity > 0.4)
                )
            ):
                accept = False
            if similarity is not None and span.any() and similarity[span].min() < 0.55:
                accept = False
        if (
            not anchored
            and hit > 0.9
            and purity > 0.82
            and e["score"].min() > 0.6
            and local > 0.55
            and contested_fraction < 0.05
            and crowd < 0.3
            and (similarity is None or not span.any() or similarity[span].min() >= 0.55)
        ):
            accept = True
        accept = accept or unanimous_short_track
        if (
            not anchored
            and consistent
            and local > 0.6
            and gap > 0.3
            and duration > 150
            and contested_fraction < 0.05
            and crowd < 0.2
        ):
            accept = True
        if not prior and not unique and duration > 130 and local < 0.65:
            accept = False
        if not anchored:
            if unique and (
                (consistent and local > 0.5 and purity > 0.7)
                or (crowd < 0.3 and hit > 0.8 and purity > 0.62 and local > 0.5)
            ):
                accept = True
            if (
                not unique
                and unanimous
                and purity > 0.85
                and local > 0.6
                and confidence.max() > 0.95
            ):
                accept = True
        if (
            not prior
            and not match
            and ((duration > 180 and conf < 0.2) or (duration > 150 and agree < 0.98))
        ):
            accept = False
        if not anchored and unique and crowd < 0.3 and conf > 0.4:
            if local > 0.55 or (hit > 0.85 and duration < 300 and conf > 0.5):
                accept = True
        if not prior and duration > 150 and not match and confidence.max() < 0.8 and not anchored:
            accept = False
        # A short interjection in a busy channel needs local evidence, even with a trusted name.
        if not prior and anchored and duration < 120 and local < 0.45 and crowd > 0.2:
            accept = False
        if accept:
            out["speaker_label"] = name
    return paragraphs(result)


def paragraphs(lines):
    """One display paragraph for contiguous statements, never bridge a pause or a turn."""
    result = []
    for line in lines:
        prev = result[-1] if result else None
        if (
            prev
            and (prev["speaker"], prev["speaker_label"]) == (line["speaker"], line["speaker_label"])
            and prev["end"] == line["start"]
            and line["end"] - prev["start"] <= 18
            and not prev["text"].rstrip().endswith(("！", "？", "!", "?"))
        ):
            prev.update(
                words=prev["words"] + line["words"],
                end=line["end"],
                text=prev["text"] + line["text"],
            )
        else:
            result.append(line.copy())
    return result
