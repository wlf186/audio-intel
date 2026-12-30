"""Replay frozen decisions for diagnostics only. No parameter search."""
from collections import Counter
from unittest.mock import patch

import numpy as np

from asr.verification import unit
from scripts.speaker_lab import candidates
from scripts.speaker_lab.evaluate import fit
from scripts.speaker_lab.search import ICSI, ROOT, check, load, save


def reason(tracks, entries, config):
    threshold, margin, support, minimum, branch, method = config
    if branch != 'raw' or method != 'robust':
        raise ValueError('Unsupported diagnostic')
    if not entries:
        return 'empty'
    x = tracks[0]
    if len(x) < minimum:
        return 'short'
    centers = np.stack([v[(v @ v.T).mean(0).argmax()] for _, _, v, _ in entries])
    center = unit(x.mean(0))
    scores = centers @ center
    best = int(scores.argmax())
    if scores[best] < threshold+.035*entries[best][3]:
        return 'score'
    if len(scores) > 1 and scores[best]-np.partition(scores, -2)[-2] < margin:
        return 'gap'
    votes = x @ centers.T
    valid = (votes.argmax(1) == best) & (votes[:, best] >= threshold-.15)
    if valid.mean() < support:
        return 'support'
    if np.percentile(x @ center, 20) < .38:
        return 'coherence'
    return 'passed_local'


def audit():
    frozen = load(ROOT/'frozen.json')
    config = frozen['config']
    if config[-2:] != ['raw', 'robust']:
        return
    classify = candidates.classify
    result = {}
    for group, sessions in [('mandarin', sorted(p.name.split('.')[0] for p in ROOT.glob('R*.truth.json'))),
                            ('cross_session', ICSI[2:])]:
        counts = Counter()

        def observe(clips, entries, params):
            counts.update(reason(x, entries, params) for x in clips.values())
            return classify(clips, entries, params)

        with patch.object(candidates, 'classify', observe):
            for name in sessions:
                check()
                row = next(fit(name, [frozen['method']], [config]))
                saved = [load(path) for path in ROOT.glob(f'{name}-*.json')]
                if not any(s['strategy'] == frozen['method'] and s['scores'] == row['scores'] for s in saved):
                    raise ValueError('Replay diverged from frozen comparison')
        result[group] = counts
    save(ROOT/'audit.json', result)


if __name__ == '__main__':
    audit()
