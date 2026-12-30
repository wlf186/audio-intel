"""Offline identity recovery on frozen R9 turns. No service imports at startup."""
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from scripts.speaker_round8.data import D, R, load, norm, idle, c
from scripts.speaker_round8.iterate import timeline
from scripts.speaker_round6.scenes import noise, rms
from scripts.speaker_round3.refine import frames

OUT = Path("tmp/splab10")


def sessions(phase):
    split = load(D/"split.json")[phase]
    return sorted(set(split["real"] + split["sim"]))


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-8)


def views(x, mode):
    if mode == "raw":
        return x
    y = x * (.04 / rms(x))
    if mode == "gain":
        return y.astype("f")
    from scipy.signal import stft, istft
    _, _, z = stft(y, nperseg=512, noverlap=384)
    floor = np.quantile(abs(z), .15, axis=1, keepdims=True)
    mask = np.maximum(.35, 1 - floor / (abs(z)+1e-8))
    return istft(z*mask, nperseg=512, noverlap=384)[1][:len(x)].astype("f")


def encode(clips, mode):
    import torch
    from funasr.models.campplus.utils import extract_feature
    from scripts.speaker_lab.features import model
    from scripts.speaker_round2.encoder import secondary
    nets = [model().model.cuda().eval(), secondary().cuda()]
    groups = defaultdict(list)
    for i, x in enumerate(clips):
        groups[len(x)].append(i)
    result = [None]*len(clips)
    with torch.inference_mode():
        for indices in groups.values():
            for start in range(0, len(indices), 24):
                idx = indices[start:start+24]
                f = extract_feature([torch.from_numpy(views(clips[j], mode).copy()) for j in idx])[0].cuda()
                vectors = np.stack([unit(net(f).cpu().numpy()) for net in nets], 1)
                for j, v in zip(idx, vectors, strict=True):
                    result[j] = v
    return np.stack(result)


def meeting(n,tiles=False):
    from asr.verification import signal_quality
    refs, clips, meta = [], [], []
    for p in sorted(R.glob(n+"_*_*.wav")) + sorted(c.ROOT.glob("R*_M*_*_0.wav"))[:16]:
        x = c.read(p,0,6)
        tag = signal_quality(x)
        if tag in ("short","clipped"):
            continue
        refs.append(("absent-" if p.parent == c.ROOT else "")+p.stem.split("_")[-2])
        clips.append(x)
    x = c.read(R/(n+".wav"))
    post = np.load(R/(n+".frames.npy")).astype("f")
    return collect(refs,clips,x,post,timeline(n,"N"),tiles)


def collect(refs,clips,x,post,turns,tiles=True):
    meta = []
    for a,b,k in turns:
        size = min(48000, int((b-a)*16000/8000)*8000)
        if size < 16000:
            continue
        lo = round(8000*(a+b))-size//2
        clip = x[lo:lo+size]
        if len(clip)!=size or rms(clip)<1e-5:
            continue
        p = post[lo//160:(lo+size)//160]
        meta.append([round(a*100),round(b*100),k,size/16000,p[:,k].mean(),
                     (p.sum(1)-p[:,k]).mean(),rms(clip)])
        clips.append(clip)
        if tiles and b-a>9:
            for left,right in tiles_for(a,b):
                lo = round(8000*(left+right))-24000
                extra = x[lo:lo+48000]
                if len(extra)==48000:
                    # Zero marks diagnostics only, never an extra vote.
                    meta.append([round(100*left),round(100*right),k,0,0,0,rms(extra)])
                    clips.append(extra)
    return dict(refs=refs,meta=meta),clips


def tiles_for(a,b):
    edges = np.linspace(a,b,1+int((b-a)//3))
    return zip(edges[:-1],edges[1:])


def devices(phase):
    keys = sorted(load(R/"devices.json"))
    assert len(keys)==240
    i = ["dev","one","two"].index(phase)
    return np.random.default_rng(10101).permutation(keys)[80*i:80*i+80]


def pair(people,db,swap):
    clips = []
    for i,s in enumerate(people):
        ref,q = c.read(R/f"vp{s}.wav",0,5),c.read(R/f"q{s}.wav",0,9)
        if db<90:
            room = i%2
            ref = ref + noise(room,len(ref),int(s)+1000)*rms(ref)*10**(-db/20)
            q = q + noise(room^swap,len(q),int(s)+9000)*rms(q)*10**(-db/20)
        clips.extend([ref.astype("f"),*np.split(q.astype("f"),3)])
    return dict(refs=people),clips


def prepare(phase,mode):
    from audio_intel.gpu import gpu_lease
    import torch
    for n in sessions(phase)+([] if mode=="tile" else [f"{phase}-{db}-{swap}" for db,swap in conditions()]):
        path = OUT/f"{n}.{mode}.npz"
        if path.exists():
            continue
        idle()
        start = time.monotonic()
        if n.startswith(phase+"-"):
            _,db,swap = n.split("-")
            data,clips = pair(devices(phase),int(db),int(swap))
        else:
            data,clips = meeting(n,mode=="tile")
        with gpu_lease():
            vectors = encode(clips,"raw" if mode=="tile" else mode)
        if sum(p.stat().st_size for p in OUT.glob("*"))+vectors.nbytes+1048576>=640*1024**2:
            raise RuntimeError("lab limit")
        with path.with_suffix(".part").open("wb") as f:
            np.savez(f,v=vectors,**data)
        path.with_suffix(".part").replace(path)
        print(n,vectors.shape,round(time.monotonic()-start,2),torch.cuda.max_memory_allocated()//2**20)


def conditions():
    return [(99,0),(5,0),(5,1),(0,0),(0,1)]


def evidence(refs, v, meta, omit=None, method="plain"):
    names = sorted(set(refs)-{omit})
    if len(names)<2:
        return []
    groups = [v[:len(refs)][refs==s] for s in names]
    gallery = unit(np.stack([g.mean(0) for g in groups]))
    probes = v[len(refs):]
    if method=="center":
        background = gallery.mean(0)*.65
        gallery = unit(gallery-background)
        probes = unit(probes-background)
    scores = np.einsum("imd,jmd->imj",probes,gallery)
    out = []
    for k in np.unique(meta[:,2]):
        idx = np.where((meta[:,2]==k)&(meta[:,3]>=2)&(meta[:,5]<.25))[0]
        if len(idx)<2:
            continue
        quality = meta[idx,4] - meta[idx,5]+.18*meta[idx,3]
        idx = idx[np.argsort(-quality)[:16]]
        center = unit(probes[idx].mean(0))
        score = np.einsum("md,jmd->mj",center,gallery)
        j = int(score.mean(0).argmax())
        gap = score[:,j]-np.delete(score,j,axis=1).max(1)
        hits = (scores.argmax(2)==j).all(1)&(scores[:,:,j].min(1)>=.25)
        support = hits[idx].sum()
        ref = np.median((groups[j]*center).sum(2),0)
        other = np.delete(gallery,j,axis=0)
        risk = (other*gallery[j]).sum(2).mean(1).max()
        out.append(dict(k=int(k),s=str(names[j]),score=score[:,j],gap=gap,hits=hits,
                        votes=support,ratio=support/len(idx),ref=ref,risk=risk,
                        local=scores[:,:,j],margin=scores[:,:,j]-np.delete(scores,j,axis=2).max(2)))
    return out


def accept(e,t=.45,g=.10,r=.5):
    return (e["score"].min()>=t and e["gap"].min()>=g and e["votes"]>=2 and
            e["ratio"]>=r and e["risk"]<.72 and e["ref"].min()>=.30)


def context(n,trial="full"):
    from scripts.speaker_round8.protect import protected
    from scripts.check_speaker_identity import intersect
    trials = load(D/(n+".check"))
    ids,alt = [{int(k):s for k,s in trials[m]["trials"][trial].items()} for m in ("V","N")]
    old,new = [timeline(n,m) for m in ("V","N")]
    t,bound = protected(old,new,ids,alt,"conservative")
    return old,ids,new,alt,t,bound,intersect(old,t,ids,bound)


def words_for(n):
    path = Path("tmp/splab9/refresh")/(n+".real")
    chunks = load(path if path.exists() else D/(n+".real"))
    return [[w["start"],w["end"],w["text"]] for chunk in chunks for w in chunk["words"]]


def baseline(n, show=False):
    from scripts.check_speaker_identity import metrics, word_names
    old,ids,new,alt,t,bound,matched = context(n)
    truth = load(R/(n+".truth.json"))
    people,_,_,_,ref,_ = metrics.table(truth,[])
    known = set(load(D/(n+".check"))["V"]["trials"])-{"full"}
    active = np.where(ref.sum(0)==1,ref.argmax(0),-1)
    low = np.load(D/(n+".low.npy"))
    words = words_for(n)
    result = Counter()
    for label,turns,names in [("v",old,ids),("nine",matched,bound)]:
        q = metrics.identity(metrics.table(truth,turns),known,names)
        result.update({label+s:q[s] for s in ("known","accepted","correct","fa")})
        result[label+"time"] = q["named_frames"]-q["right_frames"]
    for (a,b,w),x,y in zip(words,word_names(old,ids,words),word_names(t,bound,words),strict=True):
        i = round(50*(a+b))
        if i>=len(active) or active[i]<0:
            continue
        who = people[active[i]]
        for key,s in [("v",x),("nine",x if x==y else None)]:
            if s is not None:
                result[key+("weak" if low[i] else "normal")+("OK" if s==who else "Err")]+=len(norm(w))
        if low[i]:
            result["weak"]+=len(norm(w))
            if who in known:
                result["eligible"]+=len(norm(w))
                if who not in ids.values():
                    result["missing"]+=len(norm(w))
    if show:
        print(n,known-set(ids.values()),result["vweakErr"],result["nineweakErr"],
              result["vnormalErr"],result["ninenormalErr"],result["missing"])
        with np.load(OUT/f"{n}.raw.npz") as z:
            for e in evidence(**z):
                if e["s"] not in ids.values():
                    print(e["k"],e["s"],e["score"].round(2),e["gap"].round(2),e["votes"],round(e["ratio"],2),accept(e))
    return result


def pairs(phase,mode,method="plain"):
    from asr.verification import decide
    for db,swap in conditions():
        with np.load(OUT/f"{phase}-{db}-{swap}.{mode}.npz") as z:
            data = z["v"].reshape(80,4,2,-1)
            refs = z["refs"]
        with np.load(OUT/f"{phase}-{db}-{swap}.raw.npz") as z:
            base = z["v"].reshape(80,4,2,-1)
        for start in range(0,80,20):
            g = slice(start,start+20)
            items = [(dict(id=s,name=s),x,x[None],True) for s,x in zip(refs[g],base[g,0,0])]
            for i,s in enumerate(refs[g]):
                v = np.concatenate([data[g,0],data[start+i,1:]])
                meta = np.array([[j*300,(j+1)*300,0,3,1,0] for j in range(3)])
                for omit in (None,s):
                    hit,_ = decide(list(base[start+i,1:,0]),None,[p for p in items if p[0]["id"]!=omit])
                    e = evidence(refs[g],v,meta,omit,method)[0]
                    yield db,swap,s,omit,hit and hit["person_id"],e


def screen(phase,mode,method):
    results = defaultdict(Counter)
    for db,swap,s,omit,old,e in pairs(phase,mode,method):
        for t in (.4,.45,.5,.55,.6,.65,.7):
            new = old or (e["s"] if accept(e,t) else None)
            r = results[t]
            r["base"]+=int(old==s)
            r["base_err"]+=int(old is not None and old!=s)
            r["ok"]+=int(new==s)
            r["wrong"]+=int(new is not None and new!=s and not omit)
            r["fa"]+=int(omit is not None and new is not None)
    for t,q in results.items():
        print(mode,method,t,dict(q))


def main():
    action,*args = sys.argv[1:]
    if action=="base":
        total = Counter()
        for phase in ["dev","one","two"]:
            rows = [baseline(n,phase=="dev") for n in sessions(phase)]
            total.update(sum(rows,Counter()))
        print(total)
    elif action=="screen":
        for mode in args:
            for method in ("plain","center"):
                screen("dev",mode,method)
    else:
        prepare(action,*args)


if __name__=="__main__":
    main()
