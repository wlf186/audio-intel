"""Pinned public test data. Keep one microphone per meeting."""

import hashlib
import json
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path("tmp/splab3")
REV = "ba8fd0f034ce185fe4d24f47e53b4b8194795f07"
BASE = "benchmark-datasets/eval_set/240825.1_eval_full_with_GT/MTG/"
HF = "https://huggingface.co/"
MODEL = json.loads((Path(__file__).parent / "audio_intel/model_manifest.json").read_text())["models"][0]


def check():
    if time.time() - float((ROOT / "start").read_text()) >= 14400:
        raise TimeoutError("four hour limit")


def get(url, path, limit):
    check()
    if path.exists():
        return
    tmp = path.with_suffix(path.suffix + ".partial")
    subprocess.run(
        [
            "curl",
            "--fail",
            "--silent",
            "--show-error",
            "--location",
            "--retry-all-errors",
            "--retry",
            "5",
            "--max-filesize",
            str(limit),
            "-C",
            "-",
            "-o",
            str(tmp),
            url,
        ],
        check=True,
    )
    tmp.replace(path)


def notsofar():
    with urllib.request.urlopen(
        HF + "api/datasets/microsoft/NOTSOFAR/tree/" + REV + "/" + BASE.rstrip("/"), timeout=30
    ) as r:
        names = sorted(x["path"].split("/")[-1] for x in json.load(r) if x["type"] == "directory")

    def fetch(n, key):
        return HF + "datasets/microsoft/NOTSOFAR/resolve/" + REV + "/" + BASE + n + "/" + key

    def meta(n):
        p = ROOT / (n + ".meta")
        get(fetch(n, "gt_meeting_metadata.json"), p, 16384)
        return int(json.loads(p.read_text())["NumParticipants"])

    def download(n):
        get(fetch(n, "gt_transcription.json"), ROOT / (n + ".gt"), 2**21)
        get(fetch(n, "sc_meetup_0/ch0.wav"), ROOT / (n + ".wav"), 32 * 2**20)
        print(n, flush=True)

    with ThreadPoolExecutor(5) as pool:
        sizes = dict(zip(names, pool.map(meta, names)))
        target = [n for n in names if sizes[n] >= 6][:36] + [n for n in names if sizes[n] < 6][:12]
        print(len(target), flush=True)
        list(pool.map(download, target))
    (ROOT / "notsofar.json").write_text(json.dumps(target))


def model():
    root = ROOT / "model"
    root.mkdir(exist_ok=True)
    for f in MODEL["required_files"]:
        get(HF + MODEL["repository"] + "/resolve/" + MODEL["revision"] + "/" + f, root / f, 400000000)
        if f in MODEL["sha256"]:
            with (root / f).open("rb") as h:
                if hashlib.file_digest(h, "sha256").hexdigest() != MODEL["sha256"][f]:
                    raise ValueError(f)
    (root / ".complete").write_text(MODEL["revision"])


if __name__ == "__main__":
    if sys.argv[1] == "ali":
        from scripts.speaker_round3.archive import run

        run()
    elif sys.argv[1] == "model":
        model()
    else:
        notsofar()
