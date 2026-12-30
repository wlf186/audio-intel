"""Paired mono mixtures. Use public ambience spectra, never private recordings."""
import sys
import json
import time
import sqlite3
import subprocess
from pathlib import Path
from functools import lru_cache

import numpy as np
from scipy import signal
from scripts.speaker_lab import corpus as c

D = Path('tmp/splab6')
R = Path('tmp/splab4')
SR = 16000
MODES = ['clean','quiet','mixed','mixed0','mixed5','mixed_aac','all5','all0','allNeg5','allQuiet']


def idle():
    with sqlite3.connect('file:data/audio_intel.sqlite3?mode=ro', uri=True) as db:
        while db.execute("select 1 from jobs where state in ('queued','running','cancelling') limit 1").fetchone():
            time.sleep(5)
    if sum(p.stat().st_size for p in D.rglob('*') if p.is_file()) > 480*1024**2:
        raise RuntimeError('Lab space limit')


def rms(x):
    return np.sqrt(np.mean(x.astype(float)**2)+1e-20)


@lru_cache(12)
def background(i):
    # Select disjoint sessions from different rooms for development and validation.
    rooms = json.loads((R/'split.json').read_text())['groups']['chinese']
    group = sorted(set(n.split('_')[-1][:5] for n in rooms))
    names = [n for n in rooms if n.split('_')[-1].startswith(group[i%len(group)])]
    spectra = []
    for name in names:
        turns = json.loads((R/f'{name}.truth.json').read_text())
        with np.load(R/f'{name}.npz') as z:
            spans = sorted([t[:2] for t in turns]+z['vad'].tolist())
        end = min(t[0] for t in turns)
        for a,b in spans:
            if a-end >= 1.6 and a <= max(t[1] for t in turns):
                piece = c.read(R/f'{name}.wav', end+.3, min(end+5.3,a-.3))
                if rms(piece) > 1e-5 and abs(piece).max() < 12*rms(piece):
                    spectra.append(signal.welch(piece/rms(piece), SR,nperseg=1024)[1])
            end = max(b,end)
    assert spectra
    return np.sqrt(np.median(spectra,axis=0)),len(spectra),group[i%len(group)]


def noise(i,n,seed):
    rng = np.random.default_rng(seed)
    spec,_,_ = background(i)
    fir = signal.firwin2(513,np.linspace(0,1,len(spec)),spec)
    t = np.arange(n)/SR
    x = signal.oaconvolve(rng.normal(size=n),fir,'same')
    x = x/rms(x)*(1+.18*np.sin(t*.91))+.2*np.sin(t*2*np.pi*(50+10*(i%2)))
    for k in rng.integers(0,n-2400,max(1,n//(5*SR))):
        z = np.arange(2400)
        x[k:k+2400] += (rng.normal(size=len(z))+3*np.sin(.05*z))*np.exp(-z/380)*3
    return x/rms(x)


def scene(i,mode):
    rng = np.random.default_rng(613+i)
    order = [int(j) for _ in range(3) for j in rng.permutation(8)]
    levels = [-24]*8
    floor = -44
    if mode in ('mixed','mixed_aac'):
        levels = [-24,-24,-34,-34,-39,-39,-44,-49]
    elif mode.startswith('mixed'):
        levels[4:] = [-44 if mode=='mixed0' else -39]*4
    elif mode.startswith('all'):
        levels = [{'all5':-39,'all0':-44,'allNeg5':-49,'allQuiet':-44}[mode]]*8
    if mode in ('clean','quiet'):
        floor = -64
    shift = {'quiet':-24,'allQuiet':-12}.get(mode,0)
    blocks,turns,meta = [],[],[]
    end = SR
    for j,s in enumerate(order):
        who = i*8+s
        x = c.read(c.ROOT/f'v{who}_{2+j//8}.wav')
        active = np.flatnonzero(abs(x)>abs(x).max()*.025)
        x = x[active[0]:active[-1]+1][:int(SR*(1.25 if j==5 else 5))]
        far = s>=4
        impulse = np.random.default_rng(1340+who).normal(size=8000)*np.exp(-np.arange(8000)/(1550 if far else 800))
        impulse *= .034 if far else .009
        impulse[0],impulse[300] = 1,.35 if far else .1
        wet = signal.fftconvolve(x,impulse)
        if far:
            wet = signal.sosfilt(signal.butter(2,3500 if j<16 else 2400,fs=SR,output='sos'),wet)
        start = end+int(SR*(-.22 if j%7==3 else rng.uniform(.15,.52)))
        end = start+len(x)
        m = np.repeat(np.sqrt(np.mean(np.pad(x,(0,(-len(x))%320)).reshape(-1,320)**2,axis=1)) > .1*rms(x),320)[:len(x)]
        wet *= 10**((levels[s]+shift)/20)/rms(wet[:len(x)][m])
        blocks.append((start,wet,m))
        turns.append([start/SR,end/SR,str(who)])
    n = end+SR
    bg = noise(i,n,i+501)*10**((floor+shift)/20)
    y = bg.copy()
    for start,x,m in blocks:
        y[start:start+len(x)] += x
        level = 20*np.log10(rms(x[:len(m)][m]))
        meta.append([round(level,2),round(level-20*np.log10(rms(bg[start:start+len(m)][m])),2)])
    if mode == 'mixed_aac':
        # Abrupt peak response and slow release before a 48 kHz mobile encode.
        p = np.abs(np.pad(y,(0,(-n)%320))).reshape(-1,320).max(1)
        gain = signal.lfilter([.06],[1,-.94],np.minimum(1,.14/(p+1e-8)),zi=[.94])[0]
        y *= np.repeat(gain,320)[:n]
        cmd = ['ffmpeg','-loglevel','error','-threads','1']
        enc = subprocess.check_output(cmd+['-f','f32le','-ar','16000','-ac','1','-i','-','-ar','48000','-c:a','aac','-b:a','64k','-f','adts','-'],input=y.astype('<f4').tobytes())
        dec = subprocess.check_output(cmd+['-f','aac','-i','-','-ar','16000','-f','f32le','-'],input=enc)
        y = np.frombuffer(dec,'<f4')[341:341+n]
    assert len(y)==n and np.isfinite(y).all() and abs(y).max()<1
    return y.astype('float32'),dict(turns=turns,active_dbfs_snr=meta,floor=floor+shift,room=background(i)[2],gaps=background(i)[1])


if __name__ == '__main__':
    from scripts.speaker_lab import features
    features.ROOT = D
    i = int(sys.argv[1])
    for mode in MODES:
        idle()
        name = f'{i}-{mode}'
        path = D/f'{name}.wav'
        if (D/f'{name}.npz').exists():
            continue
        x,meta = scene(i,mode)
        c.save(D/f'{name}.json',meta)
        c.wav(path,x)
        if i==4:
            c.wav(D/'listen'/f'{mode}.wav',x[:SR*42])
        features.prepare(name)
        path.unlink()
        (D/f'{name}.enh.wav').unlink(missing_ok=True)
