"""Offline, fixed-policy speaker trials. See docs/ARCHITECTURE.md for corpus layout."""
import argparse
import contextlib
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from asr.verification import analyze_clips, decide, encode, make_entries, signal_quality

RATE = 16000
LENGTHS = (1, 1.5, 2, 3, 4, 6, 10, 15)


def corpus(root: Path) -> dict:
    sides = {}
    seen = set()
    sessions = {}
    for role in ("enroll", "probe"):
        side = defaultdict(list)
        for path in sorted((root / role).glob("*/*.wav")):
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").digest()
            if digest in seen or sessions.setdefault(path.stem, role) != role:
                raise ValueError("Duplicate recording or overlapping enrollment and probe sessions")
            seen.add(digest)
            side[path.parent.name].append(path)
        if not side:
            raise ValueError(f"No {role} recordings")
        sides[role] = side
    if not sides["probe"].keys() - sides["enroll"].keys() or not sides["probe"].keys() & sides["enroll"].keys():
        raise ValueError("Provide both known and unknown probes")
    return sides


def read(path: Path, seconds: float, offset: float = 0):
    import soundfile as sf

    with sf.SoundFile(path) as reader:
        if reader.channels != 1 or reader.samplerate != RATE:
            raise ValueError("Expected 16 kHz mono WAV")
        size = int(seconds * RATE)
        if len(reader) < int(offset * RATE) + size:
            return None
        reader.seek(int(offset * RATE))
        return reader.read(size, dtype="float32")


def condition(x, scene, enroll, music):
    import numpy as np
    from scipy.signal import lfilter
    if scene == "clean" or (enroll and scene in ("far", "noise", "music")):
        return x
    if scene == "far":
        x = .4 * (x + .6 * np.pad(x[:-960], (960, 0)) + .35 * np.pad(x[:-1776], (1776, 0)))
    rng = np.random.default_rng(133 if enroll else 246)
    if scene == "music":
        noise = music[:len(x)]
    else:
        # Independent draws, with shared or different spectral coloration.
        pole = -.65 if scene == "cross" and not enroll else .94
        noise = lfilter([1], [1, -pole], rng.standard_normal(len(x)))
    gain = .5 * np.linalg.norm(x) / max(np.linalg.norm(noise), 1e-9)
    return np.clip(x + gain * noise, -1, 1).astype("float32")


def reference(model, x):
    import numpy as np

    if len(x) >= 2 * RATE:
        return analyze_clips(model, np.array_split(x, min(3, max(1, len(x) // 48000))))
    energy = np.sqrt(np.mean(x.reshape(-1, 320) ** 2, axis=1))
    floor, peak = np.percentile(energy, [10, 90])
    if (np.mean(energy > max(.0003, .08 * peak)) < .7 or floor > .28 * peak
            or np.mean(np.abs(x) >= .999) > .005):
        return None, "short"
    left, right = np.split(x, 2)
    if encode(model, left) @ encode(model, right) < .35:
        return None, "short"
    return encode(model, x), "clear"


def predict(vectors, entries, policy, short):
    import numpy as np

    if short and policy == "baseline":
        return None
    match, _ = decide(vectors, None, entries)
    if not match:
        return None
    if short and policy == "auxiliary":
        if len(vectors) < 3 or len(entries) < 2:
            return None
        votes = np.stack(vectors) @ np.stack([row[1] for row in entries]).T
        best = next(i for i, row in enumerate(entries) if row[0]["id"] == match["person_id"])
        if votes[:, best].min() < .5 or (votes[:, best] - np.delete(votes, best, axis=1).max(axis=1)).min() < .15:
            return None
    return match["person_id"]


def metrics(c):
    def ratio(n, d):
        return round(n / d, 5) if d else None
    return dict(c, precision=ratio(c["correct"], c["accepted"]), recall=ratio(c["correct"], c["known"]),
                far=ratio(c["false_accept"], c["unknown"]), rejection=ratio(c["rejected"], c["trials"]))


def run(model, sides, music):
    counts = defaultdict(Counter)
    for scene in ["clean", "same", "cross", "far", "noise"] + (["music"] if music is not None else []):
        probes = []
        for identity, paths in sides["probe"].items():
            for path in paths:
                for kind, seconds, n in (("short", 1.5, 1), ("long", 3, 2), ("multiple", 3, 4)):
                    audio = read(path, n * seconds)
                    if audio is None:
                        continue
                    track = condition(audio, scene, False, music)
                    size = int(seconds * RATE)
                    clips = [track[i:i+size] for i in range(0, len(track), size)]
                    vectors = [encode(model, clip) for clip in clips
                               if len(clip) >= 48000 and signal_quality(clip) not in {"short", "clipped"}]
                    probes.append((identity, kind, vectors))
        for seconds in LENGTHS:
            modes = defaultdict(list)
            for identity, paths in sides["enroll"].items():
                rows = []
                for path, offset in [(paths[0], 0), (paths[0], seconds), *[(p, 0) for p in paths[1:2]]]:
                    x = read(path, seconds, offset)
                    if x is None:
                        rows.append(None)
                        continue
                    vector, tag = reference(model, condition(x, scene, True, music))
                    rows.append(({"id": path.stem}, vector, {"signal": tag}))
                for mode, subset in (("single", rows[:1]), ("same_session", rows[:2]), ("cross_session", rows[::2])):
                    if len(subset) == (1 if mode == "single" else 2) and None not in subset:
                        modes[mode].append((dict(id=identity, name=identity), [r for r in subset if r[1] is not None]))
            for mode, groups in modes.items():
                if len(groups) != len(sides["enroll"]):
                    continue
                entries, _ = make_entries([(p, rows) for p, rows in groups if rows], persist=False)
                for identity, kind, vectors in probes:
                    for policy in ("baseline", "quality", "auxiliary"):
                        result = predict(vectors, entries, policy, seconds < 2)
                        known = identity in sides["enroll"]
                        c = counts[(scene, seconds, mode, kind, policy)]
                        c["trials"] += 1
                        c["known" if known else "unknown"] += 1
                        c["accepted" if result else "rejected"] += 1
                        c["correct"] += result == identity
                        c["false_accept"] += bool(result and not known)
    for key, c in counts.items():
        yield dict(zip(("scene", "seconds", "enrollment", "probe", "policy"), key), **metrics(c))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recordings", required=True, type=Path)
    parser.add_argument("--music", type=Path, help="Optional authorized local 12s+ background WAV")
    parser.add_argument("--calibration", type=Path, help="Check speaker and session separation against this corpus")
    args = parser.parse_args()
    sides = corpus(args.recordings)
    if args.calibration:
        calibration = corpus(args.calibration)
        for feature in (lambda p: p.parent.name, lambda p: p.stem):
            def keys(data):
                return {feature(p) for side in data.values() for paths in side.values() for p in paths}
            if keys(sides) & keys(calibration):
                parser.error("Calibration and evaluation must have disjoint speakers and sessions")
    music = read(args.music, 12) if args.music else None
    if args.music and music is None:
        parser.error("Music requires at least 12 seconds")
    with contextlib.redirect_stdout(sys.stderr):
        from funasr import AutoModel
        from audio_intel.config import settings
        model = AutoModel(model=str(settings.models_dir / "CAM++"), device="cpu", disable_update=True, disable_pbar=True)
        report = list(run(model, sides, music))
    if not report:
        parser.error("Insufficient audio for complete trials")
    print(json.dumps(report))
