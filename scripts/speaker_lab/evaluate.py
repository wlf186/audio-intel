"""Score candidates with production CAM++, postprocessing and verification baselines."""
from collections import defaultdict
from functools import lru_cache
import json
import time
from unittest.mock import patch

import numpy as np
from funasr.models.campplus.cluster_backend import ClusterBackend
from funasr.models.campplus.utils import postprocess

from asr import pipeline, verification
from scripts.speaker_lab import candidates, metrics
from scripts.speaker_lab.corpus import ROOT, RATE, read, effect, ICSI
from scripts.speaker_lab.features import model


@lru_cache(1024)
def reference(path, a, b, room, seed):
    x = read(path, a, b)
    if room is not None and len(x):
        x = effect(x, np.random.default_rng(seed), 'fan', 10, room)
    if len(x) < RATE:
        return None, None, 'short'
    raw = verification.encode(model(), x)
    count = min(3, max(1, len(x)//48000))
    size = min(96000, len(x)//count)
    clips = [x[start:start+size] for start in np.linspace(0, len(x)-size, count, dtype=int)]
    vec, tag = verification.analyze_clips(model(), clips)
    return raw, vec, tag


def enrollment(name, truth):
    sources = defaultdict(list)
    speakers = sorted({s for a, b, s in truth})
    if name.startswith(('dev', 'val')):
        case = int(name[-2:])
        base = 24 if name.startswith('val') else 0
        rng = np.random.default_rng(900+case//6)
        rng.shuffle(speakers)
        size = [5, 10, 20, 20, 20][case//6 % 5]
        fraction = [0, .25, .5, 1, 0][case//6 % 5]
        enrolled = speakers[:round(len(speakers)*(1-fraction))]
        others = [str(i+base) for i in range(24) if str(i+base) not in speakers]
        rng.shuffle(others)
        for i, s in enumerate((enrolled+others)[:size]):
            path = ROOT/f'v{s}_1.wav'
            duration, count = [(1, 1), (1.5, 1), (2, 1), (3, 5), (5, 3), (10, 1), (15, 1),
                               (5, 2), (5, 1)][(int(s)+case//6)%9]
            room = None if case%6 == 0 else (case//6%2) ^ int(i%2 == 0)
            for j in range(count):
                sources[s].append((path, j*duration, (j+1)*duration, room, 1000*int(s)+j))
    else:
        sessions = ICSI[:2] if name in ICSI else [name]
        for session in sessions:
            for p in sorted(ROOT.glob(f'{session}_*.wav')):
                sources[p.stem.split('_')[-2]].append((p, 0, None, None, 0))
        if name not in ICSI:
            # Only near-mic enrollment clips. Never use another meeting's probe audio.
            present = set(speakers) | set(sources)
            for p in sorted(ROOT.glob('R*_M*_*_*.wav')):
                person = p.stem.split('_')[-2]
                if person not in present and (person in sources or len(sources) < 20):
                    sources[person].append((p, 0, None, None, 0))
    old, groups = [], []
    for person, paths in sorted(sources.items()):
        vectors, rows = [], []
        p = dict(id=person, name=person)
        for path, a, b, room, seed in paths:
            raw, vec, tag = reference(path, a, b, room, seed)
            if raw is not None:
                vectors.append(raw)
            if vec is not None:
                rows.append((dict(id=path.stem, source_job_id=path.stem.split('_')[0]), vec, dict(signal=tag)))
        if vectors:
            old.append((p, verification.unit(np.mean(vectors, axis=0))))
        if rows:
            groups.append((p, rows))
    return old, groups


def gallery(groups, omit=None):
    return verification.make_entries([(p, rows) for p, rows in groups if p['id'] != omit], persist=False)[0]


def baseline_v1(centers, old):
    result = {}
    for i, x in enumerate(centers):
        if old:
            score, person = max((verification.unit(x) @ v, p['id']) for p, v in old)
            if score >= pipeline.VOICEPRINT_COSINE_THRESHOLD:
                result[i] = person
    return result


def baseline_v2(audio, name, turns, excluded, entries):
    with patch.object(verification, 'gallery', return_value=(entries, 0, 0)):
        matches, _ = verification.verify(model(), [], audio, turns, (ROOT/f'{name}.enh.wav') if (ROOT/f'{name}.enh.wav').exists() else None, excluded)
    return {int(k.split('_')[1]): v['person_id'] for k, v in matches.items()}


def fit(name, strategies, configs, repeat=0, blind=False):
    truth = json.loads((ROOT/f'{name}.truth.json').read_text())
    src = ROOT/f'{name}.mono.wav'
    audio = read(src if src.exists() else ROOT/f'{name}.wav')
    with np.load(ROOT/f'{name}.npz') as cache:
        x, clean, bounds, vad = (cache[k] for k in ('raw', 'enhanced', 'bounds', 'vad'))
    chunks = [[a, b, None] for a, b in bounds]
    regions = [[a, b, None] for a, b in vad]
    old, groups = enrollment(name, truth)
    known = [p['id'] for p, v in old]
    omit = [None]
    if blind:
        omit.extend(sorted(set(known) & {s for a, b, s in truth}))
    galleries = {s: gallery(groups, s) for s in omit}
    for strategy in strategies:
        mode, threshold = strategy
        np.random.seed(706+repeat)
        start = time.monotonic()
        initial = candidates.cluster(x, mode, threshold, ClusterBackend(merge_thr=threshold).cpu())
        noise = np.zeros(len(x), bool)
        labels = initial.copy()
        if mode != 'A':
            labels, noise = verification.review_clusters(x, labels, chunks)
        if mode == 'D':
            labels = candidates.split(x, labels)
        labels = pipeline._refine_auto_speaker_labels(audio, chunks, regions, labels, x, model(), 16)
        turns, centers = postprocess(chunks, regions, labels, x, return_spk_center=True)
        turns = [[float(a), float(b), int(s)] for a, b, s in turns]
        excluded = sorted(round(bounds[i, 0]*RATE) for i in np.flatnonzero(noise))
        clips = candidates.probes(x, clean, labels, noise, bounds)
        timing = time.monotonic()-start
        table = metrics.table(truth, turns)
        result = dict(name=name, strategy=strategy, initial=len(set(initial)), refined=len(set(labels)),
                      windows=len(x), elapsed=timing, turns=turns, **metrics.separation(table))
        decisions = {}
        for skip in omit:
            valid = [v for v in known if v != skip]
            if mode == 'A':
                guesses = [baseline_v1(centers, [(p, v) for p, v in old if p['id'] != skip])]
            elif mode == 'B':
                guesses = [baseline_v2(audio, name, turns, excluded, galleries[skip])]
            else:
                guesses = [candidates.classify(clips, galleries[skip], config) for config in configs]
            if skip is None:
                decisions['scores'] = [metrics.identity(table, valid, guess) for guess in guesses]
                if len(guesses) == 1:
                    decisions['names'] = guesses[0]
            else:
                # Only count the omitted speaker once. Other speakers are correlated repeats.
                i = table[0].index(skip)
                cells = table[2][1:, 1:]
                errors = []
                for guess in guesses:
                    wrong = False
                    for identity in set(guess.values()):
                        columns = [j for j, s in enumerate(table[1]) if guess.get(s) == identity]
                        t = cells[:, columns].sum(axis=1)
                        wrong |= bool(t[i] > t.sum()/2)
                    errors.append(int(wrong))
                decisions.setdefault('omitted', []).append(errors)
        yield dict(result, **decisions)
