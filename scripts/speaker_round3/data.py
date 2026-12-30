import io
import json
import re
import sys
import tarfile
import time
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf

from scripts.speaker_lab import corpus as c
from scripts.speaker_round3.fetch import ROOT, check


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def ns():
    names = load(ROOT / "notsofar.json")
    for n in names:
        rows = load(ROOT / (n + ".gt"))
        ids = sorted(
            {x["speaker_id"] for x in rows if x["speaker_id"] and not x["speaker_id"].startswith("<")}
        )
        turns = []
        for x in rows:
            if x["speaker_id"] not in ids:
                continue
            for _, a, b in x["word_timing"]:
                if b > a:
                    turns.append((a, b, str(ids.index(x["speaker_id"]))))
        turns.sort()
        if not turns:
            raise ValueError(n)
        with patch.object(c, "ROOT", ROOT):
            c.enroll(ROOT / f"{n}.wav", turns, n, 100)
        c.save(ROOT / f"{n}.truth.json", turns)


def ali():
    while not (ROOT / "archive.ready").exists():
        check()
        time.sleep(5)
    with tarfile.open(ROOT / "ali.tgz", "r|gz") as archive:
        for m in archive:
            check()
            f = Path(m.name)
            match = re.match(r"^(R\d+_M\d+)", f.stem)
            if not m.isfile() or not match:
                continue
            n = match[1]
            near = "near" in m.name.lower()
            if f.suffix.lower() == ".textgrid" and not near:
                c.save(
                    ROOT / f"{n}.grid.json", c.grids(archive.extractfile(m).read(4000000).decode("utf-8-sig"))
                )
            if f.suffix.lower() != ".wav":
                continue
            if m.size > 650000000:
                raise ValueError(n)
            s = re.search(r"(\d+)$", f.stem)[1]
            dest = ROOT / (f"{n}.near{s}.wav" if near else f"{n}.wav")
            if dest.exists():
                continue
            with sf.SoundFile(io.BytesIO(archive.extractfile(m).read())) as r:
                if r.samplerate != 16000:
                    raise ValueError(n)
                c.wav(dest, r.read(360 * 16000 if near else -1, always_2d=True, dtype="float32")[:, 0])
    names = sorted(f.stem.split(".")[0] for f in ROOT.glob("R*.grid.json"))
    if len(names) != 20:
        raise ValueError(len(names))
    with patch.object(c, "ROOT", ROOT):
        for n in names:
            turns = load(ROOT / f"{n}.grid.json")
            for mic in ROOT.glob(f"{n}.near*.wav"):
                c.enroll(mic, turns, n, 360, mic.stem.split("near")[1])
            if not list(ROOT.glob(n + "_*.wav")):
                raise ValueError(n)
            c.save(ROOT / f"{n}.truth.json", turns)
    stress(names)


def stress(names):
    # Real held-out utterances, final half of the meetings only. Never use enrollment audio.
    tracks = {}
    for n in names:
        t = load(ROOT / f"{n}.grid.json")
        for s in sorted({x[2] for x in t}):
            src = ROOT / f"{n}.wav"
            spans = c.isolated(
                [(a, b, i) for a, b, i in t if b >= 600 and (i != s or a >= 600)], s, float("inf")
            )
            if len(spans) >= 2 and list(ROOT.glob(f"{n}_{s}_*.wav")):
                tracks[s] = (src, spans)
    rng = np.random.default_rng(307)
    for trial in range(12):
        n = f"mix{trial:02}"
        people = rng.choice(sorted(tracks), 6 + trial % 3, replace=False)
        parts = []
        truth = []
        end = 0
        for i, s in enumerate(people):
            path, spans = tracks[s]
            for j, (a, b) in enumerate(spans):
                if i == 0 and j:
                    continue
                if i == 0:
                    b = min(b, a + [0.6, 1.3, 2.8, 5][trial // 3])
                parts.append((s, c.read(path, a, b)))
            for ref in ROOT.glob(f"{path.stem}_{s}_*.wav"):
                dst = ROOT / f"{n}_{s}_{ref.stem.split('_')[-1]}.wav"
                if not dst.exists():
                    dst.symlink_to(ref.name)
        rng.shuffle(parts)
        x = np.zeros(sum(len(a) + 8000 for _, a in parts), "float32")
        for s, a in parts:
            start = max(0, end + int(rng.uniform(-0.2, 0.4) * 16000))
            end = start + len(a)
            x[start:end] += a * 0.045 / max(0.001, np.std(a))
            truth.append([start / 16000, end / 16000, str(s)])
        c.wav(ROOT / f"{n}.wav", c.effect(x[:end], rng, "fan", 10 if trial % 2 else 20, trial % 2))
        c.save(ROOT / f"{n}.truth.json", truth)


def prepare(prefix, index, total):
    from scripts.speaker_lab import features

    with patch.object(features, "ROOT", ROOT):
        for f in sorted(ROOT.glob(prefix + "*.truth.json"))[index::total]:
            check()
            features.prepare(f.name.split(".")[0])


if __name__ == "__main__":
    if sys.argv[1] == "ali":
        ali()
    elif sys.argv[1] == "ns":
        ns()
    else:
        prepare(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]))
