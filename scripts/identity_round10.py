"""Apply identity decisions separately from the R9 content and speaker tracks."""
from collections import Counter
import numpy as np

from scripts.speaker_round10 import (OUT, D, R, load, norm, frames, accept, evidence,
                                     context, words_for, sessions)
from scripts.check_speaker_identity import metrics, word_names


def select(rows, t=.42, g=.2):
    picks = {}
    for e in rows:
        if accept(e,t,.06) and e["gap"].mean()>=g:
            picks.setdefault(e["s"],[]).append(e)
    out = {}
    for candidates in picks.values():
        ranked = sorted(candidates,key=lambda e:e["score"].mean(),reverse=True)
        if len(ranked)>1 and ranked[0]["score"].mean()-ranked[1]["score"].mean()<.05:
            continue
        e = ranked[0]
        out[e["k"]] = e
    return out


def predict(meta, rows, post, group, alias, bound, old, purity=.65, cut=.4, edge=5, keep=.2, local=.45, margin=.12, limit=2500, quiet=.45, reverse=.55, witnesses=10, soft=.10, floor=.25, separation=.05, **kwargs):
    picks = select(rows,**kwargs)
    out = alias.copy()
    p = post.max(1)
    other = post.sum(1)-p
    confidence = p-other
    out[confidence<keep] = ""
    for k,s in bound.items():
        if k not in picks and any(e["s"]==s and j in bound for j,e in picks.items()):
            out[group==k] = ""
    if not any(k in picks and picks[k]["s"]==s for k,s in bound.items()):
        return out
    level = np.quantile(meta[:,6],soft)
    for k,e in picks.items():
        s = e["s"]
        if k in bound and bound[k]!=s:
            continue
        if s in bound.values() or e["score"].min()<.57 or e["ratio"]<.7 or e["votes"]<4:
            continue
        loud = np.median(meta[meta[:,2]==k,6]) > np.quantile(meta[:,6],quiet)
        source = old[group==k]
        if not len(source):
            continue
        idx,count = Counter(source.tolist()).most_common(1)[0]
        if idx<0 or count<purity*len(source) or (count<reverse*(old==idx).sum() and (count<.8*len(source) or e["votes"]<witnesses)):
            continue
        mask = (old==idx)&(group==k)&(post.argmax(1)==k)&(confidence>=cut)&(alias=="")
        active = np.zeros(len(out),bool)
        for i in np.flatnonzero(meta[:,2]==k):
            a,b = meta[i,:2].astype(int)
            if loud and meta[i,6]>np.quantile(meta[:,6],.25):
                continue
            weak = meta[i,6]<=level
            if not meta[i,3] or e["local"][i].min()<(floor if weak else local) or e["margin"][i].mean()<(separation if weak else margin):
                continue
            if b-a>limit:
                tiles = (meta[:,3]==0)&(meta[:,0]>=a)&(meta[:,1]<=b)
                if tiles.sum()<2 or np.median(meta[tiles,6])>np.quantile(meta[:,6],.25):
                    continue
                if e["hits"][tiles].mean()<.7:
                    continue
            active[a+edge:b-edge] = True
        if (mask&active).sum()>=600:
            out[mask&active] = s
    return out


def cache(n,mode="raw",method="center",trial="full"):
    old,ids,new,alt,t,bound,matched = context(n,trial)
    with np.load(OUT/f"{n}.{mode}.npz") as z:
        rows = evidence(**z,omit=trial,method=method)
        meta = z["meta"]
    post = np.load(R/(n+".frames.npy")).astype("f")
    group = frames(t,len(post))
    keys = {e["k"] for e in rows}
    assert all(0<=k<post.shape[1] for k in keys)
    alias = np.full(len(post),"",dtype="U16")
    for a,b,k in matched:
        alias[round(100*a):round(100*b)] = bound[k]
    args = meta,rows,post,group,alias,bound,frames(old,len(post))
    return args,(old,ids,t,bound)


def score_data(n,tracks):
    old,ids,t,bound = tracks
    truth = load(R/(n+".truth.json"))
    people,_,_,_,ref,_ = metrics.table(truth,[])
    ref_id = np.where(ref.sum(0)==1,np.array(people)[ref.argmax(0)],"")
    known = set(load(D/(n+".check"))["V"]["trials"])-{"full"}
    low = np.load(D/(n+".low.npy"))
    words = words_for(n)
    wi = np.array([round((a+b)*50) for a,b,w in words])
    size = np.array([len(norm(w)) for a,b,w in words])
    v,q = [np.array([s or "" for s in word_names(u,m,words)]) for u,m in ((old,ids),(t,bound))]
    anon = np.array(word_names(t,{k:k for a,b,k in t},words))
    base = np.where(v==q,v,"")
    vstats = metrics.identity(metrics.table(truth,old),known,ids)
    valid = wi<len(ref_id)
    ok = valid.copy()
    ok[valid] &= ref_id[wi[valid]]!=""
    return (ref_id,known,wi[ok],size[ok],low[wi[ok]],v[ok],base[ok],anon[ok],
            vstats["named_frames"]-vstats["right_frames"])


def score(out,args,data,trial="full"):
    ref,known,wi,size,low,v,base,anon,vt = data
    group,alias = args[3:5]
    length = min(len(ref),len(out))
    active = (out[:length]!="")&(ref[:length]!="")
    names = out[:length][active]
    actual = ref[:length][active]
    r = Counter()
    for name in np.unique(names):
        y = actual[names==name]
        hit = (y==name).sum()
        r["time"]+=int(len(y)-hit)
        r["correct" if hit*2>len(y) else "wrong"]+=1
        if trial=="full":
            r["fa"]+=int(any(s not in known and 2*f>len(y) for s,f in Counter(y.tolist()).items()))
        elif (y==trial).sum()*2>len(y):
            return Counter(loo=1)
    if trial!="full":
        return Counter(loo=0)
    at = np.minimum(wi,len(out)-1)
    # Existing R9 names follow original interval lookup. Additions require midpoint support.
    names = np.where((base!="")&(out[at]==alias[at]),base,
                     np.where((wi<len(out))&(anon==group[at]),out[at],""))
    actual = ref[wi]
    for prefix,x in [("",names),("v",v),("nine",base)]:
        for key,mask in [("weak",low),("normal",~low)]:
            r[prefix+key] = int(size[mask&(x==actual)].sum())
            r[prefix+key+"Err"] = int(size[mask&(x!="")&(x!=actual)].sum())
    r["vt"] = vt
    r["regress"] = int(r["time"]>vt or r["weakErr"]+r["normalErr"]>r["vweakErr"]+r["vnormalErr"])
    r["addedErr"] = int(size[(names!=base)&(names!="")&(names!=actual)].sum())
    return r


def dev():
    results = {}
    for n in sessions("dev"):
        args,tracks = cache(n)
        data = score_data(n,tracks)
        for cut,edge,keep,local in [(.5,5,.35,0),(.7,10,.35,.1),(.8,20,.5,.2),(.9,25,.65,.25)]:
            out = predict(*args,.7,cut,edge,keep,local)
            r = score(out,args,data)
            results.setdefault((cut,edge,keep,local),Counter()).update(r)
            if cut==.7:
                print(n,[r[k] for k in ("weak","nineweak","normal","ninenormal","weakErr","nineweakErr","time","vt","regress","addedErr")])
    for k,r in results.items():
        print(k,r)


if __name__=="__main__":
    dev()
