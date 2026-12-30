"""Shared frozen decodes and independent frame predictions."""
import json
import sys
import sqlite3
import time
from pathlib import Path

D = Path("tmp/splab7")
R = Path("tmp/splab4")
S = Path("tmp/splab6")
MODES = ("mixed0", "mixed5", "all0", "all5")


def cases(phase):
    return [f"{i}-{k}" for i in range(int(phase == "held"), 6, 2) for k in MODES]


def idle():
    with sqlite3.connect("file:data/audio_intel.sqlite3?mode=ro", uri=True) as db:
        while db.execute("select 1 from jobs where state in ('queued','running','cancelling') limit 1").fetchone():
            time.sleep(4)
    if sum(p.stat().st_size for p in D.rglob("*") if p.is_file()) > 480*1024**2:
        raise RuntimeError("Storage limit")


def prepare(phase, kind):
    from scripts.speaker_round6.scenes import scene, c
    if kind == "frames":
        from scripts.speaker_round3 import neural
        from audio_intel.gpu import gpu_lease
        root = Path("tmp/splab3/model").resolve()
        if not (D/"model").exists():
            (D/"model").symlink_to(root)
        assert (D/"model").resolve() == root
        neural.ROOT = D
        neural.check = idle
    else:
        from scripts.speaker_round4 import words
        words.ROOT = D
        words.check = idle
    for n in cases(phase):
        if (D/(n+(".frames.npy" if kind=="frames" else ".words.json"))).exists():
            continue
        idle()
        i, k = n.split("-")
        path = D/(n+".wav")
        try:
            c.wav(path, scene(int(i), k)[0])
            if kind == "frames":
                with gpu_lease():
                    neural.run([path])
            else:
                words.run(n)
                verify_outputs()
        finally:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    prepare(*sys.argv[1:])


def verify_outputs():
    """Keep an immutable transcript digest instead of redundant ASR sandbox files."""
    import hashlib
    from scripts.speaker_lab.corpus import save

    def digest(value):
        return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()

    known = {digest(json.loads(p.read_text())):p.name.split(".")[0] for p in D.glob("*.words.json")}
    jobs = D/"db/jobs"
    if jobs.is_symlink() or jobs.resolve()!=D.resolve()/"db/jobs":
        raise RuntimeError("Unexpected sandbox")
    for path in jobs.glob("tmp*/output/transcript.json"):
        if path.resolve()!=D.resolve()/path.relative_to(D):
            raise RuntimeError("Unexpected output")
        result = json.loads(path.read_text())
        words = [[w["start"],w["end"],w["text"]] for s in result["segments"] for w in s["words"]]
        n = known[digest([w for w in words if w[1]>w[0]])]
        assert result["text"]=="".join(s["text"] for s in result["segments"])
        save(D/(n+".frozen"),dict(text=digest(result["text"]),words=digest(words),count=len(words)))
        for name in ("playback.wav","transcript.vtt","transcript.srt","transcript.txt","transcript.json"):
            (path.parent/name).unlink(missing_ok=True)
        path.parent.rmdir()
        path.parent.parent.rmdir()


if __name__=="__main__":
    verify_outputs()
    prepare(*sys.argv[1:])
