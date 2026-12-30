"""Keep voice, timing, noise seed and registration fixed. Swap only the noise filter."""
from .scenes import D,background
from .results import load,save
import numpy as np


def analyze():
    result = {}
    for j in range(2):
        spec,count,room = background(j)
        f = np.linspace(0,8000,len(spec))
        energy = np.square(spec)
        result[room] = dict(count=count,under250=round(100*energy[f<250].sum()/energy.sum(),2))
        for mode in ('mixed0','mixed5','all0'):
            rows = []
            for i in range(6):
                suffix = 'full' if i%2==j else 'swap'
                rows.append(load(D/f'{i}-{mode}.{suffix}'))
            mode_rows = {}
            for k in ['V','D']:
                measurements = []
                for r in rows:
                    x = r[k]
                    vals = [a for s,a in x['each'].items() if mode=='all0' or int(s)%8>=4]
                    measurements.append(np.sum(vals,axis=0))
                total,miss,correct,known,named = np.sum(measurements,axis=0)
                mode_rows[k] = dict(miss=round(100*miss/total,2),right_time=round(100*correct/total,2),
                                    named=int(named),known=int(known),
                                    false_s=round(sum(row[k]['false_alarm'] for row in rows),2),
                                    per_cast=[round(100*t[1]/t[0],1) for t in measurements])
            result[room][mode] = mode_rows
    save(D/'rooms.json',result)


if __name__=='__main__':
    analyze()
