"""Paired, session-level acceptance. Zero changes are not positive evidence."""
from scripts.score_round9 import names, original, Counter, OUT, save, real, np, load, D, R
from scripts.round9_policy import short


def bootstrap(gains):
    a=np.array(gains)
    sums=a[np.random.default_rng(912).integers(len(a),size=(10000,len(a)))].sum(1)
    return [float(x) for x in np.percentile(sums,[2.5,97.5])]


def review():
    rows={}
    for phase in ["realdev","realone","realtwo"]:
        for n in names(phase):
            old=original(n)
            w=short(n,old)
            r=real(n,old,w)
            ref=load(R/(n+".trans.json"))
            added=Counter(map(tuple,w))-Counter(map(tuple,old))
            for l,h,t in added:
                if sum(a<=(l+h)/2<b for a,b,_,_ in ref)>1:
                    from scripts.speaker_round9 import norm
                    r["overlap"]+=len(norm(t))*added[l,h,t]
            rows[n]=r
        print(phase,dict(sum((rows[n] for n in names(phase)),Counter())))
    assert len(rows)==50
    gains=[r["net"] for r in rows.values()]
    stats=sum(rows.values(),Counter())
    ci=bootstrap(gains)
    print("total",dict(stats),ci,"without best",sum(gains)-max(gains))
    save(OUT/"real.json",dict(rows=rows,total=stats,ci=ci,without_best=sum(gains)-max(gains)))


if __name__=="__main__":
    review()
