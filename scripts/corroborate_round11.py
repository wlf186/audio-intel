"""Replay native V2 on the second timeline, including reduced galleries."""
import sys
from scripts.speaker_round11 import OUT,lab,save


def compute(n):
    from scripts.speaker_round8 import names as source
    engine = source.lab
    base = lab.load(lab.D/(n+".check"))
    known = set(base["V"]["trials"])-{"full"}
    groups = source.templates(n)[0]
    wet = lab.R/(n+".enh.wav")
    x = lab.c.read(lab.R/(n+".wav"))
    y = lab.c.read(wet) if wet.exists() else None
    row = lab.load(lab.D/(n+".v2"))
    clips = engine.probes(dict(row,turns=lab.timeline(n,"N")),x,y,"V",{},engine.f.model())
    out = {}
    for keep in [None,"empty",*sorted(known-set(base["V"]["trials"]["full"].values()))]:
        entries = engine.evaluate.gallery([(p,r) for p,r in groups if keep is None or p["id"]==keep or p["id"] not in known])
        matches,_ = engine.predict(clips,entries,{},"V")
        out[keep or "full"] = {str(k):s for k,s in matches.items()}
    if out["full"]!=base["N"]["trials"]["full"]:
        raise ValueError("N replay differs",n)
    save(OUT/f"{n}.confirm",out)


if __name__=="__main__":
    for phase in sys.argv[1:] or ("dev","one","two"):
        for n in lab.sessions(phase):
            if not (OUT/f"{n}.confirm").exists():
                lab.idle()
                compute(n)
                print(n)
