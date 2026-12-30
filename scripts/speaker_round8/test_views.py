"""Screen only development sets already opened. Paired variants share the same reference."""
from collections import Counter
from .data import D,sys,samples
from .sweep import choose,anchored
from .score import simulated
from .iterate import timeline


def screen(phases):
    files=[n for phase in phases for n,*_ in samples(phase,["mix0"])]
    views=["gapsparseraw","gapwet","gapnoise","gapnoisesparse","gapunionraw","gapunionwet"]
    for mode in views:
        if not all((D/(n+"."+mode)).exists() for n in files):
            continue
        for backup in ["gapwet","gapsparseraw","gapnoise"]:
            if mode==backup:
                continue
            totals=Counter()
            for n in files:
                w=choose(n,[mode,backup],"agreement")
                totals.update(simulated(n,timeline(n,"N"),w))
            print(mode,backup,totals["hit"],totals["text"],totals["edits"])


if __name__=="__main__":
    screen(sys.argv[1:])
