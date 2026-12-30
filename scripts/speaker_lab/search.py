"""Successive screening on fictional identities, then one sealed comparison."""
import hashlib
import itertools
import json
import random
import sys
from pathlib import Path
import time
from unittest.mock import patch

import numpy as np
from asr import verification
from scripts.speaker_lab import metrics
from scripts.speaker_lab.corpus import ROOT, ICSI, save
from scripts.speaker_lab.evaluate import fit
from scripts.speaker_lab.stage import check

BASE = [('A', .78), ('B', .78)]
METHODS = [('C', .78), ('D', .65), ('D', .9), ('E', .32), ('E', .44), ('F', .32), ('F', .44), ('E', .56), ('E', .65), ('F', .56), ('F', .65)]
GRID = random.Random(403).sample(list(itertools.product(
    np.linspace(.30, .70, 9).tolist(), [.03, .06, .10, .15, .20],
    [.5, .6, .7, .8, .9], [2, 3, 4, 5], ['raw', 'enhanced', 'both'],
    ['mean', 'weighted', 'robust', 'multi'])), 128)
DEV = [f'dev{i:02}' for i in range(60)]
VAL = [f'val{i:02}' for i in range(60)]


def load(path):
    return json.loads(path.read_text(encoding='utf8'))


def run(name, methods, configs, repeat=0, blind=False):
    check()
    while not (ROOT/f'{name}.npz').is_file():
        time.sleep(20)
        check()
    # Reuse probe encodings across leave-one-out trials, never cache audio here.
    cache = {}
    encode = verification.encode

    def cached(model, samples):
        key = hashlib.sha256(samples.tobytes()).digest()
        if key not in cache:
            cache[key] = encode(model, samples)
        return cache[key]

    code = hashlib.sha256()
    for file in sorted(Path(__file__).parent.glob('*.py')):
        code.update(file.read_bytes())
    with patch.object(verification, 'encode', cached):
        for method in methods:
            signature = json.dumps([method, configs, repeat, blind, code.hexdigest()])
            key = hashlib.sha256(signature.encode()).hexdigest()[:16]
            path = ROOT/f'{name}-{key}.json'
            if not path.exists():
                row = next(fit(name, [method], configs, repeat, blind))
                save(path, row)
                print(name, method, 'DER', round(row['der'], 3), 'speakers', row['predicted'], flush=True)
            yield load(path)


def summary(rows, index):
    values = [r['scores'][index] for r in rows]
    scores = metrics.ratios(values)
    omitted = [v[index] for r in rows for v in r.get('omitted', [])]
    if omitted:
        scores['unknown'] += len(omitted)
        scores['fa'] += sum(omitted)
        scores['far'] = scores['fa']/scores['unknown']
    scores.update({key: float(np.mean([r[key] for r in rows])) for key in
                   ['der', 'full_der', 'count_error', 'merge_loss', 'split_loss', 'elapsed']})
    scores['clean_recall'] = metrics.ratios([r['scores'][index] for r in rows
        if r['name'].startswith(('dev', 'val')) and int(r['name'][-2:]) % 6 == 0])['recall']
    return scores


def rank(s):
    precision = s['precision'] or 0
    far = s['far'] if s['far'] is not None else 1
    penalty = max(0, .98-precision)+max(0, far-.01)
    return (penalty > 0, round(penalty, 4), round(s['der'], 2),
            -(s['recall'] or 0), -(s['time_recall'] or 0), s['elapsed'])


def screen():
    shortlist = []
    # Two examples per speaker-count block, including both long durations.
    subset = [DEV[6*i+j] for i in range(10) for j in (0, 1+i%5)]
    batches = [list(run(n, METHODS, GRID)) for n in subset]
    for m, rows in zip(METHODS, zip(*batches)):
        for i, config in enumerate(GRID):
            shortlist.append((summary(rows, i), m, config))
    shortlist.sort(key=lambda row: rank(row[0]))
    save(ROOT/'screen.json', shortlist)
    # Reserve spots for three distinct cluster policies.
    top = {}
    for s, m, config in shortlist:
        top.setdefault(m, [])
        if len(top[m]) < (6 if m == next(iter(top)) else 5):
            top[m].append(config)
        if sum(map(len, list(top.values())[:3])) >= 16:
            break
    finalists = []
    for m, configs in list(top.items())[:3]:
        rows = [next(run(n, [m], configs)) for n in DEV]
        finalists.extend((summary(rows, i), m, config) for i, config in enumerate(configs))
    finalists.sort(key=lambda row: rank(row[0]))
    save(ROOT/'finalists.json', finalists)
    validation = []
    for _, m, config in finalists[:3]:
        rows = [next(run(n, [m], [config])) for n in VAL]
        validation.append((summary(rows, 0), m, config))
    validation.sort(key=lambda row: rank(row[0]))
    save(ROOT/'selection.json', validation)


def stability(name, method, config):
    runs = [next(run(name, [method], [config], repeat=i)) for i in range(5)]
    scores = []
    for a, b in itertools.combinations(runs, 2):
        grid = metrics.table(a['turns'], b['turns'])[2]
        scores.append(metrics.align(grid[1:, 1:])[0]/max(1, int(grid.sum()-grid[0, 0])))
    return dict(counts=[r['predicted'] for r in runs], agreement=min(scores))


def compare():
    selection = load(ROOT/'selection.json')
    _, method, config = selection[0]
    methods = BASE+[method]
    stamp = hashlib.sha256(json.dumps(selection).encode())
    for path in sorted(Path(__file__).parent.glob('*.py')):
        stamp.update(path.read_bytes())
    lock = ROOT/'frozen.json'
    if lock.exists() and load(lock)['digest'] != stamp.hexdigest():
        raise ValueError('Blind test already consumed by a different candidate')
    save(lock, dict(digest=stamp.hexdigest(), method=method, config=config))
    public = sorted(p.name.split('.')[0] for p in ROOT.glob('R*.truth.json'))
    assert len(public) == 8
    results = {}
    for split, names in [('validation', VAL+['val60']), ('mandarin', public), ('cross_session', ICSI[2:])]:
        batches = [list(run(n, methods, [config], blind=split!='validation')) for n in names]
        results[split] = []
        for rows in zip(*batches):
            stats = summary(rows, 0)
            rng = np.random.default_rng(614)
            sample = [summary([rows[i] for i in rng.integers(len(rows), size=len(rows))], 0)
                      for _ in range(500)]
            for key in ['der', 'recall', 'precision', 'far']:
                vals = [s[key] for s in sample if s[key] is not None]
                stats[key+'_interval'] = np.percentile(vals, [2.5, 97.5]).tolist() if vals else None
            stats['meetings'] = [{k: v for k, v in r.items() if k != 'turns'} for r in rows]
            results[split].append(stats)
        save(ROOT/'report.json', results)
    results['stability'] = [stability('val60', m, config) for m in methods]
    save(ROOT/'report.json', results)


if __name__ == '__main__':
    if sys.argv[1] == 'screen':
        screen()
    elif sys.argv[1] == 'blind':
        compare()
