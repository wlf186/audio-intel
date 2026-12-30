"""Offline, word-aligned R11 preservation on the R14 anonymous timeline."""

import numpy as np

from asr.pipeline import _aligned_word_offsets
from scripts.speaker_round14 import prior_name, review as r14


def compact(lines, post):
    result = []
    for line in lines:
        if result:
            prev = result[-1]
            gap = line["start"] - prev["end"]
            span = line["end"] - prev["start"]
            if (
                line["speaker"] == prev["speaker"]
                and line["speaker_label"] == prev["speaker_label"]
                and gap <= 0.4
                and span <= 18
                and not prev["text"].rstrip().endswith(("。", "！", "？", "!", "?"))
            ):
                k = int(line["speaker"][8:])
                pause = post[round(prev["end"] * 100) : round(line["start"] * 100)]
                if not np.any((pause.argmax(1) != k) & (pause.max(1) > 0.55)):
                    prev.update(
                        text=prev["text"] + line["text"],
                        end=line["end"],
                        words=prev["words"] + line["words"],
                    )
                    continue
        result.append(line.copy())
    return result


def trusted_portions(line, labels):
    """Keep complete R11 spans, never promote their neighbours by default."""
    words = line["words"]
    offsets = _aligned_word_offsets(line["text"], words)
    if offsets is None:
        yield line
        return
    keys = [name if long else "" for name, long in labels]
    cuts = [0] + [j for j in range(1, len(keys)) if keys[j] != keys[j - 1]] + [len(keys)]
    for a, b in zip(cuts, cuts[1:]):
        if b - a < 3:
            keys[a:b] = [""] * (b - a)
    cuts = [0] + [j for j in range(1, len(keys)) if keys[j] != keys[j - 1]] + [len(keys)]
    if any(b - a < 3 for a, b in zip(cuts, cuts[1:])):
        yield line
        return
    for a, b in zip(cuts, cuts[1:]):
        left = offsets[a] if a else 0
        right = offsets[b] if b < len(words) else len(line["text"])
        yield dict(
            line,
            words=words[a:b],
            text=line["text"][left:right],
            start=words[a]["start"],
            end=words[b - 1]["end"],
            speaker_label=keys[a] or line["speaker_label"],
        )


def preserve(lines, post, base, rows, verified):
    prior = iter((prior_name(s), len(s["words"]) > 2) for s in base for w in s["words"])
    registered = {prior_name(s) for s in base if prior_name(s)}
    by = {e["k"]: e for e in rows}
    output = []
    for line in lines:
        labels = [next(prior) for w in line["words"]]
        k = int(line["speaker"][8:])
        e = by.get(k)
        blank = f"Speaker {k}"
        name = line["speaker_label"]
        if name != blank and name not in registered:
            competitor = any(
                r["s"] == name and r["k"] != k and r["votes"] >= e["votes"] for r in rows
            )
            if not verified or competitor or e["votes"] < 10:
                name = blank
        if e and e["votes"] < 13 and e["ratio"] < 1:
            output.append(dict(line, speaker_label=blank))
            continue
        names = {n for n, long in labels if long and n}
        if names and names != {name}:
            name = blank
        if name != blank or not names:
            output.append(dict(line, speaker_label=name))
            continue
        a, b = round(line["start"] * 100), round(line["end"] * 100)
        x = post[a:b]
        if len(names) == 1 and len(x):
            original = next(iter(names))
            covered = sum(n == original for n, _ in labels)
            margin = 2 * x[:, k] - x.sum(1)
            if covered == len(labels) or (
                covered >= 0.6 * len(labels)
                and margin.mean() > 0.6
                and margin.min() > -0.25
                and all(not n or n == original for n, _ in labels)
            ):
                output.append(dict(line, speaker_label=original))
                continue
        output.extend(trusted_portions(dict(line, speaker_label=blank), labels))
    return compact(output, post)


def review(chunks, post, rows, past, verified, base):
    out, turns = r14(chunks, post, rows, past, verified, base)
    return preserve(out, post, base, rows, verified), turns
