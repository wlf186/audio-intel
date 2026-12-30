"""Recompute the extra VAD and only the changed CAM++ windows."""
from .gain import extra_regions
import sys
import json
import numpy as np
from scripts.speaker_round5.private import get_records
from .run import D,R,c,f,merge_regions,cluster,refs,a,patch,evaluate_row,reference,pipeline,idle
from asr import verification as v
from asr.enhancement import enhanced_speech_regions


def rerun(store,z):
    old = [dict(start=float(u),end=float(w)) for u,w in z['vad']]
    updated = merge_regions(old,extra_regions(store))
    desc = f.speaker_windows(store,updated)
    lookup = {tuple(pair):i for i,pair in enumerate(z['bounds'])}
    todo = [w for w in desc if tuple(w[:2]) not in lookup]
    new = iter(f.windows(store,todo)) if todo else iter([])
    raw = np.stack([z['raw'][lookup[tuple(w[:2])]] if tuple(w[:2]) in lookup else next(new) for w in desc])
    return dict(raw=raw,bounds=np.array([w[:2] for w in desc]),vad=np.array([[r['start'],r['end']] for r in updated]))


def public(n):
    dest = D/(n+'.rescue')
    if dest.exists():
        return
    idle()
    z = dict(np.load(R/(n+'.npz')))
    path = R/(n+'.wav')
    with f.store(path) as store:
        zd = rerun(store,z)
    x = c.read(path)
    wet = R/(n+'.enh.wav')
    y = c.read(wet) if wet.exists() else None
    with patch.object(a,'embedding',lambda x:np.ones(1)):
        templates = refs(n)[:3]
    start = 101 if n.startswith('MTG') else 361 if n.startswith('R') else 0
    row = cluster(x,zd,'V')
    stats = evaluate_row(row,reference(n),x,y,templates,'D',{},start)
    stats['turns'] = row['turns']
    c.save(dest,stats)
    print(n,flush=True)


def private(base,database,*jobs):
    idle()
    docs = get_records(base,jobs,database)
    root = docs[0][0]
    path = root/'playback.wav'
    wet = root/'enhanced.wav'
    x = c.read(path)
    with f.store(path) as store:
        regions = merge_regions(pipeline.run_vad(store,16000),enhanced_speech_regions(wet))
        desc = f.speaker_windows(store,regions)
        z = dict(raw=f.windows(store,desc),bounds=np.array([w[:2] for w in desc]),
                 vad=np.array([[r['start'],r['end']] for r in regions]))
        zd = rerun(store,z)
    for seed in range(706,711):
        idle()
        out = {}
        for k,features in [('V',z),('D',zd)]:
            row = cluster(x,features,'V',seed)
            out[k] = dict(turns=row['turns'],groups=[])
            for _,_,people in docs:
                with patch.object(v,'save_analysis',lambda *_:None):
                    matches,status = v.verify(f.model(),people,x,row['turns'],wet,row['excluded'])
                out[k]['groups'].append(dict(names={s:m['name'] for s,m in matches.items()},why=status['decisions']))
        c.save(D/f'{seed}.private',out)
        print(seed,flush=True)


if __name__=='__main__':
    if sys.argv[1]=='private':
        private(*sys.argv[2:])
    else:
        g = json.loads((R/'split.json').read_text())['groups']
        names = sum([g[k] for k in ['chinese','large','small','english','stress','mix']],[])
        for n in names[int(sys.argv[1])::int(sys.argv[2])]:
            public(n)
