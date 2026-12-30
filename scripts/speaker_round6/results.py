"""Aggregate only. No private names, paths or audio in the summary."""
import json
import itertools
import numpy as np
from scripts.speaker_lab.corpus import save
from scripts.speaker_lab.metrics import align, table
from .scenes import MODES
from .report import D, G, summarize


def load(path):
    return json.loads(path.read_text())


def compare(rows):
    rng = np.random.default_rng(620)
    result = {}
    for k in rows[0]:
        vals = [r[k] for r in rows]
        indices = rng.integers(0,len(rows),(2000,len(rows)))
        der = np.array([100*(a[k]['der']-a['V']['der']) for a in rows])
        change = np.array([a[k]['id']['correct']-a['V']['id']['correct'] for a in rows])
        denom = np.array([a['V']['id']['known'] for a in rows])
        result[k] = dict(stats=summarize(vals),
                         delta_der=np.round(np.percentile(der[indices].mean(1),[2.5,97.5]),3).tolist(),
                         delta_recall=np.round(np.percentile(100*change[indices].sum(1)/np.maximum(1,denom[indices].sum(1)),[2.5,97.5]),3).tolist())
    return result


def levels(sim,mode,ids):
    result = {}
    for key in ('V','D'):
        data = [sim[i,mode][key] for i in ids]
        duration,missed,correct,known,found = np.sum([a for d in data for s,a in d['each'].items()
                                                   if not mode.startswith('mixed') or int(s)%8>=4],axis=0)
        result[key] = dict(missed=round(100*missed/duration,2),accuracy=round(100*correct/duration,2),
                           known=int(known),correct=int(found),der=round(100*np.mean([d['der'] for d in data]),2))
    return result


def simulation():
    sim = {(i,k):load(D/f'{i}-{k}.full') for k in MODES for i in range(6)}
    out = {}
    for tag,ids in [('dev',[0,2,4]),('held',[1,3,5]),('all',range(6))]:
        rows = [sim[i,k] for i in ids for k in MODES]
        out[tag] = dict(curve={k:levels(sim,k,ids) for k in MODES},
                        stats={key:summarize([r[key] for r in rows]) for key in rows[0]})
        target = {}
        for key in ('V','D','oracle','E','gain','hp','B','C','A','ACE'):
            selected = []
            for i in ids:
                for k in ['mixed','mixed0','mixed5','mixed_aac','all5','all0','allQuiet']:
                    for s,vals in sim[i,k][key]['each'].items():
                        if k in ['mixed','mixed_aac'] and int(s)%8 not in [4,5,6]:
                            continue
                        if k.startswith('mixed') and int(s)%8<4:
                            continue
                        selected.append(vals)
            target[key] = np.sum(selected,axis=0).tolist()
        out[tag]['target'] = target
    save(D/'simulation.json',out)


def public():
    pub = {}
    for n in sum(G.values(),[]):
        row = load(D/(n+'.pub'))
        row['D'] = load(D/(n+'.rescue'))
        pub[n] = row
    zh = G['chinese']+G['large']+G['small']
    real = zh+G['english']
    sets = dict(zh=zh,big=[n for n in zh if pub[n]['V']['speakers']>=6],real=real,
                en=G['english'],stress=G['stress']+G['mix'])
    save(D/'public.json',{label:compare([pub[n] for n in names]) for label,names in sets.items()})


def private():
    docs = [load(D/f'{s}.private') for s in range(706,711)]
    out = {}
    for mode in ['V','D']:
        rows = [d[mode]['turns'] for d in docs]
        scores = []
        for a,b in itertools.combinations(rows,2):
            grid = table(a,b)[2]
            scores.append(align(grid[1:,1:])[0]/max(1,grid.sum()-grid[0,0]))
        out[mode] = dict(groups=[len(set(s for a,b,s in t)) for t in rows],agreement=round(100*min(scores),2),
                         matches=[[len(d[mode]['groups'][i]['names']) for d in docs] for i in range(2)])
    save(D/'private-summary.json',out)


if __name__=='__main__':
    import sys
    for name in sys.argv[1:]:
        {'simulation':simulation,'public':public,'private':private}[name]()
