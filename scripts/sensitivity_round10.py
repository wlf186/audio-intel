"""Perturb frozen operating points for diagnosis only. Never pick a winner here."""
from collections import Counter
from scripts.identity_round10 import cache, score_data, predict, score
from scripts.speaker_round10 import OUT, sessions
from scripts.speaker_round9 import save
from scripts.accept_round10 import fingerprint


def run():
    specs = dict(steady={},softer=dict(local=.43,margin=.11,cut=.38,edge=4),
                 stricter=dict(local=.47,margin=.13,cut=.42,edge=6),
                 quiet_low=dict(soft=.08,quiet=.4),quiet_high=dict(soft=.12,quiet=.5))
    total = {k:Counter() for k in specs}
    rooms = Counter()
    for phase in ("dev","one","two"):
        for n in sessions(phase):
            args,tracks = cache(n,"tile")
            data = score_data(n,tracks)
            for key,params in specs.items():
                r = score(predict(*args,**params),args,data)
                total[key].update(r)
                if key=="steady":
                    rooms[n.split("_")[-1][:4]]+=r["weak"]-r["vweak"]
    save(OUT/"sensitivity.json",dict(results=total,rooms=rooms,code=fingerprint()))
    print(rooms)
    for key,r in total.items():
        print(key,[r[q] for q in ("weak","weakErr","correct","wrong","regress")])


if __name__=="__main__":
    run()
