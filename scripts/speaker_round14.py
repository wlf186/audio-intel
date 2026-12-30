"""Offline R14. Keep anonymous boundaries independent of the gallery."""

import numpy as np

from scripts.speaker_round12 import identities, render_owners
from scripts.speaker_round13 import boundaries, join_continuations, repair_edges, verify


def sentences(chunks, post, rows, pause=0.15):
    """Keep a complete short answer if both sides allow a break and one is distinct."""
    chunks = [c for c in chunks if c["text"] or c["words"]]
    words = [w for c in chunks for w in c["words"]]
    owner, turns = boundaries(words, post)
    out = render_owners(chunks, words, owner, identities(rows), sentence_span=0, clause_pause=pause)
    lines = repair_edges(out, post)
    groups = [[]]
    diff = 2 * post - post.sum(1)[:, None]
    for i, s in enumerate(lines):
        stop = ("。", "！", "？", "!", "?")
        left = lines[i - 1] if i else None
        right = lines[i + 1] if i + 1 < len(lines) else None
        left_gap = s["start"] - left["end"] if left and left["speaker"] == s["speaker"] else np.inf
        right_gap = (
            right["start"] - s["end"] if right and right["speaker"] == s["speaker"] else np.inf
        )
        k = int(s["speaker"][8:])
        a, b = round(s["start"] * 100), round(s["end"] * 100)
        zone = diff[a : max(a + 1, b), k]
        if (
            len(s["words"]) <= 2
            and s["text"].rstrip().endswith(stop)
            and (np.isinf(left_gap) or left["text"].rstrip().endswith(stop))
            and min(left_gap, right_gap) >= 0.26
            and max(left_gap, right_gap) >= 1.8
            and len(zone)
            and zone.mean() >= 0.63
        ):
            groups.append([s])
            groups.append([])
        else:
            groups[-1].append(s)
    return [s for g in groups for s in join_continuations(g, post, max_pause=2.4)], turns


def prior_name(s):
    """Replay uses stored person IDs. Lab R11 labels are already IDs."""
    if s.get("voiceprint_match"):
        return s["voiceprint_match"]["person_id"]
    label = s["speaker_label"]
    return "" if label == s["speaker"].replace("_", " ") else label


def supported(s, post, margin, votes, prior, confirmed):
    k = int(s["speaker"][8:])
    a = max(0, round(100 * s["start"]))
    b = min(len(post), max(a + 1, round(100 * s["end"])))
    if a >= b:
        return False
    local = margin[a:b, k]
    if sum(t.isalnum() for t in s["text"]) <= 2:
        # A brief release can have a clear peak even when adjacent speech overlaps.
        return local.mean() >= 0.60 or (local.mean() >= 0.40 and local.max() >= 0.65)
    name = s["speaker_label"]
    if (votes["votes"] < 13 and votes["ratio"] < 1) or any(x and x != name for x in prior):
        return False
    # All words must retain local evidence across small time shifts.
    mid = np.array([round(50 * (w["start"] + w["end"])) for w in s["words"]]).clip(0, len(post) - 1)
    offsets = mid[:, None] + np.array([-16, -8, 0, 8, 16])
    stable = margin[offsets.clip(0, len(post) - 1), k].mean(1)
    if stable.min() <= 0.04:
        return False
    return (
        confirmed
        or prior.count(name) >= 0.92 * len(prior)
        or (post[a:b, k].mean() >= 0.93 and (local > 0.35).mean() >= 0.65)
    )


def review(chunks, post, rows, past, verified, base, pause=0.15):
    """Use only R11 machine output for the same word stream and selected gallery."""
    if len(post) != len(past):
        raise ValueError("Inconsistent timelines")
    out, turns = sentences(chunks, post, rows, pause)
    clean = [s.copy() for s in out]
    verify(clean, post, past, verified, rows)
    by_id = {e["k"]: e for e in rows}
    margin = 2 * post - post.sum(1)[:, None]
    old = iter((w, prior_name(s)) for s in base for w in s["words"])
    for s, c in zip(out, clean, strict=True):
        prior = []
        for w in s["words"]:
            original, label = next(old, (None, None))
            if original is None or any(original[key] != w[key] for key in ("start", "end", "text")):
                raise ValueError("R11 word alignment mismatch")
            prior.append(label)
        k = int(s["speaker"][8:])
        if s["speaker_label"] == f"Speaker {k}":
            continue
        if not supported(
            s, post, margin, by_id[k], prior, c["speaker_label"] == s["speaker_label"]
        ):
            s["speaker_label"] = f"Speaker {k}"
    if next(old, None) is not None:
        raise ValueError("Unexpected R11 words")
    return out, turns
