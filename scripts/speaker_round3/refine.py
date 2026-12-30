"""No speaker names, transcript text or reference activities in inference."""

import numpy as np
from scipy.ndimage import maximum_filter1d, uniform_filter1d
from scipy.optimize import linear_sum_assignment


def frames(turns, n):
    labels = np.full(n, -1, dtype=int)
    for a, b, k in turns:
        labels[round(a * 100) : round(b * 100)] = k
    return labels


def turns(labels, minimum=12):
    """Debounce very short islands without assigning silence to a speaker."""
    labels = labels.copy()
    borders = np.r_[0, 1 + np.flatnonzero(np.diff(labels)), len(labels)]
    for a, b in zip(borders, borders[1:]):
        if b - a < minimum and a and b < len(labels) and labels[a - 1] == labels[b]:
            labels[a:b] = labels[a - 1]
    borders = np.r_[0, 1 + np.flatnonzero(np.diff(labels)), len(labels)]
    mapping = {}
    return [
        [int(a) / 100, int(b) / 100, mapping.setdefault(int(labels[a]), len(mapping))]
        for a, b in zip(borders, borders[1:])
        if a < b and labels[a] >= 0
    ]


def neural(base, probs, threshold=0.5):
    # Align each local channel to one global identity by confident overlap.
    if not len(probs) or not base["turns"]:
        return base
    original = frames(base["turns"], len(probs))
    total = int(original.max()) + 1
    if not total:
        return base
    labels = original.copy()
    for offset in range(0, len(labels), 450000):
        x = uniform_filter1d(probs[offset : offset + 450000].astype("float32"), 9, axis=0)
        prior = original[offset : offset + len(x)]
        order = x.argmax(1)
        strength = x.max(1)
        clean = (strength > 0.65) & ((x > 0.4).sum(1) == 1) & (prior >= 0)
        matrix = np.bincount(prior[clean] * 8 + order[clean], minlength=total * 8).reshape(total, 8)
        rows, cols = linear_sum_assignment(-matrix)
        mapping = np.full(8, -1)
        for r, j in zip(rows, cols):
            if matrix[r, j]:
                mapping[j] = r
        for j in range(8):
            if mapping[j] < 0 and np.sum((order == j) & (strength > 0.65)) >= 70:
                mapping[j] = total + j
        chosen = mapping[order]
        unreliable = (chosen < 0) | ((x > 0.5).sum(1) > 1)
        chosen[unreliable] = prior[unreliable]
        chosen[strength < threshold] = -1
        # Do not impose an eight-person cap on larger meetings.
        if total > 8:
            outside = (prior >= 0) & ~np.isin(prior, mapping)
            chosen[outside] = prior[outside]
        labels[offset : offset + len(x)] = chosen
    result = turns(labels)
    if not result or len({k for a, b, k in result}) > 15:
        return base
    return dict(turns=result, excluded=base["excluded"])


def inputs(audio, cache):
    # 50ms energy, spectral movement, CAM++ change over adjacent windows.
    block = audio[: len(audio) // 800 * 800].reshape(-1, 800)
    energy = np.log(1e-6 + np.mean(block**2, 1))
    spectrum = np.sqrt(
        np.abs(np.fft.rfft(block[:, ::2], axis=1)[:, :200]).reshape(len(block), 20, 10).mean(2)
    )
    spectrum /= np.maximum(np.linalg.norm(spectrum, axis=1, keepdims=True), 1e-6)
    x = cache["raw"]
    x = x / np.maximum(1e-6, np.linalg.norm(x, axis=1, keepdims=True))
    centers = np.mean(cache["bounds"], axis=1)
    times = np.arange(len(block)) * 0.05 + 0.025
    feats = [energy - np.percentile(energy, 90), energy - maximum_filter1d(energy, 51)]
    for length in [3, 9, 15]:
        a = uniform_filter1d(spectrum, length, axis=0)
        feats.append(np.linalg.norm(np.roll(a, length, 0) - np.roll(a, -length, 0), axis=1))
        feats.append(uniform_filter1d(energy, length))
    for offset in [1, 2]:
        if len(x) > offset:
            feats.append(
                np.interp(
                    times, (centers[:-offset] + centers[offset:]) / 2, (x[:-offset] * x[offset:]).sum(1)
                )
            )
        else:
            feats.append(np.ones(len(block)))
    return np.stack(feats, 1)


def light(base, x, model):
    if not len(x):
        return base
    scores = x @ np.asarray(model["weights"]).T + model["bias"]
    prob = np.exp(scores - scores.max(1, keepdims=True))
    prob /= prob.sum(1, keepdims=True)
    labels = frames(base["turns"], len(x) * 5)
    for edge in np.flatnonzero(np.diff(labels)) + 1:
        l, r = labels[edge - 1], labels[edge]
        if min(l, r) < 0:
            continue
        i = edge // 5
        a, b = max(i - 7, 0), min(i + 8, len(x))
        k = (a + np.argmax(prob[a:b, 2] + prob[a:b, 3] + prob[a:b, 0])) * 5
        if k > edge and np.all(labels[edge:k] == r):
            labels[edge:k] = l
        if k < edge and np.all(labels[k:edge] == l):
            labels[k:edge] = r
    silence = uniform_filter1d(prob[:, 0], 3) > 0.78
    labels[np.repeat(silence, 5)] = -1
    return dict(turns=turns(labels), excluded=base["excluded"])
