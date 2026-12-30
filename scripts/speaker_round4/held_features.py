import sys
import time

from scripts.speaker_round4.common import ROOT, check, ids, load
from scripts.speaker_round4.extract import features, run

if __name__ == "__main__":
    features.ROOT = ROOT
    for prefix in sys.argv[1:]:
        names = load(ROOT / "notsofar.json") if prefix == "eng" else ids(prefix)
        for n in names:
            while not (ROOT / (n + ".npz")).exists():
                check()
                time.sleep(5)
            run(n, False)
