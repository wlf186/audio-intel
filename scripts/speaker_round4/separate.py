"""Bounded, label-blind inference. All experimental model choices are offline."""

import numpy as np
from funasr.models.campplus import utils
from funasr.models.campplus.cluster_backend import ClusterBackend
from scipy.linalg import eigh
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import laplacian
from sklearn.cluster import k_means

from asr import pipeline
from scripts.speaker_lab import candidates as ca
from scripts.speaker_lab.features import model
from scripts.speaker_round2 import acoustics
from scripts.speaker_round3.refine import turns

GRID = [
    "fixed",
    "fixed0",
    "fixed35",
    "fixedRefine",
    "noMerge",
    "ah45",
    "ah55",
    "ah65",
    "nme",
    "plain",
    "long",
    "high",
    "enhanced",
    "local",
]


def spectral(x, advanced=False, count=None):
    # Normalized maximum eigengap on a bounded deterministic temporal sample.
    y = ca.normalized(x)
    reduced = y[np.linspace(0, len(x) - 1, min(len(x), 4096 if advanced else 900), dtype=int)]
    n = len(reduced)
    if n < 40:
        return ca.hierarchy(reduced, 0.4, 15)
    sim = reduced @ reduced.T
    best = None
    for p in (
        [max(6, round(0.012 * n))] if advanced else sorted({max(4, int(n * r)) for r in (0.02, 0.05, 0.1)})
    ):
        j = np.argpartition(sim, -p, axis=1)[:, -p:]
        w = np.take_along_axis(sim, j, axis=1) if advanced else np.ones_like(j, dtype=float)
        g = csr_matrix((w.ravel(), j.ravel(), np.arange(n + 1) * p), shape=(n, n))
        l = laplacian((g + g.T) * 0.5)
        if advanced:
            from scipy.sparse.linalg import eigsh

            ev, v = eigsh(l, k=16, which="SM", v0=np.random.default_rng(9).normal(size=n))
        else:
            ev, v = eigh(l.toarray(), subset_by_index=(0, 15))
        gaps = np.diff(ev)
        k = count or int(np.argmax(gaps)) + 1
        rank = p * max(l.diagonal().max(), 1e-9) / max(1e-9, gaps.max())
        if best is None or rank < best[0]:
            best = (rank, v[:, :k], k)
    labels = k_means(best[1], best[2], n_init=10, random_state=0)[1]
    if advanced:
        major = [k for k in np.unique(labels) if sum(labels == k) > 4]
        if not major:
            return np.zeros(len(x), int)
        minor = ~np.isin(labels, major)
        centers = ca.normalized(np.array([reduced[labels == k].mean(0) for k in major]))
        labels[minor] = np.array(major)[(reduced[minor] @ centers.T).argmax(1)]
        labels = ClusterBackend().merge_by_cos(pipeline._canonical_labels(labels), reduced, 0.8)
    if n == len(x):
        return labels
    centers = ca.normalized(np.array([reduced[labels == k].mean(0) for k in np.unique(labels)]))
    return (y @ centers.T).argmax(1)


def segments(b, labels, mindur):
    spans = utils.merge_seque([[float(a), float(e), int(s)] for (a, e), s in zip(b, labels)])
    for pre, cur in zip(spans, spans[1:]):
        if pre[1] > cur[0]:
            pre[1] = cur[0] = (pre[1] + cur[0]) * 0.5
    return utils.smooth(spans, mindur)


def infer(mode, audio, z, extra, probs, seed=706, memo=None):
    if mode in ["A", "B"]:
        return acoustics.cluster(audio, z, "A" if mode == "A" else "B", seed)[0]
    if mode.startswith("D"):
        active = probs.max(1) > int(mode[1:]) / 100
        return dict(turns=turns(np.where(active, probs.argmax(1), -1), 0), excluded=[])
    b, x = z["bounds"], z["raw"]
    if mode == "E" or mode in ("high", "plain", "long"):
        key = "adv" if mode == "E" else mode
        b, x = extra[key + "b"], extra[key]
    if mode == "enhanced":
        x = z["enhanced"]
    cache = {} if memo is None else memo
    k = "fixed" if mode.startswith("fixed") or mode == "local" else mode
    if k not in cache:
        if k.startswith("ah"):
            th = int(k[-2:]) / 100
            labels = ca.hierarchy(ca.normalized(x), th, 15) if len(x) < 4096 else ca.local(x, th)
        elif k in ("E", "nme"):
            labels = spectral(x, k == "E")
        else:
            th = 1.0 if k == "noMerge" else 0.78
            labels = ca.cluster(x, "C", th, ClusterBackend(merge_thr=th).cpu())
        noise = labels < 0
        if noise.any():
            ok = np.unique(labels[~noise])
            if not len(ok):
                labels[:] = 0
            else:
                centers = ca.normalized(np.stack([x[labels == s].mean(0) for s in ok]))
                labels[noise] = ok[(x[noise] @ centers.T).argmax(1)]
        cache[k] = (labels, noise)
    labels, noise = cache[k]
    if mode == "fixedRefine":
        labels = pipeline._refine_auto_speaker_labels(
            audio,
            [list(q) + [None] for q in b],
            [list(q) + [None] for q in z["vad"]],
            labels,
            x,
            model(),
            16,
        )
    t = segments(b, labels, {"E": 0, "fixed0": 0, "fixed": 0.7}.get(mode, 0.35))
    if mode == "local":
        centers = {s: ca.unit(x[labels == s].mean(0)) for s in np.unique(labels)}
        sb = extra["shortb"].mean(1)
        short = ca.normalized(extra["short"])
        for left, right in zip(t, t[1:]):
            if left[1] != right[0] or left[2] == right[2]:
                continue
            q = np.flatnonzero(np.abs(sb - left[1]) < 0.55)
            if len(q) < 2:
                continue
            dif = short[q] @ (centers[left[2]] - centers[right[2]])
            if dif[0] > 0.08 and dif[-1] < -0.08:
                mid = np.mean(sb[q[np.argmax(np.cumsum(dif)) :][:2]])
                if left[0] + 0.2 < mid < right[1] - 0.2:
                    left[1] = right[0] = float(mid)
    return dict(turns=t, excluded=sorted(round(a * 16000) for a in b[noise, 0]), initial=len(set(labels)))
