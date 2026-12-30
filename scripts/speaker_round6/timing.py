"""End-to-end timings. Only the speaker branch sees the additional VAD."""
from .gain import extra_regions
import hashlib
import resource
from unittest.mock import patch
from scripts import benchmark_speaker_trial as bench
from asr import pipeline
from asr.enhancement import merge_regions
import numpy as np
from .scenes import D, c, idle, scene


def read_io():
    return {k:int(v) for k,v in [s.split(':') for s in open('/proc/self/io')]}


def measure(i,mode,arm):
    name = f'{i}-{mode}'
    wav = D/(name+'.wav')
    x,_ = scene(i,mode)
    c.wav(wav,x)
    people = {str(j):[(c.ROOT/f'v{j}_1.wav',0,None)] for j in range(i*8,i*8+7)}
    original = pipeline.diarize
    process = pipeline.process_job
    audit = {}

    def wrap(audio,regions,*args,**kw):
        if arm=='D':
            extra = extra_regions(audio)
            regions = merge_regions(regions,extra)
        return original(audio,regions,*args,**kw)

    def capture(ctx):
        res = process(ctx)
        audit.update(chars=len(res['text']),sha=hashlib.sha256(res['text'].encode()).hexdigest(),
                     device=res['compute_device'],names=res['voiceprint_library'].get('matched_speakers',0))
        return res
    try:
        with patch.object(bench,'ROOT',D),patch.object(bench,'OLD',D),patch.object(bench,'sources',return_value=people),patch.object(pipeline,'diarize',wrap),patch.object(pipeline,'process_job',capture):
            before = read_io()
            row = bench.run('B',None,name)
            after = read_io()
        row.update(audit,arm=arm,bytes_written=after['write_bytes']-before['write_bytes'],
                   rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                   child_kib=resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
        return row
    finally:
        wav.unlink(missing_ok=True)


if __name__=='__main__':
    for mode in ('mixed','all0'):
        for j,k in enumerate('VDDV'):
            path = D/f'{mode}.{j}.timing'
            if not path.exists():
                idle()
                row = measure(4 if mode=='mixed' else 3,mode,k)
                print(row,flush=True)
                c.save(path,row)
    # Keep the first cold measurement and add a warm repeat when it dominates.
    import json
    first,last = [json.loads((D/f'mixed.{i}.timing').read_text()) for i in (0,3)]
    repeat = D/'mixed.warm.json'
    if first['elapsed']>1.5*last['elapsed'] and not repeat.exists():
        idle()
        c.save(repeat,measure(4,'mixed','V'))
