"""Compare extra cold gap decoding alone with the full V2 cost on a short trigger."""
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

from scripts.speaker_recovery import timing
from scripts.speaker_recovery.followup import examples
from scripts.speaker_recovery.guard import trigger
from scripts.speaker_round8 import recover
from scripts.speaker_round8.data import D, c, idle


def main():
    from scripts.speaker_round4 import timing as old
    n, src, _, room = next(examples())
    assert trigger(n)
    target = D/"short.cost"
    if target.exists():
        print(target.read_text())
        return
    idle()
    sources = old.sources
    with patch.object(old,"sources",lambda _: sources(src)), patch.object(timing,"R",D):
        baseline = timing.measure(n,"V")
    # No cached supplemental decodes. Reuse existing V2 enhanced audio, words
    # and frame detections, so the added cost excludes a second diarization.
    with TemporaryDirectory(dir=D) as root:
        for ext in (".npz",".wav",".enh.wav"):
            (Path(root)/(n+ext)).symlink_to((D/(n+ext)).resolve())
        with patch.object(recover,"D",Path(root)), patch.object(recover,"samples",lambda _: [(n,src,"mix0",room)]):
            idle()
            start = monotonic()
            recover.batch("extra",False)
            cost = monotonic()-start
    result = dict(name=n, baseline=baseline, extra_decode=cost, overhead=100*cost/baseline["elapsed"])
    c.save(target,result)
    print(result)


if __name__=="__main__":
    main()
