import json
import time
from pathlib import Path

ROOT = Path("tmp/splab4")
OLD = Path("tmp/splab3")


def check():
    if time.time() - float((ROOT / "start").read_text()) > 14400:
        raise TimeoutError()


def load(p):
    return json.loads(p.read_text())


from scripts.speaker_lab.corpus import save as save


def ids(prefix):
    return sorted(f.name.split(".")[0] for f in ROOT.glob(prefix + "*.truth.json"))


def link():
    for folder, pat in [(OLD, "*"), (ROOT.parent / "splab2", "*"), (ROOT.parent / "splab", "R*")]:
        for f in folder.glob(pat + ".truth.json"):
            n = f.name.split(".")[0]
            for x in [f, *folder.glob(n + "*.wav"), folder / (n + ".npz"), OLD / (n + ".frames.npy")]:
                dest = ROOT / x.name
                if x.exists() and not dest.exists():
                    dest.symlink_to(x.resolve())


if __name__ == "__main__":
    link()
