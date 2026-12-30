"""Six/seven participant stress regression using fresh utterances from local sessions."""
import hashlib
import sys
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy import signal

from scripts.check_speaker_identity import intersect
from scripts.speaker_recovery.guard import trigger
from scripts.speaker_round8.data import D, R, SR, c, load, order, noise, rms, idle, norm
from scripts.speaker_round8.gaps import original
from scripts.speaker_round8.iterate import combine, timeline
from scripts.speaker_round8.protect import protected
from scripts.speaker_round8.score import metrics, edit, match
from scripts.speaker_round8.search import test
from scripts.speaker_round8.select import bypass
from scripts.speaker_round8_result import strict_merge, paired

MODES = ("mix0","mix5","all0","clean")


def cohort():
    # Exclude previous content independently of its recognition quality.
    used = {norm(t) for pattern in ("dev-*.ref","one-*.ref","two-*.ref","extra-*.ref")
            for file in D.glob(pattern) for _,_,_,t,_ in load(file)}
    if not (D/"extra.results").is_file() or not used:
        raise ValueError("Missing earlier simulation references")
    for file in sorted(R.glob("*.trans.json")):
        n = file.name.split(".")[0]
        rows = load(file)
        clips = defaultdict(list)
        for a,b,s,t in rows:
            if 1<=b-a<=7 and 3<=len(norm(t))<=30 and norm(t) not in used:
                if sum(l<b and h>a for l,h,_,_ in rows)==1:
                    clips[s].append([a,b,t])
        ids = sorted([s for s in clips if len(clips[s])>=3],key=lambda s:order("large"+n+s))
        if 6<=len(ids)<=7:
            yield n, {s:sorted(clips[s],key=lambda r:order(str(r[0])+n))[:3] for s in ids}


def scene(src, people, mode, room):
    rng = np.random.default_rng(int.from_bytes(order("large"+src)[:4],"little"))
    frames, truth = [np.zeros(SR)],[]
    size = SR
    for j in range(3):
        for i in rng.permutation(len(people)):
            s = list(people)[i]
            a,b,t = people[s][j]
            y = c.read(R/(src+".wav"),a,b)
            far = i>=len(people)-3
            if far:
                impulse = rng.normal(size=4800)*np.exp(-np.arange(4800)/1550)*.025
                impulse[0] = 1
                y = signal.fftconvolve(y,impulse)[:len(y)]
            level = -24 if mode=="clean" or (mode.startswith("mix") and not far) else -39 if mode=="mix5" else -44
            truth.append([size/SR,(size+len(y))/SR,s,t,level])
            frames.extend([y*10**(level/20)/rms(y),np.zeros(7200)])
            size += len(y)+7200
    x = np.concatenate(frames)
    bg = noise(room,len(x),int.from_bytes(order("large"+src)[4:8],"little"))
    return (x+bg*10**((-64 if mode=="clean" else -44)/20)).astype("f"),truth


def plan():
    data = list(cohort())
    assert len(data)==31
    code = [*Path("scripts/speaker_round8").glob("*.py"),Path(__file__),
            Path("scripts/speaker_recovery/guard.py"),Path("scripts/check_speaker_identity.py"),
            Path("scripts/speaker_round8_result.py")]
    meta = dict(sources=data,hashes={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in code})
    dest = D/"large.seal"
    if not dest.exists():
        c.save(dest,meta)
    assert load(dest)["hashes"]==meta["hashes"]
    assert list(map(tuple,load(dest)["sources"]))==data


def cases():
    for i,(src,people) in enumerate(load(D/"large.seal")["sources"]):
        for mode in MODES:
            for room in (0,1):
                yield f"large-{i}-{mode}-{room}",src,people,mode,room


def evaluate(n,mode):
    ref = load(D/(n+".ref"))
    truth = [r[:3] for r in ref]
    base = original(n)
    items = load(D/(n+".check"))
    known = set(items["V"]["trials"])-{"full"}
    old,new = timeline(n,"V"),timeline(n,"N")
    row = {"V":test(n,"V",base,truth)}
    if bypass(n):
        row["A"] = row["V"]
        return row
    words = strict_merge(base,combine(n,"adaptive")) if trigger(n) else base
    result = Counter()
    for trial in sorted(known|{"full"}):
        v,q = [{int(k):s for k,s in items[m]["trials"][trial].items()} for m in ("V","N")]
        turns,names = protected(old,new,v,q,"conservative")
        alias = intersect(old,turns,v,names)
        tab = metrics.table(truth,alias)
        if trial!="full":
            grid = tab[2][1:,1:]
            for identity in set(names.values()):
                weights = grid[:,[j for j,k in enumerate(tab[1]) if names.get(k)==identity]].sum(1)
                if 2*weights[tab[0].index(trial)]>weights.sum():
                    result["fa"] += 1
                    break
            continue
        stats = metrics.identity(tab,known,names)
        result.update(n=1,correct=stats["correct"],wrong=stats["accepted"]-stats["correct"],
                      seconds=(stats["named_frames"]-stats["right_frames"])/100,
                      der=100*metrics.separation(metrics.table(truth,turns))["der"])
        labels,lookup,*_ = match(words,turns,truth)
        prior = match(base,old,truth)[0]
        aliases = {tuple(w):v[int(k)] for w,k in zip(base,prior) if int(k) in v}
        for a,b,s,t,db in ref:
            if mode.startswith("mix") and db==-24:
                continue
            toks = [(norm(w[2]),k,aliases.get(tuple(w))) for w,k in zip(words,labels) if a<=(w[0]+w[1])/2<b]
            pred = "".join(w for w,k,m in toks)
            correct = sum(len(w) for w,k,m in toks if lookup[k]==s)
            wrong = any(m is not None and m==names.get(int(k)) and m!=s for w,k,m in toks)
            distance = edit(norm(t),pred)
            ok = distance<=.2*len(norm(t))
            result.update(total=1,covered=int(bool(pred)),text=int(ok),assigned=correct,words=len(pred),
                          chars=len(norm(t)),edits=distance,hit=int(ok and correct>=.90*len(pred) and not wrong))
    row["A"] = dict(result)
    return row


def report():
    from scripts.speaker_round8.gates import compare
    rows = {n:load(D/(n+".result")) for n,*_ in cases()}
    summary = compare(rows,"A")
    del summary["failures"][summary["failures"].index("missing real")]
    summary["interval"] = paired(rows,"A")
    print(summary)
    c.save(D/"large.results",summary)


def run(action,first,part):
    chunk = list(cases())[first*8:(first+3)*8]
    items = [item for item in chunk if not (D/(item[0]+".result")).is_file()]
    if action=="prepare":
        for n,src,people,k,j in items:
            if not (D/(n+".wav")).exists():
                idle()
                x,t = scene(src,people,k,j)
                c.save(D/(n+".ref"),t)
                c.wav(D/(n+".wav"),x)
    elif action=="frames":
        from scripts.speaker_round3 import neural
        from audio_intel.gpu import gpu_lease
        neural.ROOT = D
        neural.check = idle
        for i in range(0,len(items),8):
            idle()
            with gpu_lease():
                neural.run([D/(n+".wav") for n,*_ in items[i:i+8]])
    elif action=="features":
        from scripts.speaker_lab import features
        from scripts.speaker_round8.base import base
        features.ROOT = D
        for n,*_ in items[part::4]:
            idle()
            features.prepare(n)
            base(n,D)
    elif action=="names":
        from scripts.speaker_round8.names import verify
        for n,src,*_ in items[part::4]:
            verify(n,src,D,["V","N"],"check")
    elif action=="decode":
        from scripts.speaker_round8 import decode, recover
        inputs = [(n,src,k,j) for n,src,_,k,j in items]
        with patch.object(decode,"samples",lambda _:inputs):
            decode.run("large","base")
        with patch.object(recover,"samples",lambda _:inputs):
            recover.batch("large",False)
    elif action=="score":
        for n,src,people,k,j in items:
            c.save(D/(n+".result"),evaluate(n,k))
        for n,*_ in chunk:
            if not (D/(n+".result")).is_file():
                raise ValueError("Missing result")
            for ext in (".wav",".enh.wav",".frames.npy",".npz"):
                (D/(n+ext)).unlink(missing_ok=True)
    else:
        raise ValueError(action)


if __name__=="__main__":
    if sys.argv[1]=="plan":
        plan()
    elif sys.argv[1]=="report":
        report()
    else:
        run(sys.argv[1],int(sys.argv[2]),int(sys.argv[3]) if len(sys.argv)>3 else 0)
