"""Experimental deterministic alternatives. No access to truth or speaker metadata."""
import math

import numpy as np
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.optimize import linear_sum_assignment
from sklearn.cluster import HDBSCAN, k_means

from asr.verification import review_clusters, unit


def normalized(x):
    return x / np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-8)


def hierarchy(x, threshold, cap):
    if len(x) < 2:
        return np.zeros(len(x), dtype=int)
    tree = linkage(x.astype(float), method='average', metric='cosine')
    labels = fcluster(tree, 1-threshold, criterion='distance')-1
    if labels.max() >= cap:
        labels = fcluster(tree, cap, criterion='maxclust')-1
    return labels


def local(x, threshold):
    # Bound both linkage steps; assign all original windows to the final centroids.
    block = max(128, math.ceil(len(x)/64))
    centers = []
    for begin in range(0, len(x), block):
        data = x[begin:begin+block]
        fit = data[np.linspace(0, len(data)-1, min(len(data), 256), dtype=int)]
        labels = hierarchy(fit, threshold, 15)
        for k in np.unique(labels):
            rows = fit[labels == k]
            if len(rows) >= min(3, len(fit)):
                centers.append(unit(rows.mean(0)))
    if not centers:
        return hierarchy(x, threshold, 15)
    centers = np.stack(centers)
    labels = hierarchy(centers, threshold+.08, 15)
    final = np.stack([unit(centers[labels == k].mean(0)) for k in np.unique(labels)])
    return (x @ final.T).argmax(1)


def cluster(x, mode, threshold, backend):
    from asr.pipeline import _cluster_speakers
    if mode in ('A', 'B') or len(x) < 20:
        return _cluster_speakers(x, None, backend)
    if mode in ('C', 'D'):
        if len(x) >= 2048:
            from umap import UMAP
            z = UMAP(n_neighbors=20, min_dist=0., n_components=60, metric='cosine',
                     random_state=0, n_jobs=1).fit_transform(x)
            labels = HDBSCAN(min_samples=10, min_cluster_size=10, allow_single_cluster=True).fit_predict(z)
            if labels.max() < 0:
                return labels
            return backend.merge_by_cos(labels, x, threshold)
        backend.spectral_cluster.cluster_embs = lambda emb, k: k_means(emb, k, random_state=0)[1]
        return backend(x, oracle_num=None)
    data = normalized(x)
    pivot = local(data, threshold)
    if mode == 'E':
        return pivot
    votes = [pivot]
    for delta in (-.06, .06):
        alt = local(data, threshold+delta)
        overlap = np.zeros((15, 15), int)
        np.add.at(overlap, (pivot, alt), 1)
        row, col = linear_sum_assignment(-overlap)
        votes.append(row[np.argsort(col)][alt])
    a, b, c = votes
    return np.where((b == c) & (b <= a.max()), b, a)


def split(x, labels):
    from sklearn.cluster import KMeans
    labels = labels.copy()
    for k in np.unique(labels):
        ix = np.flatnonzero(labels == k)
        if len(ix) < 32 or labels.max() >= 14:
            continue
        data = normalized(x[ix])
        if np.linalg.norm(data.mean(0)) > .68:
            continue
        folds = np.arange(len(data))//8 % 2
        fits = [KMeans(2, random_state=0, n_init=4).fit(data[folds == v]) for v in (0, 1)]
        pred = [f.predict(data) for f in fits]
        agreement = np.mean(pred[0] == pred[1])
        if .1 < agreement < .9 or not .1 <= pred[0].mean() <= .9:
            continue
        a, b = normalized(fits[0].cluster_centers_)
        if a @ b < .65:
            labels[ix[pred[0] == 1]] = labels.max()+1
    return labels


def probes(raw, enhanced, labels, noise, bounds):
    result = {}
    for k in np.unique(labels):
        ix = np.flatnonzero((labels == k) & ~noise)
        good = []
        for i in ix:
            if (bounds[i, 1]-bounds[i, 0] >= 1.35 and
                    (not good or bounds[good[-1], 1] <= bounds[i, 0])):
                good.append(i)
        if good:
            pick = np.array(good)[np.linspace(0, len(good)-1, min(len(good), 32), dtype=int)]
            result[int(k)] = normalized(raw[pick]), normalized(enhanced[pick])
    return result


def classify(clips, entries, config):
    if config[0] == "cohort":
        return cohort(clips, entries, config)
    threshold, margin, support, minimum, track, method = config
    if not entries:
        return {}
    centers = np.stack([entry[1] for entry in entries])
    if method == 'mean':
        centers = np.stack([unit(entry[2].mean(0)) for entry in entries])
    elif method == 'robust':
        centers = np.stack([v[(v @ v.T).mean(0).argmax()] for _, _, v, _ in entries])
    names = {}
    anchors = {}
    for k, (raw, enhanced) in clips.items():
        if len(raw) < minimum:
            continue
        branches = [raw, enhanced] if track == 'both' else [raw if track == 'raw' else enhanced]
        winners = []
        for x in branches:
            center = unit(x.mean(0))
            scores = centers @ center
            if method == 'multi':
                scores = .65*scores+.35*np.array([(ref @ center).max() for _, _, ref, _ in entries])
            best = int(scores.argmax())
            gap = scores[best]-np.partition(scores, -2)[-2] if len(scores) > 1 else 1
            if scores[best] < threshold+.035*entries[best][3] or gap < margin:
                break
            votes = x @ centers.T
            valid = (votes.argmax(1) == best) & (votes[:, best] >= threshold-.15)
            if valid.mean() < support or np.percentile(x @ center, 20) < .38:
                break
            winners.append(best)
        if len(winners) == len(branches) and len(set(winners)) == 1:
            names[k] = entries[winners[0]][0]['id']
            anchors[k] = unit(raw.mean(0))
    return {k: s for k, s in names.items() if all(anchors[k] @ anchors[j] >= .55
            for j in names if names[j] == s)}


def cohort(clips, entries, config):
    """Partial gallery centering plus a lower-quantile vote margin."""
    _, strength, margin, support, minimum, branch = config
    if len(entries) < 2:
        return {}
    vectors = np.stack([row[1] for row in entries])
    shared = strength*vectors.mean(0)
    centers = normalized(vectors-shared)
    candidates = {}
    for k, (raw, clean) in clips.items():
        if len(raw) < minimum:
            continue
        tracks = (raw, clean) if branch == 'both' else (raw,)
        votes = np.stack([normalized(x-shared) @ centers.T for x in tracks])
        mean = np.mean(votes, axis=(0, 1))
        best = int(mean.argmax())
        delta = votes[:, :, best]-np.delete(votes, best, axis=2).max(2)
        # Ensure a second recording or enhanced track cannot mask disagreement.
        if np.min(np.mean(delta > 0, axis=1)) < support:
            continue
        if np.min(np.median(delta, axis=1)) < margin:
            continue
        if np.quantile(delta, .1) < -.06 or np.min(np.mean(votes[:, :, best], axis=1)) < .23:
            continue
        candidates[k] = entries[best][0]['id']
    return {k: person for k, person in candidates.items()
            if all(unit(clips[k][0].mean(0)) @ unit(clips[j][0].mean(0)) >= .55
                   for j in candidates if candidates[j] == person)}
