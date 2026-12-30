"""Stage single-channel probes without unpacking the multichannel archive."""

from pathlib import Path
import re
import tarfile
import time
from unittest.mock import patch

import soundfile as sf
from scripts.speaker_lab import corpus, features

ROOT = Path("tmp/splab2")
BED = ["Bed006", "Bed010", "Bed005", "Bed009", "Bed017"]


def check():
    if time.time() - float((ROOT / "start").read_text()) >= 7200:
        raise TimeoutError("Two hour limit")
    size = 0
    for path in ROOT.iterdir():
        try:
            size += path.stat().st_size
        except FileNotFoundError:
            continue
    if size > 12 * 1024**3:
        raise OSError("Storage limit")


class Following:
    def __init__(self, f):
        self.f = f

    def read(self, n):
        while self.f.tell() + n > min(5241010904, (ROOT / "test.tar.gz").stat().st_size):
            if (ROOT / "test.tar.gz").stat().st_size >= 5241010904:
                break
            check()
            time.sleep(3)
        return self.f.read(n)


def stage():
    annotations = {}
    with (ROOT / "test.tar.gz").open("rb") as f, tarfile.open(fileobj=Following(f), mode="r|gz") as archive:
        for member in archive:
            p = Path(member.name)
            if not member.isfile() or not re.fullmatch("[LMS]_R[0-9]{3}S[0-9]{2}C[0-9]{2}", p.stem):
                continue
            name = p.stem
            if p.suffix == ".rttm":
                turns = []
                for line in archive.extractfile(member).read(2000000).decode().splitlines():
                    fields = line.split()
                    a = float(fields[3])
                    turns.append((a, a + float(fields[4]), fields[7]))
                annotations[name] = turns
            if p.suffix != ".flac":
                continue
            check()
            dest = ROOT / f"{name}.truth.json"
            if dest.exists():
                continue
            turns = annotations[name]
            import io

            if member.size > 600000000:
                raise ValueError(name)
            with sf.SoundFile(io.BytesIO(archive.extractfile(member).read())) as reader:
                assert reader.channels == 8 and reader.samplerate == 16000
                prefix = reader.read(360 * 16000, dtype="float32")[:, 4]
                for s in sorted({t[2] for t in turns}):
                    for j, (a, b) in enumerate(corpus.isolated(turns, s, 360)):
                        corpus.wav(ROOT / f"{name}_{s}_{j}.wav", prefix[round(a * 16000) : round(b * 16000)])
                reader.seek(361 * 16000)
                with sf.SoundFile(ROOT / f"{name}.wav", "w", 16000, 1) as target:
                    for x in reader.blocks(16000 * 15, dtype="float32"):
                        target.write(x[:, 0])
            corpus.save(dest, [(max(0, a - 361), b - 361, s) for a, b, s in turns if b > 361])
            print(name, flush=True)
    assert len(annotations) == 20


def prepare():
    with patch.object(features, "ROOT", ROOT):
        while True:
            check()
            if (
                (ROOT / "Bed017.wav").exists()
                and (ROOT / "Bed017.wav").stat().st_size == 76206722
                and not (ROOT / "Bed017.truth.json").exists()
            ):
                if not (ROOT / "icsi.zip").exists():
                    (ROOT / "icsi.zip").symlink_to((corpus.ROOT / "icsi.zip").resolve())
                with patch.object(corpus, "ROOT", ROOT), patch.object(corpus, "ICSI", BED):
                    corpus.icsi()
            names = sorted(p.name.split(".")[0] for p in ROOT.glob("*.truth.json"))
            for name in names:
                if not (ROOT / f"{name}.npz").exists():
                    features.prepare(name)
            if len(names) == 23:
                return
            time.sleep(8)


if __name__ == "__main__":
    import sys

    (stage if sys.argv[1] == "stage" else prepare)()
