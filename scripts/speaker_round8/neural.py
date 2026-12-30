from scripts.speaker_round3 import neural
from audio_intel.gpu import gpu_lease
from .data import D,sys,samples,idle,Path

if __name__=="__main__":
    root = Path("tmp/splab3/model").resolve()
    if not (D/"model").exists():
        (D/"model").symlink_to(root)
    assert (D/"model").resolve()==root
    neural.ROOT = D
    neural.check = idle
    files = [D/(n+".wav") for n,*_ in samples(sys.argv[1]) if not (D/(n+".frames.npy")).exists()]
    for i in range(0,len(files),8):
        idle()
        with gpu_lease():
            neural.run(files[i:i+8])
