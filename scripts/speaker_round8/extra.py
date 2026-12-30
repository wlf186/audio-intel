"""One cached stage call over independent proposals for the development screen."""
from .data import D,sys,c,samples,load
from .decode import decode,ranges
from .gaps import candidates

def extra(phase,modes):
    pending=[]
    for n,_,kind,_ in samples(phase):
        if kind!="mix0":
            continue
        for mode in modes:
            dest=D/(n+"."+mode)
            if dest.exists():
                continue
            path,base=ranges(D,n)
            if mode not in ("gapwet","gapedgewet","gapsparsewet","gapunionwet"):
                path=D/(n+".wav")
            items=candidates(n,mode)
            if not items:
                c.save(dest,[])
            for a,b in items:
                pending.append(dict(file=str(path),start=a,end=b,name=n,mode=mode,boost=mode in ("gapedge","gapnoise","gapnoisecontext","gapsparseraw","gapnoisesparse","gapunionraw")))
    if pending:
        rows=decode(decode(pending,"transcribe",12),"align",12)
        for n,m in set((q["name"],q["mode"]) for q in rows):
            c.save(D/(n+"."+m),[q for q in rows if q["name"]==n and q["mode"]==m])

if __name__=="__main__":
    extra(sys.argv[1],sys.argv[2:])
