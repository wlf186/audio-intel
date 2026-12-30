"""One-shot new-utterance check. Source meetings are still historical."""
import sys
from collections import defaultdict, Counter
from unittest.mock import patch

import numpy as np
from scipy import signal
from scripts import limited_speaker_round9 as check, round9_fresh as generator
from scripts.speaker_round8.data import D, R, SR, c, norm, load, noise, order, rms
from scripts.speaker_round9 import OUT, save
from scripts.route_speaker_round9 import branch


def cohort():
    used = {norm(t) for f in [*D.glob("*.ref"), *OUT.glob("fresh-*.ref")]
            for _,_,_,t,_ in load(f)}
    groups = Counter()
    for f in sorted(R.glob("*.trans.json"), key=lambda x:order("hold"+x.name)):
        src = f.name.split(".")[0]
        records = load(f)
        clips = defaultdict(list)
        for a,b,s,t in records:
            if 1 <= b-a <= 7 and 3 <= len(norm(t)) <= 30 and norm(t) not in used:
                if sum(l<b and h>a for l,h,_,_ in records) == 1:
                    clips[s].append([a,b,t])
        ids = sorted((s for s in clips if len(clips[s])>=3), key=lambda s:order("confirm"+src+s))
        if len(ids)<4:
            continue
        size = 6 if len(ids)>=6 else 4
        if groups[size]>=12:
            continue
        people = {s:sorted(clips[s],key=lambda q:order("hold"+src+str(q[0])))[:3] for s in ids[:size]}
        for room in (0,1):
            yield f"large-confirm{size}-{groups[size]}-mix0-{room}", src, people, room
        groups[size]+=1


def scene(src, people, mode, room):
    rng = np.random.default_rng(int.from_bytes(order("confirm"+src)[:4],"little"))
    parts, truth, offset = [np.zeros(SR)], [], SR
    for j in range(3):
        for i in rng.permutation(len(people)):
            s = list(people)[i]
            a,b,text = people[s][j]
            y = c.read(R/(src+".wav"),a,b)
            far = i >= len(people)//2
            if far:
                ir = rng.normal(size=4800)*np.exp(-np.arange(4800)/1550)*.025
                ir[0] = 1
                y = signal.fftconvolve(y,ir)[:len(y)]
            level = -44 if far else -24
            truth.append([offset/SR,(offset+len(y))/SR,s,text,level])
            pause = int(SR*rng.uniform(.23,.7))
            parts.extend([y*10**(level/20)/rms(y),np.zeros(pause)])
            offset += len(y)+pause
    x = np.concatenate(parts)
    bg = noise(room,len(x),int.from_bytes(order("confirm"+src)[4:8],"little"))
    return (x+bg*10**(-44/20)).astype("f"),truth


def run():
    check.seal()
    data = list(cohort())
    print(Counter(len(p) for _,_,p,_ in data))
    if sys.argv[1:]==["inventory"]:
        return
    with patch.object(generator, "fresh", lambda: data), patch.object(generator, "scene", scene):
        generator.prepare()
        generator.baseline()
        check.frozen.fresh_decode()
    with check.frozen.sandbox(), patch.object(check.voice, "D", OUT):
        for size in (4,6):
            import gc, torch
            gc.collect()
            torch.cuda.empty_cache()
            files = [n for n,_,p,_ in data if len(p)==size]
            if not files:
                continue
            routes = Counter(branch(c.read(OUT/(n+".wav"))) for n in files)
            assert all(load(OUT / (n + ".denseA")) for n in files)
            print(size,routes)
            if routes["recover"]!=len(files):
                raise ValueError("Must score all unchanged routes, too")
            check.lab.decode(files, "K", "dense")
            with patch.object(check.context,"names",lambda _:files),patch.object(check.voice,"names",lambda _:files):
                check.context.run("confirm",["agc_22_hybrid"])
                check.voice.vectorize("confirm")
                check.check("confirm"+str(size), files, OUT)


if __name__=="__main__":
    run()
