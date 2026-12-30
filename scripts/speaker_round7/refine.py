"""Offline proposals. No names, word content, energy strata or reference labels."""
import numpy as np
from scipy.ndimage import uniform_filter1d
from asr.verification import unit, review_clusters
from scripts.speaker_round3.refine import frames


def split(vectors, labels, windows):
    labels, noise = review_clusters(vectors, labels, windows)
    if not 120 <= len(labels) < 2048:
        return labels, noise
    # Same two-fold checks as production, isolated from the backend switch.
    from sklearn.cluster import KMeans

    # Bound both fit and prediction memory. Never form a window x window matrix.
    pending = list(np.unique(labels))
    while pending and len(np.unique(labels)) < 15:
        label = pending.pop(0)
        ids = np.flatnonzero((labels == label) & ~noise)
        if len(ids) < max(120, .10 * len(labels)):
            continue
        subset = vectors[ids[np.linspace(0, len(ids)-1, min(len(ids), 2048), dtype=int)]]
        subset = subset / np.maximum(np.linalg.norm(subset, axis=1, keepdims=True), 1e-8)
        if np.linalg.norm(subset.mean(axis=0)) > .63:
            continue
        folds = (np.arange(len(subset)) // 12) % 2
        fits = [KMeans(2, random_state=0, n_init=5).fit(subset[folds == k]) for k in range(2)]
        prediction = [m.predict(subset) for m in fits]
        agreement = np.mean(prediction[0] == prediction[1])
        if max(agreement, 1-agreement) < .85:
            continue
        # Refit on both folds. Keep FunASR's .78 speaker merge boundary.
        fit = KMeans(2, random_state=0, n_init=5).fit(subset)
        centers = np.stack([unit(x) for x in fit.cluster_centers_])
        if (centers[0] @ centers[1] >= .78 or not .12 <= fit.labels_.mean() <= .88
                or np.mean(np.diff(fit.labels_) != 0) > .35):
            continue
        new = int(labels.max()) + 1
        for start in range(0, len(ids), 1024):
            block = ids[start:start+1024]
            values = vectors[block]
            normalized = values / np.maximum(np.linalg.norm(values, axis=1, keepdims=True), 1e-8)
            labels[block[fit.predict(normalized) == 1]] = new
        pending.extend([label, new])
    return labels, noise


def runs(labels):
    edges = np.r_[0, 1 + np.flatnonzero(np.diff(labels)), len(labels)]
    return [(int(a), int(b), int(labels[a])) for a,b in zip(edges, edges[1:]) if b>a and labels[a]>=0]


def cross(row, z, probs):
    if not len(probs) or not row["turns"] or not np.isfinite(probs).all():
        return row
    old = frames(row["turns"], len(probs))
    if old.max() >= 8 or old.max() < 0 or len(old)>450000:
        return row
    p = uniform_filter1d(probs.astype("f"), 9, axis=0)
    best = p.argmax(1)
    valid = (p.max(1)>.65) & ((p>=.4).sum(1)==1) & (old>=0)
    regions = runs(np.where(valid, best, -1))
    times = np.round(z["bounds"].mean(1)*100).astype(int)
    x = z["raw"]
    x = x / np.maximum(1e-8, np.linalg.norm(x,axis=1,keepdims=True))
    anchors = {}
    for a,b,j in regions:
        ids = np.flatnonzero((times>=a+25)&(times<b-25))
        if b-a>=80 and len(ids):
            anchors.setdefault(j,[]).append((a,b,unit(x[ids].mean(0))))
    anchors = {j:r for j,r in anchors.items() if len(r)>=2 and sum(b-a for a,b,_ in r)>=300}
    if len(anchors)<2:
        return row
    # Assign the largest contributor its original ID. A second voice may
    # acquire a fresh ID only with consistent, distinct acoustic evidence.
    mapping, centers = {}, {}
    for j,r in sorted(anchors.items(),key=lambda item:-sum(b-a for a,b,_ in item[1])):
        vectors = np.stack([v for _,_,v in r])
        center = unit(vectors.mean(0))
        if np.median([v@unit(vectors.sum(0)-v) for v in vectors]) < .38:
            continue
        votes = np.bincount(np.concatenate([old[a:b] for a,b,_ in r]))
        target = int(votes.argmax())
        if votes[target]<.60*votes.sum():
            continue
        if target in mapping.values():
            if any(center@c>=.78 for c in centers.values()):
                continue
            target = max(int(old.max()), *mapping.values())+1
        centers[j], mapping[j] = center, target
    if len(mapping)<2:
        return row
    out = old.copy()
    for j,c in centers.items():
        r = anchors[j]
        total = sum(v for a,b,v in r)
        rivals = np.stack([w for k,w in centers.items() if k!=j])
        for a,b,v in r:
            similarity = v@unit(total-v)
            if similarity>=.38 and similarity-max(rivals@v)>=.06:
                out[a:b] = mapping[j]
    if np.array_equal(old,out):
        return row
    return dict(row, turns=[[a/100,b/100,k] for a,b,k in runs(out)])
