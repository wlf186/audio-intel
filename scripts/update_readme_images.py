"""Pin both READMEs to a published Git commit matching the local artwork."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "docs/assets/readme/images.json"
CDN = "https://gcore.jsdelivr.net/gh/wlf186/audio-intel@"
LOGO = "frontend/public/sandevistan-audio.svg"
IMAGE = re.compile(
    r'(?P<before>src="|!\[[^\n\]]*\]\()'
    rf'(?:{re.escape(CDN)}[a-f0-9]{{40}}/)?'
    rf'(?P<path>{re.escape(LOGO)}|docs/assets/readme/[\w/-]+\.webp)(?=["\)])'
)


def update(commit: str) -> None:
    if not re.fullmatch("[a-f0-9]{40}", commit):
        raise ValueError("Supply the full 40-character commit SHA")
    hashes = {}
    changed = {}
    for name in ("README.md", "README_CN.md"):
        path = ROOT / name
        text = path.read_text(encoding="utf-8")
        images = [m["path"] for m in IMAGE.finditer(text)]
        if len(set(images)) != 8 or LOGO not in images:
            raise ValueError(f"Expected one logo and seven screenshots in {name}")
        for image in images:
            if image in hashes:
                continue
            data = subprocess.check_output(["git", "show", f"{commit}:{image}"], cwd=ROOT)
            if data != (ROOT / image).read_bytes():
                raise ValueError(f"{image} differs from {commit}. Publish the artwork first.")
            hashes[image] = hashlib.sha256(data).hexdigest()
        changed[path] = IMAGE.sub(lambda m: f'{m["before"]}{CDN}{commit}/{m["path"]}', text)
    changed[MANIFEST] = json.dumps({"commit": commit, "sha256": hashes}, indent=2) + "\n"
    for path, text in changed.items():
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8", newline="\n")
            print(path.relative_to(ROOT))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("commit", help="Already published artwork commit, full SHA")
    update(parser.parse_args().commit)
