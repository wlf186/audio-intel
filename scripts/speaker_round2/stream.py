"""Precompute anonymous acoustic evidence, before opening the test scores."""

import time
from scripts.speaker_round2.acoustics import ROOT, check, measure

if __name__ == "__main__":
    done = set()
    while len(done) < 23:
        check()
        for path in sorted(ROOT.glob("*.npz")):
            if path.stem not in done:
                measure(path.stem, ["A", "B", "new"])
                done.add(path.stem)
        time.sleep(4)
