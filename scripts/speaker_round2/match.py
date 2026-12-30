"""Open-set scores. Only numeric acoustic evidence goes into the calibrator."""

import numpy as np
from sklearn.linear_model import LogisticRegression
from asr import verification as v


def unpack(items):
    return {
        int(k): [None if track is None else [np.array(x, dtype="float32") for x in track] for track in tracks]
        for k, tracks in items.items()
    }


def evidence(tracks, entries, extra, branch):
    raw, clean, second = tracks
    if not entries or len(raw) < 2 or len(second) < 2:
        return None
    centers = np.stack([entry[1] for entry in entries])
    other = np.stack([extra[entry[0]["id"]] for entry in entries])
    x = np.stack(raw)
    z = np.stack(second)
    a = centers @ v.unit(x.mean(0))
    b = other @ v.unit(z.mean(0))
    raw_scores = x @ centers.T
    cleaned = np.stack(clean) @ centers.T if clean else raw_scores
    second_scores = z @ other.T
    mix = {"cam": a, "eres": b, "fusion": 0.4 * a + 0.6 * b}[branch]
    i = int(mix.argmax())
    margin = mix[i] - np.partition(mix, -2)[-2] if len(entries) > 1 else 0
    support = [float(np.mean(t.argmax(1) == i)) for t in (raw_scores, cleaned, second_scores)]
    if branch == "cam":
        support = support[:2]
    elif branch == "eres":
        support = support[2:]
    coherence = z if branch == "eres" else x
    consistency = np.quantile(coherence @ v.unit(coherence.mean(0)), 0.2)
    features = [
        mix[i],
        margin,
        mix[i] - np.median(mix),
        min(support),
        consistency,
        min(6, len(raw)) / 6,
        float(entries[i][3]),
    ]
    if branch == "fusion":
        features.extend([a[i], b[i]])
    return entries[i][0]["id"], np.array(features, dtype=float)


def fit(items):
    x, y = zip(*items)
    scale = np.maximum(0.1, np.std(x, axis=0))
    model = LogisticRegression(C=0.25, random_state=0).fit(np.stack(x) / scale, y)
    return dict(weights=(model.coef_[0] / scale).tolist(), bias=float(model.intercept_[0]))


def predict(clips, entries, extra, policy=None):
    names, centers, reasons = {}, {}, {}
    for k, tracks in clips.items():
        raw, clean, other = tracks
        if policy is None:
            match, reason = v.decide(raw, clean, entries)
            reasons[k] = reason
            if match is None:
                continue
            name = match["person_id"]
        else:
            result = evidence(tracks, entries, extra, policy["branch"])
            if result is None:
                reasons[k] = "short"
                continue
            name, x = result
            score = float(x @ policy["weights"] + policy["bias"])
            if score < policy["cutoff"] or x[0] < 0.30 or x[1] < 0.055 or x[3] < 0.5 or x[4] < 0.42:
                reasons[k] = "weak_or_conflicting"
                continue
        centers[k] = v.unit(np.mean(raw, axis=0))
        names[k] = name
        reasons[k] = "accepted"
    reject = set()
    for k, name in names.items():
        for j in names:
            if j >= k or names[j] != name:
                continue
            if centers[k] @ centers[j] < 0.55 or (
                policy
                and policy["branch"] != "cam"
                and v.unit(np.mean(clips[k][2], 0)) @ v.unit(np.mean(clips[j][2], 0)) < 0.5
            ):
                reject.add(name)
    for k in list(names):
        if names[k] in reject:
            reasons[k] = "conflict"
            del names[k]
    return names, reasons
