"""Combining complementary gap decisions while leaving V2 tokens untouched."""
from .data import D,R,load,np,norm,c
from .gaps import original
from .score import edit
from functools import lru_cache


@lru_cache(8)
def level(n):
    root=D if (D/(n+".frames.npy")).exists() else R
    x=c.read(root/(n+".wav"))
    p=np.load(root/(n+".frames.npy")).max(1).astype("f")
    power=np.mean(x[:len(x)//160*160].reshape(-1,160)**2,1)
    return p,power,np.quantile(power,.90)


def valid(w):
    text="".join(norm(y) for _,_,y in w)
    return len(text)>=2 and not any(text.count(text[i:i+2])>=3 for i in range(len(text)-1))


def choose(n,views,rule):
    p,power,local=level(n)
    seed=original(n)
    occupied=np.zeros(len(p),bool)
    for l,h,_ in seed:
        occupied[round(l*100):round(h*100)]=True
    selected=[]
    for name in views:
        for row in load(D/(n+"."+name)):
            a,b=round(row["start"]*100),round(row["end"]*100)
            words=[[w["start"],w["end"],w["text"]] for w in row["words"]]
            words=[w for w in words if not occupied[round(w[0]*100):max(round(w[0]*100)+1,round(w[1]*100))].any()]
            if not valid(words) or len(words)*100>9*(b-a):
                continue
            if np.mean(power[a:b])>.06*local or np.mean(p[a:b])<.28:
                continue
            if rule=="agreement":
                # Disallow substitutions in previously accepted supplementary text.
                existing=[w for w in selected if a<=50*(w[0]+w[1])<b]
                if existing:
                    continue
            selected.extend(words)
            occupied[a:b]=True
    return sorted(seed+selected,key=lambda t:t[0])


def anchored(n,base,view):
    """Only insert between matching lexical anchors with unused original time."""
    from difflib import SequenceMatcher
    extra=[]
    for u in load(D/(n+"."+view)):
        a,b=u["start"],u["end"]
        before=[w for w in base if a<=(w[0]+w[1])/2<b and norm(w[2])]
        after=[[w["start"],w["end"],w["text"]] for w in u["words"] if norm(w["text"])]
        if not before or not valid(after):
            continue
        x,y=[[norm(w[2]) for w in track] for track in (before,after)]
        m=SequenceMatcher(None,x,y,autojunk=False)
        if m.ratio()<.45:
            continue
        for op,i,j,l,h in m.get_opcodes():
            if op!="insert" or h-l>8:
                continue
            left=before[i-1][1] if i else a
            right=before[i][0] if i<len(x) else b
            if right-left<.08*(h-l):
                continue
            if i in (0,len(x)) and m.ratio()<.65:
                continue
            for start,end,token in after[l:h]:
                if left<=start<end<=right and not any(g>start and f<end for f,g,_ in base+extra):
                    extra.append([start,end,token])
    return sorted(base+extra,key=lambda w:w[0])
