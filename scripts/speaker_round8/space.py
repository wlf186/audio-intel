"""Remove only reproducible round-eight waveforms after each completed phase."""
from .data import D,sys,samples

if __name__=="__main__":
    assert D.resolve()==D.absolute()
    for n,*_ in samples(sys.argv[1]):
        if all((D/(n+ext)).is_file() for ext in (".base",".check",".npz",".ref")):
            (D/(n+".enh.wav")).unlink(missing_ok=True)
