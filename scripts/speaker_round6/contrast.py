"""Export paired full 0 dB recordings, holding everything except spectral shape fixed."""
import sys
from pathlib import Path
from unittest.mock import patch
import numpy as np
from . import scenes as s


def contrast(target):
    meta = []
    for j in (0,1):
        recipe = s.background(j)
        with patch.object(s,'background',return_value=recipe):
            x,info = s.scene(4,'mixed0')
        s.c.wav(target/f'room-{j+1}.wav',x)
        meta.append(info)
        print(recipe[-1],round(s.rms(x),6),len(x)/16000)
    assert meta[0]['turns']==meta[1]['turns']
    assert np.allclose(np.array(meta[0]['active_dbfs_snr'])[:,0],np.array(meta[1]['active_dbfs_snr'])[:,0])
    s.c.save(s.D/'contrast.json',meta)


if __name__=='__main__':
    contrast(Path(sys.argv[1]))
