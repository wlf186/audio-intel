"""Frozen local meeting decision rules. No references or transcripts used for scoring identities."""

from collections import Counter
import numpy as np


def frames(turns, n):
    labels = np.full(n, -1, dtype=int)
    for a, b, k in turns:
        labels[round(a * 100) : round(b * 100)] = k
    return labels


def runs(labels):
    edges = np.r_[0, 1 + np.flatnonzero(np.diff(labels)), len(labels)]
    return [
        (int(a), int(b), int(labels[a]))
        for a, b in zip(edges, edges[1:])
        if b > a and labels[a] >= 0
    ]


def protected(old, new, names, agreed):
    length = round(max(t[1] for t in old + new) * 100) + 1
    a, b = (frames(t, length) for t in (old, new))
    if not names:
        return new, {}
    # Strong independent corroboration permits trimming contaminated edges.
    out = b.copy()
    assigned = {}
    offset = int(b.max()) + 1
    for k, name in names.items():
        mask = a == k
        target = next((u for u, s in agreed.items() if s == name), None)
        if length >= 30000 and target is not None:
            overlap = (b == target) & mask
            ratio = overlap.sum() / max(1, mask.sum())
            purity = overlap.sum() / max(1, (b == target).sum())
            if ratio > 0.55 and purity > 0.8:
                out[mask & (b < 0)] = target
                assigned[target] = name
                continue
        if target is not None and (b[mask] == target).mean() > 0.6:
            mask &= (b == target) | (b < 0)
        out[mask] = offset + k
        assigned[offset + k] = name
    return [[left / 100, h / 100, k] for left, h, k in runs(out)], assigned


def intersect(old, new, old_names, new_names):
    """Only emit an alias for time that already had the same alias under V2."""
    active = []
    cursor = 0
    for a, b, k in new:
        if k not in new_names:
            continue
        while cursor < len(old) and old[cursor][1] <= a:
            cursor += 1
        j = cursor
        while j < len(old) and old[j][0] < b:
            left, h, s = old[j]
            if old_names.get(s) == new_names[k] and max(a, left) < min(b, h):
                active.append([max(left, a), min(h, b), k])
            j += 1
    return active


def rms(x):
    return np.sqrt(np.mean(x.astype(float) ** 2) + 1e-20)


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-8)


def collect(refs, clips, x, post, turns, tiles=True):
    meta = []
    for a, b, k in turns:
        size = min(48000, int((b - a) * 16000 / 8000) * 8000)
        if size < 16000:
            continue
        lo = round(8000 * (a + b)) - size // 2
        clip = x[lo : lo + size]
        if len(clip) != size or rms(clip) < 1e-5:
            continue
        p = post[lo // 160 : (lo + size) // 160]
        meta.append(
            [
                round(a * 100),
                round(b * 100),
                k,
                size / 16000,
                p[:, k].mean(),
                (p.sum(1) - p[:, k]).mean(),
                rms(clip),
            ]
        )
        clips.append(clip)
        if tiles and b - a > 9:
            for left, right in tiles_for(a, b):
                lo = round(8000 * (left + right)) - 24000
                extra = x[lo : lo + 48000]
                if len(extra) == 48000:
                    # Zero marks diagnostics only, never an extra vote.
                    meta.append(
                        [round(100 * left), round(100 * right), k, 0, 0, 0, rms(extra)]
                    )
                    clips.append(extra)
    return dict(refs=refs, meta=meta), clips


def tiles_for(a, b):
    edges = np.linspace(a, b, 1 + int((b - a) // 3))
    return zip(edges[:-1], edges[1:])


def evidence(refs, v, meta, omit=None, method="plain"):
    names = sorted(set(refs) - {omit})
    if len(names) < 2:
        return []
    groups = [v[: len(refs)][refs == s] for s in names]
    gallery = unit(np.stack([g.mean(0) for g in groups]))
    probes = v[len(refs) :]
    if method == "center":
        background = gallery.mean(0) * 0.65
        gallery = unit(gallery - background)
        probes = unit(probes - background)
    scores = np.einsum("imd,jmd->imj", probes, gallery)
    out = []
    for k in np.unique(meta[:, 2]):
        idx = np.where((meta[:, 2] == k) & (meta[:, 3] >= 2) & (meta[:, 5] < 0.25))[0]
        if len(idx) < 2:
            continue
        quality = meta[idx, 4] - meta[idx, 5] + 0.18 * meta[idx, 3]
        idx = idx[np.argsort(-quality)[:16]]
        center = unit(probes[idx].mean(0))
        score = np.einsum("md,jmd->mj", center, gallery)
        j = int(score.mean(0).argmax())
        gap = score[:, j] - np.delete(score, j, axis=1).max(1)
        hits = (scores.argmax(2) == j).all(1) & (scores[:, :, j].min(1) >= 0.25)
        support = hits[idx].sum()
        ref = np.median((groups[j] * center).sum(2), 0)
        other = np.delete(gallery, j, axis=0)
        risk = (other * gallery[j]).sum(2).mean(1).max()
        out.append(
            dict(
                k=int(k),
                s=str(names[j]),
                score=score[:, j],
                gap=gap,
                hits=hits,
                votes=support,
                ratio=support / len(idx),
                ref=ref,
                risk=risk,
                local=scores[:, :, j],
                margin=scores[:, :, j] - np.delete(scores, j, axis=2).max(2),
            )
        )
    return out


def accept(e, t=0.45, g=0.10, r=0.5):
    return (
        e["score"].min() >= t
        and e["gap"].min() >= g
        and e["votes"] >= 2
        and e["ratio"] >= r
        and e["risk"] < 0.72
        and e["ref"].min() >= 0.30
    )


def select(rows, t=0.42, g=0.2):
    picks = {}
    for e in rows:
        if accept(e, t, 0.06) and e["gap"].mean() >= g:
            picks.setdefault(e["s"], []).append(e)
    out = {}
    for candidates in picks.values():
        ranked = sorted(candidates, key=lambda e: e["score"].mean(), reverse=True)
        if (
            len(ranked) > 1
            and ranked[0]["score"].mean() - ranked[1]["score"].mean() < 0.05
        ):
            continue
        e = ranked[0]
        out[e["k"]] = e
    return out


def predict(
    meta,
    rows,
    post,
    group,
    alias,
    bound,
    old,
    purity=0.65,
    cut=0.4,
    edge=5,
    keep=0.2,
    local=0.45,
    margin=0.12,
    limit=2500,
    quiet=0.45,
    reverse=0.55,
    witnesses=10,
    soft=0.10,
    floor=0.25,
    separation=0.05,
    **kwargs,
):
    picks = select(rows, **kwargs)
    out = alias.copy()
    p = post.max(1)
    other = post.sum(1) - p
    confidence = p - other
    out[confidence < keep] = ""
    for k, s in bound.items():
        if k not in picks and any(e["s"] == s and j in bound for j, e in picks.items()):
            out[group == k] = ""
    if not any(k in picks and picks[k]["s"] == s for k, s in bound.items()):
        return out
    level = np.quantile(meta[:, 6], soft)
    for k, e in picks.items():
        s = e["s"]
        if k in bound and bound[k] != s:
            continue
        if (
            s in bound.values()
            or e["score"].min() < 0.57
            or e["ratio"] < 0.7
            or e["votes"] < 4
        ):
            continue
        loud = np.median(meta[meta[:, 2] == k, 6]) > np.quantile(meta[:, 6], quiet)
        source = old[group == k]
        if not len(source):
            continue
        idx, count = Counter(source.tolist()).most_common(1)[0]
        if (
            idx < 0
            or count < purity * len(source)
            or (
                count < reverse * (old == idx).sum()
                and (count < 0.8 * len(source) or e["votes"] < witnesses)
            )
        ):
            continue
        mask = (
            (old == idx)
            & (group == k)
            & (post.argmax(1) == k)
            & (confidence >= cut)
            & (alias == "")
        )
        active = np.zeros(len(out), bool)
        for i in np.flatnonzero(meta[:, 2] == k):
            a, b = meta[i, :2].astype(int)
            if loud and meta[i, 6] > np.quantile(meta[:, 6], 0.25):
                continue
            weak = meta[i, 6] <= level
            if (
                not meta[i, 3]
                or e["local"][i].min() < (floor if weak else local)
                or e["margin"][i].mean() < (separation if weak else margin)
            ):
                continue
            if b - a > limit:
                tiles = (meta[:, 3] == 0) & (meta[:, 0] >= a) & (meta[:, 1] <= b)
                if tiles.sum() < 2 or np.median(meta[tiles, 6]) > np.quantile(
                    meta[:, 6], 0.25
                ):
                    continue
                if e["hits"][tiles].mean() < 0.7:
                    continue
            active[a + edge : b - edge] = True
        if (mask & active).sum() >= 600:
            out[mask & active] = s
    return out


def rank(refs, v, meta):
    rows = evidence(refs, v, meta, method="center")
    for e in rows:
        mask = (meta[:, 2] == e["k"]) & (meta[:, 3] >= 2) & (meta[:, 5] < 0.25)
        score = e["local"].min(1)
        gap = e["margin"].min(1)
        support = mask & e["hits"] & (gap > 0)
        quality = score + 0.3 * gap - 0.25 * meta[:, 5]
        idx = np.where(support)[0]
        idx = idx[np.argsort(-quality[idx])]
        e.update(
            idx=idx,
            quality=quality,
            strength=float(e["score"].min() + 0.2 * e["gap"].min()),
        )
    return sorted(rows, key=lambda e: -e["strength"])


def align(rows, meta, group, old):
    for e in rows:
        source = old[group == e["k"]]
        j, num = Counter(source.tolist()).most_common(1)[0]
        e["agreement"] = num / len(source) if j >= 0 else 0
        e["reverse"] = num / (old == j).sum() if j >= 0 else 0
        e["times"] = meta[:, 0] / len(old)
        e["length"] = np.log(np.maximum(1, (meta[:, 1] - meta[:, 0]) / 300))
        e["clean"] = meta[:, 4] - meta[:, 5]
        middle = meta[:, :2].mean(1).astype(int)
        total = np.r_[0, np.cumsum((old == j) & (group == e["k"]))]
        e["stable"] = (
            total[np.minimum(len(old), middle + 1500)]
            - total[np.maximum(0, middle - 1500)]
        ) / 3000
        e["energy"] = np.log(np.maximum(0.00001, meta[:, 6]))
    return rows


def primary(
    rows,
    t=0.7,
    g=0.12,
    local=0.4,
    count=5,
    votes=10,
    rev=0.55,
    spread=0.15,
    duration=0,
    clean=0,
    stable=1,
    energy=-0.2,
    agree=0,
    bonus=0.8,
):
    for e in sorted(rows, key=lambda x: -(x["strength"] + bonus * x["agreement"])):
        # A large, unanimous margin can compensate for attenuation.
        clear = e["ratio"] == 1 and e["gap"].min() >= 0.35 and e["score"].min() < t
        if (
            not accept(e, 0.58 if clear else t, g, 0.7)
            or e["votes"] < votes
            or e["reverse"] < (0.25 if clear else rev)
            or e["agreement"] < agree
        ):
            continue
        if any(
            other["s"] == e["s"] and other["strength"] > e["strength"] - 0.06
            for other in rows
            if other is not e
        ):
            continue
        idx = e["idx"]
        merit = (
            e["quality"]
            + duration * e["length"]
            + clean * e["clean"]
            + stable * e["stable"]
            + energy * e["energy"]
        )
        idx = idx[e["local"][idx].min(1) >= (0.25 if clear else local)]
        idx = idx[np.argsort(-merit[idx])[:count]]
        if len(idx) >= 4 and np.ptp(e["times"][idx]) >= (0.05 if clear else spread):
            return e, idx
    return None


def expose(choice, meta, group, confidence, wi, size, anon):
    if not choice:
        return None
    e, idx = choice
    visible = np.zeros(len(group), bool)
    for i in idx:
        a, b = meta[i, :2].astype(int)
        mid = (a + b) // 2
        half = int(meta[i, 3] * 50) - 8
        visible[mid - half : mid + half] = True
    visible &= (group == e["k"]) & (confidence >= 0.55)
    words = visible[wi] & (anon == e["k"])
    if visible.sum() < 600 or size[words].sum() < 20:
        return None
    return e["s"], visible, words


def witness(rows, fraction=0.875, **options):
    best = None
    for e in rows:
        if e["votes"] < 10 or not accept(e, 0.58, 0.35, 1):
            continue
        if any(
            y["s"] == e["s"] and y["strength"] > e["strength"] - 0.06
            for y in rows
            if y is not e
        ):
            continue
        idx = e["idx"]
        idx = idx[(e["local"][idx] / e["score"]).min(1) >= fraction]
        if len(idx) < 5:
            continue
        merit = e["quality"] + options.get("stable", 1) * e["stable"]
        idx = idx[np.argsort(-merit[idx])[:5]]
        if np.ptp(e["times"][idx]) < 0.05:
            continue
        if best is None or e["strength"] > best[0]["strength"]:
            best = e, idx
    return best if best is not None else primary(rows, **options)


def choose(rows, cap=0.5, floor=0.55, **options):
    # Prefer a clean, independently supported child of a merged parent.
    for e in sorted(rows, key=lambda row: -row["agreement"]):
        if not e["confirmed"] or e["agreement"] < 0.8 or e["reverse"] >= cap:
            continue
        if e["votes"] < 10 or not accept(e, 0.58, 0.35, 1):
            continue
        if any(
            y["s"] == e["s"] and y["strength"] > e["strength"] - 0.06
            for y in rows
            if y is not e
        ):
            continue
        idx = e["idx"]
        idx = idx[(e["clean"][idx] >= floor) & (e["length"][idx] <= np.log(3))]
        merit = e["quality"] + options.get("stable", 1) * e["stable"]
        idx = idx[np.argsort(-merit[idx])[:5]]
        if len(idx) >= 4 and np.ptp(e["times"][idx]) >= 0.05:
            return e, idx
    return witness(rows, **options)
