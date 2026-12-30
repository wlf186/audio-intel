"""Conservative open-set speaker verification, independent of transcript text."""
from __future__ import annotations

import base64
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from numpy import ndarray

from audio_intel.asr_resources import AsrResourceLimitError
from audio_intel.db import update_voiceprint_sample
from audio_intel.verification import Coverage, cached_analysis, exclusion_reason, policy


def unit(vector: ndarray) -> ndarray:
    import numpy as np

    norm = np.linalg.norm(vector)
    if not np.isfinite(norm) or norm <= 0:
        raise ValueError("Invalid speaker vector")
    return vector / norm


def encode(model: Any, samples: ndarray) -> ndarray:
    # CAM++ pools padded frames, so don't batch different lengths together.
    result = model.generate(input=[samples], cache={}, is_final=True, batch_size=1)
    return unit(result[0]["spk_embedding"][0].detach().cpu().numpy().astype("float32"))


def signal_quality(samples: ndarray, rate: int = 16000) -> str:
    import numpy as np

    size = rate // 50
    frames = samples[:len(samples) // size * size].reshape(-1, size)
    if len(frames) < 100:
        return "short"
    rms = np.sqrt(np.mean(frames ** 2, axis=1))
    floor, peak = np.percentile(rms, [10, 90])
    if np.count_nonzero(rms > max(.0003, peak * .08)) < 80:
        return "short"
    if np.mean(np.abs(samples) >= .999) > .005:
        return "clipped"
    return "noise" if floor > .28 * peak else "clear"


def analyze(model: Any, sample: dict) -> tuple[ndarray | None, dict]:
    import numpy as np
    import soundfile as sf

    cached = cached_analysis(sample)
    if cached.get("signal") == "short":
        return None, cached
    if cached:
        try:
            vector = np.frombuffer(base64.b64decode(cached["vector"], validate=True), np.float32)
            if vector.size == 192 and cached["signal"] in {"short", "clipped", "noise", "mixed", "clear"}:
                return unit(vector), cached
        except (KeyError, ValueError, TypeError):
            pass
    with sf.SoundFile(sample["audio_path"]) as reader:
        if reader.samplerate != 16000 or reader.channels != 1:
            raise ValueError("Expected normalized mono sample")
        # Inspect at most three disjoint excerpts, including both ends.
        count = min(3, max(1, len(reader) // 48000))
        length = min(96000, len(reader) // count)
        clips = []
        for start in np.linspace(0, len(reader) - length, count, dtype=int):
            reader.seek(int(start))
            clips.append(reader.read(length, dtype="float32"))
    vector, signal = analyze_clips(model, clips)
    data = dict(policy=policy(), revision=sample.get("audio_revision", "0"), signal=signal)
    if vector is None:
        data["quality"] = "short"
    else:
        data["vector"] = base64.b64encode(vector.tobytes()).decode("ascii")
    return vector, data


def analyze_clips(model: Any, clips: list) -> tuple[ndarray | None, str]:
    import numpy as np

    tags = [signal_quality(x) for x in clips]
    vectors = [encode(model, x) for x, tag in zip(clips, tags) if tag != "short"]
    if not vectors:
        return None, "short"
    matrix = np.stack(vectors)
    similarity = matrix @ matrix.T
    anchor = int(similarity.mean(axis=1).argmax())
    vector = unit(matrix[similarity[anchor] >= .35].mean(axis=0))
    signal = "mixed" if similarity.min() < .25 else Counter(tags).most_common(1)[0][0]
    return vector, signal


def save_analysis(sample: dict, data: dict) -> None:
    raw = json.dumps(data, separators=(",", ":"))
    if raw != sample.get("verification_json"):
        update_voiceprint_sample(sample["id"], expected_audio_path=sample["audio_path"],
                                 verification_json=raw)


def gallery(model: Any, people: list[dict], coverage: Coverage) -> tuple[list, int, int]:
    groups = []
    skipped = 0
    for person in people:
        rows = []
        if not person["samples"]:
            coverage.exclude(person, None, "empty")
        for sample in person["samples"]:
            if sample["state"] != "ready" or not sample.get("audio_path"):
                coverage.exclude(person, sample, "unavailable")
                continue
            try:
                vector, data = analyze(model, sample)
            except AsrResourceLimitError:
                raise
            except (ValueError, RuntimeError, OSError, IndexError, KeyError) as exc:
                coverage.exclude(person, sample, "unavailable" if isinstance(exc, OSError) else "embedding")
                skipped += 1
                continue
            if vector is None:
                save_analysis(sample, data)
                coverage.exclude(person, sample, exclusion_reason(sample, True) or "speech")
                skipped += 1
                continue
            rows.append((sample, vector, data))
        if rows:
            groups.append((person, rows))
    entries, indexed = make_entries(groups, persist=True)
    return entries, indexed, skipped


def make_entries(groups: list, *, persist: bool) -> tuple[list, int]:
    import numpy as np

    if not groups:
        return [], 0
    centers = np.stack([unit(np.mean([v for _, v, _ in rows], axis=0)) for _, rows in groups])
    entries = []
    indexed = 0
    for index, (person, rows) in enumerate(groups):
        matrix = np.stack([v for _, v, _ in rows])
        weights = []
        sources = [s.get("source_job_id") or s["id"] for s, _, _ in rows]
        counts = Counter(sources)
        for i, (sample, vector, data) in enumerate(rows):
            other = centers @ vector
            other[index] = -1
            agreement = np.median(np.delete(matrix @ vector, i)) if len(rows) > 1 else 1.
            quality = data["signal"]
            if agreement < .32:
                quality = "inconsistent"
            elif other.max() > min(.55, agreement):
                quality = "confusable"
            data["quality"] = quality
            weights.append((1. if quality == "clear" else .25) / counts[sources[i]])
            if persist:
                save_analysis(sample, data)
        indexed += len(rows)
        entries.append((person, unit(np.average(matrix, weights=weights, axis=0)), matrix,
                        len(counts) == 1 or sum(weights) < 1.5))
    return entries, indexed


def review_clusters(vectors: ndarray, labels: ndarray, windows: list) -> tuple[ndarray, ndarray]:
    """Revisit large diffuse groups only when independent time folds agree."""
    import numpy as np

    labels = labels.copy()
    noise = labels < 0
    if noise.any():
        good = np.flatnonzero(~noise)
        if not len(good):
            return np.zeros_like(labels), noise
        bad = np.flatnonzero(noise)
        right = np.searchsorted(good, bad).clip(max=len(good)-1)
        left = np.maximum(0, right-1)
        labels[bad] = labels[np.where(bad-good[left] <= good[right]-bad, good[left], good[right])]
    if len(labels) < 20:
        # A pair of transition windows can each become its own singleton.
        counts = Counter(labels)
        for i in range(2, len(labels)-3):
            a, b, c, d = labels[i-1:i+3]
            if (counts[b] != 1 or counts[c] != 1 or a == d or labels[i-2] != a
                    or labels[i+3] != d or any(windows[j][1] <= windows[j+1][0] for j in range(i-1, i+2))):
                continue
            left, right = unit(vectors[i-1]), unit(vectors[i+2])
            u, v = unit(vectors[i]), unit(vectors[i+1])
            if min(u @ left, v @ right) >= .45 and min(u @ (left-right), v @ (right-left)) >= .12:
                labels[i:i+2] = [a, d]
    if len(labels) < 2048:
        return labels, noise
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


def decide(original: list, enhanced: list | None, entries: list) -> tuple[dict | None, str]:
    import numpy as np

    if not entries or len(original) < 2:
        return None, "short"
    probes = np.stack(original)
    center = unit(probes.mean(axis=0))
    if np.percentile(probes @ center, 20) < .54:
        return None, "mixed"
    gallery_matrix = np.stack([row[1] for row in entries])
    scores = gallery_matrix @ center
    best = int(scores.argmax())
    person, _, references, weak = entries[best]
    score = float(scores[best])
    # Preview operating point. Keep gated until independent calibration.
    threshold = .48 + .06 * weak + .04 * (enhanced is None)
    # Repeated evidence with clear separation can offset a weak reference.
    # Small galleries lack a meaningful background score distribution.
    margin = score - np.partition(scores, -2)[-2] if len(scores) > 1 else None
    if len(scores) >= 5 and len(original) >= 4 and margin >= .18:
        threshold = min(threshold, .50)
    if score < threshold:
        return None, "low"
    if margin is not None and margin < .09:
        return None, "close"
    if np.median(references @ center) < .38:
        return None, "inconsistent"
    for branch in (original, enhanced):
        if branch is None:
            continue
        votes = np.stack(branch) @ gallery_matrix.T
        support = (votes.argmax(axis=1) == best) & (votes[:, best] >= .35)
        if support.sum() < math.ceil(len(votes) * .7):
            return None, "conflict" if branch is enhanced else "mixed"
    match = dict(person_id=person["id"], name=person["name"], score=round(score, 4))
    if person.get("note"):
        match["note"] = person["note"]
    return match, "accepted"


def verify(model: Any, people: list, audio: Any, turns: list, enhanced_path: Path | None,
           excluded: list) -> tuple[dict, dict]:
    import numpy as np
    import soundfile as sf
    from bisect import bisect_left
    from contextlib import nullcontext

    coverage = Coverage(people)
    entries, indexed, skipped = gallery(model, people, coverage)
    status = dict(version=2, coverage=coverage.report(len(entries)), indexed_samples=indexed, skipped_samples=skipped,
                  status="degraded" if skipped else "empty", decisions={})
    if not entries:
        return {}, status
    ranges = defaultdict(list)
    for start, end, label in turns:
        first, last = round(start*16000), round(end*16000)
        # Divide the usable interval evenly to avoid dropping a 3–6 second tail.
        if last - first < 48000:
            continue
        count = max(1, (last - first) // 48000)
        count = min(count, max(2, math.ceil((last - first) / 96000)))
        for i in range(count):
            offset = first + (last - first) * i // count
            stop = first + (last - first) * (i + 1) // count
            pos = bisect_left(excluded, offset-23999)
            if pos == len(excluded) or excluded[pos] >= stop:
                ranges[int(label)].append((offset, stop))
    matches, centers = {}, {}
    groups = defaultdict(list)
    with sf.SoundFile(enhanced_path) if enhanced_path else nullcontext() as enhanced:
        for label in sorted({int(turn[2]) for turn in turns}):
            key = f"Speaker_{label}"
            original, cleaned = [], [] if enhanced else None
            candidates = ranges[label]
            for index in np.linspace(0, len(candidates)-1, min(12, len(candidates)), dtype=int):
                start, end = candidates[index]
                samples = audio[start:end]
                if signal_quality(samples) in {"short", "clipped"}:
                    continue
                original.append(encode(model, samples))
                if enhanced:
                    enhanced.seek(start)
                    cleaned.append(encode(model, enhanced.read(end-start, dtype="float32")))
            match, reason = decide(original, cleaned, entries)
            status["decisions"][key] = dict(reason=reason, clips=len(original), enhanced=bool(enhanced))
            if match:
                matches[key] = match
                centers[key] = unit(np.mean(original, axis=0))
                groups[match["person_id"]].append(key)
    for keys in groups.values():
        if any(centers[a] @ centers[b] < .55 for i, a in enumerate(keys) for b in keys[:i]):
            for key in keys:
                del matches[key]
                status["decisions"][key]["reason"] = "conflict"
    status.update(status="matched" if matches else "no_match", matched_speakers=len(matches))
    return matches, status
