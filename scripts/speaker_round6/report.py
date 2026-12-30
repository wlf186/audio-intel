"""All percentages use paired sessions, with unknown trials scored separately."""
import json
from collections import Counter
from pathlib import Path

D = Path('tmp/splab6')
G = json.loads(Path('tmp/splab4/split.json').read_text())['groups']


def summarize(rows):
    if not rows:
        return []
    total = Counter()
    for r in rows:
        total.update(r['id'])
    wr = (total['named_frames']-total['right_frames'])/100
    return [len(rows),round(100*sum(r['der'] for r in rows)/len(rows),2),
            round(sum(r['missed'] for r in rows),1),round(sum(r['false_alarm'] for r in rows),1),
            sum(r['found'] for r in rows),total['correct'],total['known'],total['accepted']-total['correct'],total['fa'],total['unknown'],round(wr,2)]


def groups():
    pub = {p.stem:json.loads(p.read_text()) for p in D.glob('*.pub')}
    sim = {p.stem:json.loads(p.read_text()) for p in D.glob('*.full')}
    for subset in ['dev','held']:
        yield subset,[r for n,r in sim.items() if int(n[0])%2==int(subset=='held')]
    for k,ns in dict(zh=G['chinese']+G['large']+G['small'],en=G['english'],stress=G['stress']+G['mix']).items():
        yield k,[pub[n] for n in ns if n in pub]


if __name__=='__main__':
    for k,rows in groups():
        if rows:
            print(k)
            for key in rows[0]:
                print(key,*summarize([r[key] for r in rows]))
