"""Small deterministic ablations on shared alignments."""
from collections import Counter,defaultdict
from scipy.ndimage import uniform_filter1d
from .data import D,R,np,load,sys,samples,norm
from .gaps import original
from .score import real,simulated,energy,runs,edit


def combine(n,k):
    words=original(n)
    if k=="adaptive":
        from .select import bypass,path,profile
        from .sweep import choose
        if bypass(n) or profile(n)[0]<15:
            return words
        return choose(n,[path(n),"gapwet"],"agreement")
    if k=="guard":
        from .sweep import choose
        return choose(n,["gapwet"],"agreement")
    if k=="base":
        return words
    extra=[]
    for item in load(D/(n+"."+k)):
        new=[[w["start"],w["end"],w["text"]] for w in item["words"]]
        a,b=item["start"],item["end"]
        if not new or (not k.startswith("gapch") and any(h>a+.12 and l<b-.12 for l,h,w in words)):
            continue
        valid=[u for u in new if u[1]>=u[0] and not any(h>u[0] and l<u[1] for l,h,w in words)]
        if len(valid)>=2 and len(valid)<=9*(b-a):
            extra.extend(valid)
    return sorted(words+extra,key=lambda w:w[0])


def timeline(n,mode):
    row=load(D/(n+".v2"))
    if mode=="V":
        return row["turns"]
    root=D if (D/(n+".frames.npy")).exists() else R
    p=uniform_filter1d(np.load(root/(n+".frames.npy")).astype("f"),11,axis=0)
    return [[a/100,b/100,k] for a,b,k in runs(np.where(p.max(1)>.35,p.argmax(1),-1))] or row["turns"]


def screen(phase):
    out=defaultdict(Counter)
    for n,_,kind,room in samples(phase):
        for k in ["base","gapgain","gapwet","gapraw"]:
            if not (D/(n+"."+k)).exists():
                continue
            w=combine(n,k)
            for mode in ("V","N"):
                t=timeline(n,mode)
                out[kind,room,k,mode].update(simulated(n,t,w))
    for k,c in out.items():
        if k[2]=="base" or k[3]=="N":
            print(*k,*(c[s] for s in ("total","covered","text","hit","edits","chars","assigned","words")))
    for n in load(D/"split.json")[phase]["real"]:
        if not (R/(n+".words.json")).exists() and not (D/(n+".real")).exists():
            continue
        energy(n)
        print(n,[real(n,timeline(n,m))[1].tolist() for m in ("V","N")])


if __name__=="__main__":
    screen(sys.argv[1])
