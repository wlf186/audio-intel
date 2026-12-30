"""Change only room spectrum. Never use the results to set parameters."""
from unittest.mock import patch
from . import scenes as s
from .run import f, cluster, evaluate_row, virtual, idle, c, D, np, pipeline, merge_regions, enhance_independent


def swap(i,mode):
    name = f'{i}-{mode}'
    dest = D/(name+'.swap')
    if dest.exists():
        return
    idle()
    other = s.background(i^1)
    with patch.object(s,'background',return_value=other):
        wave,meta = s.scene(i,mode)
    path,wet = D/'swap.wav',D/'swap.enh.wav'
    c.wav(path,wave)
    try:
        x = c.read(path)
        with f.store(path) as store:
            vad = pipeline.run_vad(store,16000)
            rep = enhance_independent(path,wet,vad,lambda *_:None,lambda *_:None,
                                      speech_enhancement=True,background_denoise=True,
                                      speech_enhancement_strength=1.5,background_denoise_strength=.9)
            assert 'fallback' not in rep['reason']
            y = c.read(wet) if rep['status']=='applied' else None
            regions = rep.get('speech_regions',vad)
            extra = pipeline.run_vad(np.clip(x*8,-.99,.99),16000)
            out,cache = {},{}
            for k,r in [('V',regions),('D',merge_regions(regions,extra))]:
                desc = f.speaker_windows(store,r)
                z = dict(raw=f.windows(store,desc),bounds=np.array([w[:2] for w in desc]),
                         vad=np.array([[a['start'],a['end']] for a in r]))
                row = cluster(x,z,'V')
                out[k] = evaluate_row(row,meta['turns'],x,y,virtual(i),k,cache)
        c.save(dest,out)
    finally:
        path.unlink(missing_ok=True)
        wet.unlink(missing_ok=True)


if __name__=='__main__':
    for j in range(6):
        for case in ['mixed0','mixed5','all0']:
            swap(j,case)
