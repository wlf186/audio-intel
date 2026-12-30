"""Bounded corpus staging. No user audio, database or model downloads."""
import io
import json
import re
import tarfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import fftconvolve, lfilter, resample_poly

ROOT = Path('tmp/splab')
RATE = 16000
ICSI = ['Bmr028', 'Bro024', 'Bmr013', 'Bmr018', 'Bro021']


def save(path, data):
    tmp = path.with_suffix('.partial')
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf8')
    tmp.replace(path)


def wav(path, x):
    tmp = path.with_suffix('.part.wav')
    sf.write(tmp, x, RATE)
    tmp.replace(path)


def read(path, start=0, end=None):
    with sf.SoundFile(path) as f:
        if round(start*f.samplerate) >= len(f):
            return np.empty(0, dtype="float32")
        f.seek(round(start*f.samplerate))
        x = f.read(-1 if end is None else round((end-start)*f.samplerate),
                   dtype='float32', always_2d=True)[:, 0]
        return resample_poly(x, RATE, f.samplerate) if f.samplerate != RATE else x


def isolated(turns, name, limit):
    # Only contiguous solo speech, strictly inside the registration region.
    spans = []
    for a, b, s in sorted(turns):
        if s != name or b > limit:
            continue
        if spans and a <= spans[-1][1]+.15:
            spans[-1][1] = max(spans[-1][1], b)
        else:
            spans.append([a, b])
    for a, b, s in turns:
        if s == name:
            continue
        spans = [(u, v) for x, y in spans for u, v in ((x, min(y, a)), (max(x, b), y)) if v > u]
    return sorted(((x+.1, min(y-.1, x+12)) for x, y in spans if y-x >= 2.3),
                  key=lambda item: item[0]-item[1])[:3]


def enroll(path, turns, session, limit, only=None):
    for name in sorted({s for a, b, s in turns}):
        if only and name != only:
            continue
        for k, (a, b) in enumerate(isolated(turns, name, limit)):
            wav(ROOT/f'{session}_{name}_{k}.wav', read(path, a, b))


def icsi():
    with zipfile.ZipFile(ROOT/'icsi.zip') as z:
        for session in ICSI:
            src = ROOT/f'{session}.wav'
            data = ET.fromstring(z.read(f'transcripts/{session}.mrt'))
            turns = [(float(t.get('StartTime')), float(t.get('EndTime')), t.get('Participant'))
                     for t in data.iter('Segment') if t.get('Participant') and ''.join(t.itertext()).strip()]
            if session in ICSI[:2]:
                enroll(src, turns, session, float('inf'))
            else:
                save(ROOT/f'{session}.truth.json', turns)


def grids(text):
    turns = []
    for tier in re.split(r'item\s*\[\d+\]:', text)[1:]:
        label = re.search(r'name\s*=\s*"([^"]+)"', tier)
        if not label:
            continue
        name = re.search(r'(?:SPK)?(\d+)$', label[1])[1]
        for a, b, line in re.findall(r'xmin\s*=\s*([\d.e+-]+)\s*xmax\s*=\s*([\d.e+-]+)\s*text\s*=\s*"([^"]*)"', tier):
            if line.strip():
                turns.append((float(a), float(b), name))
    if not turns:
        raise ValueError('Unrecognized TextGrid')
    return turns


def ali():
    # Never unpack archive paths. Retain just channel one and the enrollment prefix.
    with tarfile.open(ROOT/'ali.tgz', 'r|gz') as archive:
        for member in archive:
            path = Path(member.name)
            if not member.isfile() or not re.fullmatch(r'R\d+_M\d+.*', path.stem):
                continue
            session = '_'.join(path.stem.split('_')[:2])
            near = 'near' in str(path).lower()
            if path.suffix.lower() == '.textgrid' and not near:
                save(ROOT/f'{session}.grid.json', grids(archive.extractfile(member).read(4000000).decode('utf-8-sig')))
            if path.suffix.lower() != '.wav':
                continue
            if member.size > 650000000:
                raise ValueError('oversize audio')
            with sf.SoundFile(io.BytesIO(archive.extractfile(member).read())) as f:
                assert f.samplerate == RATE
                if near:
                    speaker = re.search(r'(\d+)$', path.stem)[1]
                    wav(ROOT/f'{session}.near{speaker}.wav', f.read(360*RATE, always_2d=True, dtype='float32')[:, 0])
                else:
                    f.seek(361*RATE)
                    wav(ROOT/f'{session}.wav', f.read(always_2d=True, dtype='float32')[:, 0])
    grids_found = sorted(ROOT.glob('R*.grid.json'))
    assert len(grids_found) == 8
    for p in grids_found:
        session = p.name.split('.')[0]
        turns = json.loads(p.read_text())
        for mic in ROOT.glob(f'{session}.near*.wav'):
            enroll(mic, turns, session, 360, mic.stem.split('near')[1])
            mic.unlink()
        assert list(ROOT.glob(f'{session}_*.wav')), session
        save(ROOT/f'{session}.truth.json', [(a-361, b-361, s) for a, b, s in turns if a >= 361])


def effect(x, rng, scene, snr, room):
    if scene == 'clean':
        return x
    if scene in ('room', 'far', 'codec'):
        impulse = rng.normal(size=9000)*np.exp(-np.arange(9000)/1700)*(.045 if scene == 'far' else .018)
        impulse[0] = 1
        x = fftconvolve(x, impulse)[:len(x)]
    noise = lfilter([1], [1, .62 if room else -.97], rng.normal(size=len(x)))
    noise += np.sin(np.arange(len(x))*(.039 if room else .020))
    if scene == 'impact':
        for k in rng.integers(0, max(1, len(x)-800), max(1, len(x)//9000)):
            noise[k:k+800] *= 30*np.exp(-np.arange(800)/230)
    x = x + noise*np.std(x)/max(1e-8, np.std(noise))*10**(-snr/20)
    if scene == 'codec':
        x = resample_poly(resample_poly(np.tanh(x*4), 1, 2), 2, 1)[:len(x)]
        x = np.round(x*128)/128
    return np.clip(x, -.99, .99).astype('float32')


def simulate(split, case, limit=42):
    base = 24 if split == 'val' else 0
    rng = np.random.default_rng(12000+base*100+case//6)
    scene = ['clean', 'fan', 'impact', 'room', 'far', 'codec'][case % 6]
    snr = [0, 5, 10, 20, 30][(case//6+case%6)%5]
    n = [1, 2, 3, 4, 6, 8, 10, 12, 8, 8, 8][case//6]
    people = rng.choice(24, n, replace=False) if case < 48 else np.arange(8)
    items = []
    for index, i in enumerate(people):
        last = limit if case >= 48 else (3 if case//6 == 6 and index else 6)
        for j in range(2, last+1):
            items.append((int(i+base), j))
    rng.shuffle(items)
    blocks, turns, end = [], [], 0
    for i, j in items:
        clip = read(ROOT/f'v{i}_{j}.wav')
        keep = np.flatnonzero(abs(clip) > max(.0005, np.max(abs(clip))*.025))
        if not len(keep):
            continue
        clip = clip[keep[0]:keep[-1]+1]
        clip *= rng.uniform(.025, .11)/max(.001, np.std(clip))
        gap = rng.uniform(-.4, .6) if case//6 % 2 else rng.uniform(.05, .4)
        start = max(0, end+round(gap*RATE))
        end = start + len(clip)
        blocks.append((start, clip))
        turns.append((start/RATE, end/RATE, str(i)))
    mix = np.zeros(end, 'float32')
    for start, clip in blocks:
        mix[start:start+len(clip)] += clip
    name = f'{split}{case:02}'
    wav(ROOT/f'{name}.wav', effect(mix, rng, scene, snr, case//6 % 2))
    save(ROOT/f'{name}.truth.json', turns)
    return name
