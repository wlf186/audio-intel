import time
import hashlib
import json
import urllib.request
from pathlib import Path

root = Path("tmp/splab2")
root.mkdir(exist_ok=True, mode=0o700)
start = root / "start"
if not start.exists():
    start.write_text(str(time.time()))
deadline = float(start.read_text()) + 7200
limit = 6 * 1024**3 - 64 * 1024**2
ledger = root / "bytes"
used = max(
    int(ledger.read_text()) if ledger.exists() else 0,
    sum(
        p.stat().st_size
        for p in root.iterdir()
        if p.name
        in (
            "test.tar.gz",
            "pretrained_eres2netv2.ckpt",
            "Bed006.wav",
            "Bed010.wav",
            "Bed005.wav",
            "Bed009.wav",
            "Bed017.wav",
        )
    ),
)


def fetch(name, url, size):
    global used
    dest = root / name
    for attempt in range(4):
        offset = dest.stat().st_size if dest.exists() else 0
        if offset == size:
            return
        if used + size - offset > limit or time.time() > deadline:
            raise TimeoutError("budget")
        try:
            req = urllib.request.Request(url, headers={"Range": f"bytes={offset}-"} if offset else {})
            with urllib.request.urlopen(req, timeout=35) as r, dest.open("ab") as f:
                if offset and (
                    r.status != 206 or not r.headers.get("Content-Range", "").startswith(f"bytes {offset}-")
                ):
                    raise ValueError("invalid resume")
                while time.time() < deadline and f.tell() < size:
                    chunk = r.read(min(2**20, size - f.tell()))
                    if not chunk:
                        break
                    used += len(chunk)
                    f.write(chunk)
                    if f.tell() // 2**26 != (f.tell() - len(chunk)) // 2**26:
                        ledger.write_text(str(used))
                        print(name, f.tell(), flush=True)
        except Exception as exc:
            print(exc, flush=True)
        finally:
            ledger.write_text(str(used))
        if dest.exists() and dest.stat().st_size == size:
            return
    raise IOError(name)


info = json.loads((Path(__file__).parent / "audio_intel/model_manifest.json").read_text())["models"][0]
name = info["required_files"][0]
url = f"https://www.modelscope.cn/api/v1/models/{info['repository']}/repo?Revision={info['revision']}&FilePath={name}"
fetch(name, url, 71768231)
with (root / name).open("rb") as handle:
    if hashlib.file_digest(handle, "sha256").hexdigest() != info["sha256"][name]:
        raise ValueError("Model verification failed")
(root / ".complete").write_text(info["revision"])
fetch("test.tar.gz", "https://openslr.trmal.net/resources/111/test.tar.gz", 5241010904)
for n, size in zip(
    ["006", "010", "005", "009", "017"], [120283436, 102224344, 126788140, 103184428, 76206722]
):
    fetch(
        "Bed" + n + ".wav",
        "https://groups.inf.ed.ac.uk/ami/ICSIsignals/NXT/Bed" + n + ".interaction.wav",
        size,
    )
