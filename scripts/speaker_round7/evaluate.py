"""Paired scoring with a shared pre-review clustering and unchanged V2 verification."""
import hashlib
import json
import re
import sys
from unittest.mock import patch

import numpy as np

from asr.speaker_index import SpeakerIndex
from scripts.speaker_round6 import run as lab
from scripts.speaker_lab import metrics
from .prepare import D, R, S, cases, idle
from .refine import cross, split, runs

GROUPS = json.loads((R/"split.json").read_text())


def proposals(x,z,p,arms,seed=706):
    original = []
    def capture(v,l,w):
        original.append(l.copy())
        return lab.review(v,l,w)
    def replay(v,l,w):
        return split(v,original[0],w)
    def cluster(review):
        with patch.object(lab.v,"review_clusters",review):
            return lab.a.cluster(x,lab.native(z),"B",seed)[0]
    base = cluster(capture)
    alt = cluster(replay) if any("A" in k for k in arms) and 120<=len(z["raw"])<2048 else base
    out = {}
    for k in arms:
        row = alt if "A" in k else base
        out[k] = cross(row,z,p) if "B" in k else row
    return out


def attributes(words, truth, turns, names, x, weak):
    idx = SpeakerIndex([dict(start=a,end=b,speaker=str(s)) for a,b,s in turns])
    labels = [idx.speaker_at(a,b) for a,b,w in words]
    pred = [[a,b,str(names.get(int(k),"anon-"+k))] for (a,b,w),k in zip(words,labels)]
    people,ids,grid,_,ref,_ = metrics.table(truth,pred)
    _,assign = metrics.align(grid[1:,1:])
    active = np.where(ref.sum(0)==1,ref.argmax(0),-1)
    low = np.zeros(len(active),bool)
    if weak is None:
        spans = runs(active)
        rms = [float(np.mean(x[a*160:b*160]**2)) for a,b,s in spans]
        for (a,b,s),r in zip(spans,rms):
            low[a:b] = r<=np.quantile(rms,.25)
    else:
        low = np.isin(active,[i for i,s in enumerate(people) if s in weak])
    counts = np.zeros((2,5),int)
    for (a,b,w),(_,_,k) in zip(words,pred):
        i = round(50*(a+b))
        s = active[i]
        if s<0:
            continue
        size = len(re.findall(r"[\u3400-\u9fffA-Za-z0-9]",w))
        named = not k.startswith("anon-")
        counts[int(low[i])] += size*np.array([1,assign.get(ids.index(k))!=s,
                                               named and k==people[s],named and k!=people[s],not named])
    return counts.tolist()


def simulated(n,z):
    i,k = n.split("-")
    signal,meta = lab.scene(int(i),k)
    path,wet = D/(n+".raw.wav"), D/(n+".wet.wav")
    try:
        lab.c.wav(path,signal)
        x = lab.c.read(path)
        with lab.f.store(path) as audio:
            vad = lab.pipeline.run_vad(audio,16000)
        rep = lab.enhance_independent(path,wet,vad,lambda *_:None,lambda *_:None,
              speech_enhancement=True,background_denoise=True,
              speech_enhancement_strength=1.5,background_denoise_strength=.9)
        assert "fallback" not in rep["reason"]
        assert np.array_equal(z["vad"],[[s["start"],s["end"]] for s in rep.get("speech_regions",vad)])
        y = lab.c.read(wet) if rep["status"]=="applied" else None
    finally:
        path.unlink(missing_ok=True)
        wet.unlink(missing_ok=True)
    weak = {s for a,b,s in meta["turns"] if k.startswith("all") or int(s)%8>=4}
    return x,y,meta["turns"],lab.virtual(int(i)),weak


def evaluate(n,arms):
    dest = D/(n+".scores")
    if dest.exists():
        return
    idle()
    sim = n[0].isdigit()
    with np.load((S if sim else R)/(n+".npz")) as data:
        z = dict(data)
    src = D if sim else R
    p = np.load(src/(n+".frames.npy"))
    path = src/(n+".words.json")
    words = json.loads(path.read_text()) if path.exists() else []
    if sim:
        x,y,truth,templates,weak = simulated(n,z)
    else:
        x = lab.c.read(R/(n+".wav"))
        wet = R/(n+".enh.wav")
        y = lab.c.read(wet) if wet.exists() else None
        truth,templates,weak = lab.reference(n),lab.refs(n)[:3],None
    start = 101 if n.startswith("MTG") else 361 if n.startswith("R") else 0
    cache,seen,result = {},{},{}
    for k,row in proposals(x,z,p,arms).items():
        key = str(row["turns"])
        if key not in seen:
            saved = []
            def predict(*args):
                val = lab.match.predict(*args)
                saved.append(val[0])
                return val
            with patch.object(lab,"predict",lambda clips,entries,extra,mode: predict(
                    {g:(v[0],v[1],[]) for g,v in clips.items()},entries,{},None)):
                score = lab.evaluate_row(row,truth,x,y,templates,"V",cache,start)
            if words:
                score["chars"] = attributes(words,truth,row["turns"],saved[0],x,weak)
                score["sha"] = hashlib.sha256(path.read_bytes()).hexdigest()
            seen[key] = score
        result[k] = seen[key]
    lab.c.save(dest,result)
    print(n,[round(s["der"],3) for s in result.values()],flush=True)


if __name__=="__main__":
    phase = sys.argv[1]
    dev = phase=="dev"
    names = sum(GROUPS["development"] if dev else GROUPS["groups"].values(),[])
    arms = ["V","A","B","AB"] if dev else ["V",(D/"winner").read_text().strip()]
    if "public" in sys.argv:
        names = names[int(sys.argv[3])::5]
    with patch.object(lab.a,"embedding",lambda x:np.ones(1)):
        for n in (names if "public" in sys.argv else names + cases(phase)):
            import fcntl
            with (D/(n+".lock")).open("a") as lock:
                fcntl.flock(lock,fcntl.LOCK_EX)
                evaluate(n,arms)
    if "public" in sys.argv:
        sys.exit(0)
    from .report import report
    report(phase,names,cases(phase),arms)
