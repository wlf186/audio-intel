"""Offline R12. Determine anonymous word ownership before consulting the gallery."""
from collections import Counter
import re

import numpy as np
from scipy.ndimage import uniform_filter1d

from asr import meeting_rules as rules
from asr.pipeline import _aligned_word_offsets


def identities(rows):
    # Independent disjoint turns vote once each, never count the diagnostic tiles.
    eligible = [e for e in rows if rules.accept(e, .42, .10, .7)
                and e["votes"] >= 4 and e["score"].mean() >= .50
                and e["gap"].mean() >= .15]
    return {e["k"]: e["s"] for e in eligible
            if all(r["s"] != e["s"] or r is e or
                   e["score"].mean() > r["score"].mean() + .05 for r in eligible)}


def activity(post):
    p = uniform_filter1d(post, 11, axis=0)
    turns = rules.runs(np.where(p.max(1) > .35, p.argmax(1), -1))
    # Keep independently active short speakers even without a long utterance.
    strong = set()
    for a, b, k in turns:
        if b-a >= 150 or (b-a >= 40 and p[a:b, k].mean() > .85
                           and (p[a:b].sum(1)-p[a:b, k]).mean() < .1):
            strong.add(k)
    return p, turns, strong


def decode(words, p, strong, penalty, protect):
    """Maximum score path. Silence lowers switch costs."""
    a = np.clip([round(w["start"]*100) for w in words], 0, len(p)-1)
    b = np.maximum(a+1, np.minimum(len(p), [round(w["end"]*100) for w in words]))
    integral = np.vstack([np.zeros(p.shape[1]), p.cumsum(axis=0, dtype=float)])
    score = (integral[b]-integral[a]) / (b-a)[:, None]
    context = (integral[np.minimum(len(p), b+25)]-integral[np.maximum(0, a-25)])
    context /= (b-a+50)[:, None]
    emission = (.8*score+.2*context) * np.minimum(1.5, (b-a)[:, None]/25)
    if strong:
        # A fleeting extra channel may compete only when existing tracks are weak.
        known = sorted(strong)
        weak = sorted(set(range(p.shape[1]))-strong)
        mask = np.maximum(score[:, known], context[:, known]).max(1) >= .12
        emission[np.ix_(mask, weak)] = -1.
    emission[:, p.max(0) < .35] = -1.
    gap = np.maximum(0, a[1:]-b[:-1])
    cost = penalty*np.maximum(0, 1-gap/45)
    # Resist erasing an independently active interruption even between two
    # utterances from the same person.
    best_two = np.partition(np.column_stack([score, np.zeros(len(words))]), -2, axis=1)[:, -2:]
    clear = (best_two[:, 1]-best_two[:, 0] > .65) & (b-a >= 16)
    cost[clear[:-1] | clear[1:]] *= protect
    value = emission[0].copy()
    links = np.empty_like(emission, dtype=np.int32)
    choices = np.arange(p.shape[1])
    for i, change in enumerate(cost, 1):
        best = value.argmax()
        switch = value[best]-change
        links[i] = np.where(value >= switch, choices, best)
        value = emission[i]+np.maximum(value, switch)
    owners = np.empty(len(words), dtype=int)
    owners[-1] = value.argmax()
    for i in range(len(words)-1, 0, -1):
        owners[i-1] = links[i, owners[i]]
    return owners, score


def segment(chunks, post, rows, penalty=.6, protect=1.):
    chunks = [c for c in chunks if c["text"] or c["words"]]
    words = [w for c in chunks for w in c["words"]]
    if not words:
        raise ValueError("Requires aligned words")
    p, turns, strong = activity(post)
    if not turns:
        raise ValueError("No active speaker")
    owners, _ = decode(words, p, strong, penalty, protect)
    return render_owners(chunks, words, owners, identities(rows)), turns


def render_owners(chunks, words, owners, names, *, sentence_span=6, clause_pause=None):
    parts = []
    offset = 0
    blocked = set()
    for c in chunks:
        ws = c["words"]
        offsets = _aligned_word_offsets(c["text"], ws)
        if not ws:
            raise ValueError("Incomplete alignment")
        keys = owners[offset:offset+len(ws)]
        if offsets is None:
            blocked.add(offset)
            parts.append((Counter(keys).most_common(1)[0][0], offset, offset+len(ws), c["text"]))
            offset += len(ws)
            continue
        edges = [0]
        for i in range(1, len(ws)):
            gap = ws[i]["start"]-ws[i-1]["end"]
            span = ws[i]["start"]-ws[edges[-1]]["start"]
            tail = c["text"][offsets[i-1]:offsets[i]].rstrip()
            if (keys[i] != keys[i-1] or gap > .8 or span >= 18
                    or (span >= sentence_span and re.search("[。！？!?]$", tail))
                    or (span >= 12 and tail.endswith("，"))
                    or (clause_pause is not None and gap > clause_pause and tail.endswith("，"))):
                edges.append(i)
        edges.append(len(ws))
        for i, j in zip(edges, edges[1:]):
            left = offsets[i] if i else 0
            right = offsets[j] if j < len(ws) else len(c["text"])
            parts.append((int(keys[i]), offset+i, offset+j, c["text"][left:right]))
        offset += len(ws)
    blocks = []
    for k, i, j, text in parts:
        if (blocks and i not in blocked and blocks[-1][1] not in blocked and blocks[-1][0] == k
                and words[i]["start"]-words[i-1]["end"] <= (.4 if clause_pause is None else clause_pause)
                and words[j-1]["end"]-words[blocks[-1][1]]["start"] <= 18
                and not re.search("[。！？!?]$", blocks[-1][3].rstrip())):
            _, i, _, prefix = blocks.pop()
            text = prefix+text
        blocks.append((k, i, j, text))
    result = []
    for k, i, j, text in blocks:
        who = "" if i in blocked else names.get(k, "")
        speaker = f"Speaker_{k}"
        result.append(dict(start=words[i]["start"], end=words[j-1]["end"],
                           speaker=speaker, speaker_label=who or f"Speaker {k}",
                           text=text, words=[dict(w, speaker=speaker) for w in words[i:j]]))
    return result


def confirm(segments, post, past, verified, level=.65, edge=0., guard=0.):
    """Gate the name of a complete turn using independent CAM++ windows."""
    active = post.argmax(1)
    purity = 2*post.max(1)-post.sum(1)
    # Align the two anonymous timelines before checking identities.
    table = np.zeros((post.shape[1], max(1, int(past.max())+1)))
    valid = (past >= 0) & (purity >= .45)
    np.add.at(table, (active[valid], past[valid]), 1)
    column = table / np.maximum(1, table.sum(0))
    row = table / np.maximum(1, table.sum(1)[:,None])
    for seg in segments:
        who = seg["speaker_label"]
        k = int(seg["speaker"][8:])
        if who == f"Speaker {k}":
            continue
        a = round(seg["start"]*100)
        b = min(len(post), max(a+1, round(seg["end"]*100)))
        if a >= b:
            seg["speaker_label"] = f"Speaker {k}"
            continue
        short = b-a < 120
        source = past[a:b]
        good = np.array([verified.get(j) == who or
                         (j not in verified and column[k,j] >= .75 and row[k,j] >= .15)
                         for j in range(table.shape[1])])
        support = ((source >= 0) & good[source]).mean()
        clear = ((active[a:b] == k) & (purity[a:b] > .35)).mean()
        # An average over a long turn can conceal a short second speaker.
        mixed = np.count_nonzero((active[a:b] != k) & (purity[a:b] >= .45))
        uncertain = edge and (mixed >= edge or (short and clear < .96))
        if guard:
            radius = int(guard*100)
            lo, hi = max(0,a-radius), min(len(post),b+radius)
            # Reject an identity near a competing voice. Preserve the actual
            # words and anonymous owner, even on a one-character interruption.
            conflict = ((active[lo:hi] != k) & (purity[lo:hi] >= .35))
            uncertain |= conflict.sum() >= 5
            uncertain |= short and (source < 0).any()
        if (uncertain or support < level or clear < (.8 if short else .5)
                or (short and support < .9)):
            seg["speaker_label"] = f"Speaker {k}"


def corroborate(segments, meta, rows, post, mode):
    """Local evidence for a turn. Tiles can veto drift but cannot elect a speaker."""
    by_channel = {r["k"]: r for r in rows}
    for seg in segments:
        k = int(seg["speaker"][8:])
        name = seg["speaker_label"]
        if k not in by_channel or name != by_channel[k]["s"]:
            continue
        candidate = by_channel[k]
        a = round(seg["start"]*100)
        b = max(a+1, round(seg["end"]*100))
        shared = np.minimum(b,meta[:,1])-np.maximum(a,meta[:,0])
        valid = (meta[:,2]==k) & (shared>0)
        tiles = valid & (meta[:,3]==0)
        if tiles.any():
            valid = tiles
        hits = candidate["hits"][valid]
        support = hits.size and np.average(hits,weights=shared[valid]) >= .6
        # Treat very short speech as a contextual decision. Do not extract a
        # voiceprint from it or feed an inferred name into another decision.
        small = b-a < 120
        zone = post[max(a-15,0):b+15]
        clean = len(zone) and (2*zone[:,k]-zone.sum(1)).mean() > .65
        if mode in {"stable", "selective"}:
            # Check continuous activity within individual words. A brief silent
            # gap has less weight than evidence of a second voice.
            region = post[a:b]
            rival = np.delete(region, k, axis=1).max(1, initial=0.)
            clean_core = (len(region) and np.mean(region[:, k] > .65) > .75
                          and (rival > .5).sum() < 12)
            strong = candidate["ratio"] >= .9 and candidate["gap"].min() >= .2
            keep = clean_core and (support or strong)
            if mode == "selective":
                keep = keep and (not small or clean) and candidate["ratio"] >= .8
        elif mode == "local":
            keep = support or (small and clean and candidate["ratio"] >= .85)
        elif mode == "core":
            keep = support and clean
        else:
            keep = support or (clean and candidate["ratio"] >= .9)
        if not keep:
            seg["speaker_label"] = f"Speaker {k}"
