from .data import D,sys,samples,idle
from scripts.speaker_lab import features

if __name__=="__main__":
    features.ROOT = D
    for n,*_ in list(samples(sys.argv[1]))[int(sys.argv[2])::4]:
        idle()
        features.prepare(n)
