"""Development only. Rank insertion policies without changing reference words."""
from .data import D,load,samples
from .sweep import choose
from .iterate import timeline,combine
from .score import simulated
from collections import Counter


def report():
    allnames=[n for n,*_ in samples("dev",["mix0"])]
    for k in ["gapwet","gapraw","gapwide","gapgain","gapedge","gapedgewet","gapnoise","gapnoisecontext",
              "gapchw12","gapchr12","gapchw30","gapchr30"]:
        if not all((D/(n+"."+k)).exists() for n in allnames):
            continue
        for first in [True,False]:
            if first and k=="gapwet":
                continue
            views=[k,"gapwet"] if first else ["gapwet",k]
            total=Counter()
            for n in allnames:
                w=choose(n,views,"agreement")
                t=timeline(n,"N")
                total.update(simulated(n,t,w))
            print(*views,total["hit"],total["text"],total["edits"])


if __name__=="__main__":
    report()
