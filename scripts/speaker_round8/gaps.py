"""Only seek evidence in gaps, never rewrite existing words."""
from scipy.ndimage import binary_closing, uniform_filter1d
from .data import D,R,np,load
from scripts.speaker_round7.refine import runs


def original(n):
    path=R/(n+".words.json")
    if path.exists():
        return load(path)
    file=D/(n+".base")
    return [[w["start"],w["end"],w["text"]] for u in load(file if file.exists() else D/(n+".real")) for w in u["words"]]


def candidates(n,mode):
    if mode.startswith("gapunion"):
        return union_vad(n)
    if mode=="gapnoisesparse":
        return sparse(n)
    if mode.startswith("gapsparse"):
        return sparse(n)
    if mode=="gapnoisecontext":
        return channels(n,25)
    if mode.startswith("gapedge"):
        return refine(n)
    if mode.startswith("gapch"):
        return channels(n,30 if mode.endswith("30") else 12)
    if mode.startswith("gapwide"):
        return broad(n)
    p=np.load((D if (D/(n+".frames.npy")).exists() else R)/(n+".frames.npy")).astype("f").max(1)
    clean=uniform_filter1d(p,15)>.35
    mask=binary_closing(clean,structure=np.ones(31))
    for a,b,_ in original(n):
        mask[max(0,round(a*100)-7):round(b*100)+7]=False
    out=[]
    for a,b,_ in runs(np.where(mask,0,-1)):
        if b-a>=78 and np.mean(p[a:b])>.50:
            out.append((max(0,(a-12)/100),min((len(p)-4)/100,(b+12)/100)))
    return out


def broad(n):
    # The occupied intervals are immutable. Group contiguous holes before gating.
    p=np.load((D if (D/(n+".frames.npy")).exists() else R)/(n+".frames.npy")).astype("f").max(1)
    open_frames=np.ones(len(p),bool)
    for a,b,_ in original(n):
        open_frames[max(0,round(a*100)-4):round(b*100)+4]=False
    out=[]
    for a,b,_ in runs(np.where(open_frames,0,-1)):
        evidence=np.flatnonzero(p[a:b]>.35)
        if len(evidence)<62 or b-a<85:
            continue
        l=max(a,a+int(evidence[0])-22)
        h=min(b,a+int(evidence[-1])+42,len(p)-4)
        if h-l<=1200 and len(evidence)>.32*(h-l):
            out.append((l/100,h/100))
    return out


def channels(n,pad):
    p=uniform_filter1d(np.load((D if (D/(n+".frames.npy")).exists() else R)/(n+".frames.npy")).astype("f"),13,axis=0)
    labels=np.where(p.max(1)>.35,p.argmax(1),-1)
    words=original(n)
    spans=[]
    for a,b,k in runs(labels):
        if spans and spans[-1][2]==k and a-spans[-1][1]<50:
            spans[-1][1]=b
        else:
            spans.append([a,b,k])
    out=[]
    for i,(a,b,k) in enumerate(spans):
        if b-a<75 or b-a>1250:
            continue
        l=max(0,a-pad,spans[i-1][1] if i else 0)
        h=min(len(p)-3,b+pad,spans[i+1][0] if i+1<len(spans) else len(p))
        occupied=sum(max(0,min(b,z*100)-max(a,y*100)) for y,z,_ in words)
        if occupied<.15*(b-a):
            out.append((l/100,h/100))
    return out


def refine(n):
    # Recheck only weak islands with missing context or a questionable decode.
    p=np.load((D if (D/(n+".frames.npy")).exists() else R)/(n+".frames.npy")).astype("f").max(1)
    pre=load(D/(n+".gapwet"))
    out=[]
    for a,b in broad(n):
        parts=[item for item in pre if a<(item["start"]+item["end"])/2<b]
        if len(parts)==1 and len(parts[0]["words"])>=.5*(b-a) and parts[0]["end"]-parts[0]["start"]>.9*(b-a):
            continue
        left=max((h for l,h,w in original(n) if h<=a+.05),default=0.)
        right=min((l for l,h,w in original(n) if l>=b-.05),default=(len(p)-4)/100)
        if right-left<=10:
            out.append((left,right))
    return out


def sparse(n):
    """Include under-transcribed islands. Infer boundaries without reference."""
    root=D if (D/(n+".frames.npy")).exists() else R
    p=uniform_filter1d(np.load(root/(n+".frames.npy")).astype("f"),11,axis=0)
    words=original(n)
    spans=[]
    for a,b,k in runs(np.where(p.max(1)>.28,p.argmax(1),-1)):
        if spans and spans[-1][2]==k and a-spans[-1][1]<22:
            spans[-1][1]=b
        else:
            spans.append([a,b,k])
    regions=[]
    for a,b,k in spans:
        if not 85<b-a<900:
            continue
        if sum(len(w) for l,h,w in words if a<=50*(l+h)<b)>3.0*(b-a)/100:
            continue
        regions.append((max(0,a-15)/100,min(len(p)-4,b+18)/100))
    return regions


def union_vad(n):
    from scripts.speaker_round6.local import boost
    from .data import c,SR
    from scipy.signal import butter,sosfilt
    from functools import lru_cache
    from .vad import detect
    path=D/(n+".activity")
    if not path.exists():
        x=c.read(D/(n+".wav"))
        boosted=boost(sosfilt(butter(2,100,fs=SR,btype="highpass",output="sos"),x))
        c.save(path,detect(boosted))
    p=np.load(D/(n+".frames.npy")).astype("f").max(1)
    mask=p>.3
    for a,b in load(path):
        mask[round(a*100):round(b*100)]=True
    y=binary_closing(mask,structure=np.ones(15))
    return [(max(a-8,0)/100,min(b+8,len(p)-4)/100) for a,b,_ in runs(np.where(y,0,-1)) if 80<b-a<1100]
