import hashlib
import io
import re
import sys
import tarfile
from unittest.mock import patch

import numpy as np
import soundfile as sf

from scripts.speaker_lab import corpus as c
from scripts.speaker_round4.common import ROOT, check, ids, load, save


def chinese():
    with tarfile.open(ROOT / "ali.tgz", "r|gz") as t:
        for m in t:
            check()
            if not m.isfile():
                continue
            n = m.name.split("/")[-1].split(".")[0]
            if not re.fullmatch("[0-9]{8}_L_R[0-9]+S[0-9]+C[0-9]+", n):
                continue
            n = "CN" + n
            if m.name.endswith(".rttm"):
                ref = []
                for line in t.extractfile(m).read().decode().splitlines():
                    w = line.split()
                    a = float(w[3])
                    ref.append([a, a + float(w[4]), w[7]])
                save(ROOT / (n + ".ref"), ref)
            if m.name.endswith(".flac"):
                with sf.SoundFile(io.BytesIO(t.extractfile(m).read())) as r:
                    assert r.samplerate == 16000
                    r.seek(0)
                    c.wav(ROOT / (n + ".reg.wav"), r.read(360 * 16000, dtype="float32")[:, 4])
                    r.seek(361 * 16000)
                    with sf.SoundFile(ROOT / (n + ".wav"), "w", 16000, 1) as dst:
                        for x in r.blocks(480000, dtype="float32"):
                            dst.write(x[:, 0])
    for p in sorted(ROOT.glob("CN*.ref")):
        n = p.stem
        ref = load(p)
        reg = ROOT / (n + ".reg.wav")
        with patch.object(c, "ROOT", ROOT):
            c.enroll(reg, ref, n, 360)
        reg.unlink()
        save(ROOT / (n + ".truth.json"), [[max(0, a - 361), b - 361, s] for a, b, s in ref if b > 361])
    print(ids("CN"))


def devices():
    path = ROOT / "test.tgz"
    with path.open("rb") as f:
        assert hashlib.file_digest(f, "md5").hexdigest() == "45972606dd10d3f7c1c31f27acdfbed7"
    tracks = {}

    def process(key, files):
        if not files:
            return
        devs = sorted(set(d for d, i in files))
        if len(devs) < 2:
            return
        a, b = devs[0], devs[-1]
        ia = sorted(i for d, i in files if d == a)
        ib = sorted(i for d, i in files if d == b)
        use = set(ia[: max(1, min(4, len(ia) // 2))])
        probe = [files[b, i] for i in ib if i not in use]
        if not probe:
            return
        ref = np.concatenate([files[a, i] for i in sorted(use)])
        q = np.concatenate(probe)
        if len(q) < 6 * 16000 or len(ref) < 2 * 16000:
            return
        c.wav(ROOT / f"vp{key}.wav", ref[:160000])
        c.wav(ROOT / f"q{key}.wav", q[:240000])
        tracks[key] = [a, b]

    last = None
    files = {}
    with tarfile.open(path, "r|gz") as t:
        for m in t:
            check()
            if not m.name.endswith(".wav"):
                continue
            tokens = m.name.split("/")[-1].split("_")
            key, i, d = tokens[2:5]
            if key != last:
                process(last, files)
                files = {}
                last = key
            x, sr = sf.read(io.BytesIO(t.extractfile(m).read()), dtype="float32")
            assert sr == 16000
            files[d, i] = x
    process(last, files)
    save(ROOT / "devices.json", tracks)
    print(len(tracks))
    rng = np.random.default_rng(9421)
    names = rng.permutation(sorted(tracks))
    for j, k in enumerate([6, 8, 10, 12] * 4):
        n = f"stress{j:02}"
        selected = names[(np.arange(k) + j * 12) % len(names)]
        pieces = []
        for i, s in enumerate(selected):
            x = c.read(ROOT / f"q{s}.wav")
            for part in np.array_split(x, 3):
                pieces.append((str(s), part if i else part[: [9600, 20800, 44800, 80000][j // 4]]))
                if not i:
                    break
            dst = ROOT / f"{n}_{s}_0.wav"
            if not dst.exists():
                dst.symlink_to(f"vp{s}.wav")
        rng.shuffle(pieces)
        wave = np.zeros(sum(len(x) + 6400 for _, x in pieces), "float32")
        end = 0
        truth = []
        for s, x in pieces:
            a = max(0, end + int(rng.uniform(-0.15, 0.35) * 16000))
            end = a + len(x)
            wave[a:end] += x * 0.05 / max(0.001, x.std())
            truth.append([a / 16000, end / 16000, s])
        c.wav(
            ROOT / f"{n}.wav",
            c.effect(
                wave[:end],
                rng,
                ["fan", "impact", "room", "codec"][j // 4],
                [20, 10, 0, 20][(j + j // 4) % 4],
                j % 2,
            ),
        )
        save(ROOT / f"{n}.truth.json", truth)


def prepare(names):
    from scripts.speaker_lab import features

    features.ROOT = ROOT
    for n in names:
        check()
        if not (ROOT / (n + ".npz")).exists():
            features.prepare(n)


if __name__ == "__main__":
    k = sys.argv[1]
    if k == "devices":
        devices()
    elif k == "chinese":
        chinese()
    else:
        names = load(ROOT / "notsofar.json") if k == "eng" else ids(k)
        if len(sys.argv) > 2 and sys.argv[2] == "gpu":
            from audio_intel.gpu import gpu_lease
            from scripts.speaker_round3 import neural

            neural.ROOT = ROOT
            neural.check = check
            with gpu_lease():
                neural.run(
                    [ROOT / (n + ".wav") for n in names if not (ROOT / (n + ".frames.npy")).exists()]
                )
        else:
            prepare(names[int(sys.argv[2]) :: 3])
