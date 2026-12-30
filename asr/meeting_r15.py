"""R15 meeting postprocessing. Decode word ownership before assigning identities."""

from collections import Counter, defaultdict
import re

import numpy as np
from scipy.ndimage import uniform_filter1d

from audio_intel.asr_speakers import speaker_label
from .meeting_rules import unit
from .pipeline import _aligned_word_offsets


def render_owners(chunks, words, owners, *, clause_pause):
    parts = []
    offset = 0
    blocked = set()

    for c in chunks:
        ws = c["words"]
        offsets = _aligned_word_offsets(c["text"], ws)
        if not ws:
            raise ValueError("Incomplete alignment")
        keys = owners[offset : offset + len(ws)]
        if offsets is None:
            # Preserve the entire chunk when punctuation cannot be mapped to a word.
            blocked.add(offset)
            parts.append(
                (int(Counter(keys).most_common(1)[0][0]), offset, offset + len(ws), c["text"])
            )
            offset += len(ws)
            continue
        edges = [0]
        for i in range(1, len(ws)):
            gap = ws[i]["start"] - ws[i - 1]["end"]
            span = ws[i]["start"] - ws[edges[-1]]["start"]
            tail = c["text"][offsets[i - 1] : offsets[i]].rstrip()
            if (
                keys[i] != keys[i - 1]
                or gap > 0.8
                or span >= 18
                or (re.search("[。！？!?]$", tail))
                or (span >= 12 and tail.endswith("，"))
                or (gap > clause_pause and tail.endswith("，"))
            ):
                edges.append(i)
        edges.append(len(ws))
        for i, j in zip(edges, edges[1:]):
            left = offsets[i] if i else 0
            right = offsets[j] if j < len(ws) else len(c["text"])
            parts.append((int(keys[i]), offset + i, offset + j, c["text"][left:right]))
        offset += len(ws)
    blocks = []
    for k, i, j, text in parts:
        if (
            blocks
            and i not in blocked
            and blocks[-1][1] not in blocked
            and blocks[-1][0] == k
            and words[i]["start"] - words[i - 1]["end"] <= clause_pause
            and words[j - 1]["end"] - words[blocks[-1][1]]["start"] <= 18
            and not re.search("[。！？!?]$", blocks[-1][3].rstrip())
        ):
            _, i, _, prefix = blocks.pop()
            text = prefix + text
        blocks.append((k, i, j, text))
    result = []
    for k, i, j, text in blocks:
        speaker = f"Speaker_{k}"
        result.append(
            dict(
                start=words[i]["start"],
                end=words[j - 1]["end"],
                speaker=speaker,
                speaker_label=f"Speaker {k}",
                text=text,
                words=[dict(w, speaker=speaker) for w in words[i:j]],
            )
        )
    return result


def boundaries(words, post, penalty=0.05, pause=10, factor=0.05, power=0.5):
    """Speech evidence over each word, with reduced transition costs at competing peaks."""
    if not len(post) or not np.isfinite(post).all():
        raise ValueError("Missing or invalid activity")
    p = uniform_filter1d(post, 11, axis=0)
    if not words:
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
    return owner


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


def _aligned_chunks(chunks):
    """The aligner skips blank ASR chunks. Preserve any whitespace without adding votes."""
    aligned = []
    spaces = []
    for chunk in chunks:
        if not chunk.get("words"):
            if chunk["text"].strip():
                raise ValueError("Incomplete alignment")
            if chunk["text"]:
                spaces.append(chunk["text"])
            continue
        if spaces:
            chunk = dict(chunk, text="".join(spaces) + chunk["text"])
            spaces.clear()
        aligned.append(chunk)
    if spaces and aligned:
        aligned[-1] = dict(aligned[-1], text=aligned[-1]["text"] + "".join(spaces))
    return aligned


def sentences(chunks, post, pause=0.15):
    """Keep a complete short answer if both sides allow a break and one is distinct."""
    chunks = _aligned_chunks(chunks)
    words = [w for c in chunks for w in c["words"]]
    owner = boundaries(words, post)
    out = render_owners(chunks, words, owner, clause_pause=pause)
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
    return [s for g in groups for s in join_continuations(g, post, max_pause=2.4)]


def prior_name(s):
    if s.get("voiceprint_match"):
        return s["voiceprint_match"]["person_id"]
    return ""


def restore(lines, post, base, rows, verified, meta, vectors, past):
    """Input lines are the aligned, gallery-independent word owners from R14.

    All timing windows below use centiseconds. Gallery IDs are opaque, as in the
    R11 offline evaluator. Use person IDs until all boundaries are final.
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


def refine(chunks, base, post, past, verified, details, evidence):
    """Build a fresh result, keeping the original R11 rows available for rollback."""
    lines = sentences(chunks, post)
    if evidence is None:
        lines = paragraphs(lines)
    else:
        rows, meta, probes = evidence
        lines = restore(lines, post, base, rows, verified, meta, probes, past)
    if not lines or "".join(s["text"] for s in lines) != "".join(c["text"] for c in chunks):
        raise ValueError("Meeting text mismatch")

    def stream(segments):
        return ((w["text"], w["start"], w["end"]) for s in segments for w in s["words"])

    if any(a != b for a, b in zip(stream(base), stream(lines), strict=True)):
        raise ValueError("Meeting word mismatch")
    for i, line in enumerate(lines):
        line["id"] = i
        who = line["speaker_label"]
        if who != line["speaker"].replace("_", " "):
            match = details[who]
            line.update(
                voiceprint_match=match,
                speaker_label=speaker_label(match["name"], match.get("note")),
            )
    return lines
