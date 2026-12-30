"""Diagnostics on development only. No reference-dependent decisions at inference."""
from .data import D,load,samples,norm
from .iterate import combine,timeline
from .score import simulated,edit
from collections import Counter


def main():
    keys=["base","gapwet","gapraw","gapgain","gapwide","gapwidehp","gapedge","gapedgewet",
          "gapchw12","gapchw30","gapchr12","gapchr30","gapnoise","gapnoisecontext"]
    total={k:Counter() for k in keys}
    union=oracle=0
    for n,*_ in samples("dev",["mix0"]):
        allwords={}
        for k in keys:
            if not (D/(n+"."+k)).exists():
                continue
            w=combine(n,k)
            allwords[k]=w
            total[k].update(simulated(n,timeline(n,"N"),w))
        for i,(a,b,s,t,v) in enumerate(load(D/(n+".ref"))):
            if v!=-44:
                continue
            ok=[]
            for k,w in allwords.items():
                text="".join(norm(y) for l,h,y in w if a<=(l+h)/2<b)
                if edit(norm(t),text)<=.2*len(norm(t)):
                    ok.append(k)
            if ok:
                union+=1
                if "gapwet" not in ok:
                    print("opportunity",n,i,ok)
            if n.endswith("-0"):
                text=load(D/(n+".oracle"))[i]["text"]
                oracle+=int(edit(norm(t),norm(text))<=.2*len(norm(t)))
    print("union",union,"oracle+gain first room",oracle)
    for k,c in total.items():
        if c:
            print(k,c["total"],c["text"],c["hit"],c["edits"])


if __name__=="__main__":
    main()
