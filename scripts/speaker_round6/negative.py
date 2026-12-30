"""Detect spurious speech in mixtures that contain no voice."""
import numpy as np
from .scenes import D, SR, idle, noise, c
from .gain import extra_regions
from .run import f, pipeline, enhance_independent, merge_regions


def run():
    tests = {}
    for i in range(2):
        idle()
        for level in [-44,-56]:
            key = f'room{i}_{level}'
            p = D/f'{key}.wav'
            q = D/f'{key}.enh.wav'
            c.wav(p,noise(i,SR*60,440+i)*(10**(level/20)))
            try:
                with f.store(p) as store:
                    source = pipeline.run_vad(store,SR)
                    out = enhance_independent(p,q,source,lambda *_:None,lambda *_:None,
                                              speech_enhancement=True,background_denoise=True,
                                              speech_enhancement_strength=1.5,background_denoise_strength=.9)
                    assert 'fallback' not in out['reason']
                    regions = out.get('speech_regions',source)
                    other = merge_regions(regions,extra_regions(store))
                    tests[key] = [sum(t['end']-t['start'] for t in r) for r in (regions,other)]
            finally:
                p.unlink(missing_ok=True)
                q.unlink(missing_ok=True)
    c.save(D/'negative.json',tests)


if __name__=='__main__':
    run()
