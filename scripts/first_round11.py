"""Open-set first-person trials on disjoint query devices."""
from collections import Counter
import numpy as np
from asr.verification import decide
from scripts.speaker_round11 import OUT, lab


def cases(phase,seed=12581):
    rng = np.random.default_rng(seed)
    order = rng.permutation(80)
    for start in range(0,80,8):
        people = order[start:start+8]
        absent = rng.permutation(np.setdiff1d(order,people))[:20]
        for condition in range(4):
            with np.load(OUT/f"{phase}{condition}.npz") as z:
                raw,names=z["v"],z["names"]
            with np.load(OUT/f"full{phase}{condition}.npz") as z:
                assert np.array_equal(names,z["names"])
                full=z["v"]
            with np.load(OUT/f"adv{phase}{condition}.npz") as z:
                assert np.array_equal(names,z["names"])
                v=np.concatenate([raw,z["v"][:,:,None,:]],axis=2)
                entire=np.concatenate([full[:,1],lab.unit(v[:,1:,2].mean(1))[:,None]],axis=1)
            for empty in (False,True):
                g=absent if empty else rng.permutation(np.r_[people[:4],absent[:16]])
                entries=[(dict(id=int(k),name=str(k)),raw[k,0,0],raw[k,0,0][None],True) for k in g]
                base=[]
                for i in people:
                    hit=decide(list(raw[i,1:,0]),None,entries)[0]
                    if hit:
                        base.append((hit["score"],int(i),hit["person_id"]))
                meta=np.array([[300*j,300*(j+1),i,3,1,0] for i in range(8) for j in range(5)])
                rows=(np.concatenate([v[g,0],v[people,1:].reshape(40,3,-1)]),meta,g,entire[people])
                yield people,empty,max(base,default=None),rows


def evaluate(phase,threshold=.40,seed=12581,blend=.5):
    r = Counter()
    for people,empty,base,inputs in cases(phase,seed):
        hit=first(*inputs,threshold,blend)
        r["empty" if empty else "present"]+=1
        for key,h in [("v",base),("new",hit)]:
            if h:
                r[key+("fa" if empty else "right" if (h[1] if key=="v" else people[h[1]])==h[2] else "wrong")]+=1
    return r


def first(v,meta,ids,full,threshold=.40,blend=.5):
    bg = v[:len(ids)].mean(0)*.65
    a = lab.unit(v[:len(ids)]-bg)
    p = lab.unit(v[len(ids):]-bg)
    keys = np.unique(meta[:,2])
    if len(keys)<3 or len(ids)<3:
        return None
    centers = lab.unit(np.stack([p[meta[:,2]==k].mean(0) for k in keys]))
    centers = lab.unit((1-blend)*centers+blend*lab.unit(full-bg))
    weights = [1,1,4]
    models = np.einsum("imd,jmd->ijm",centers,a)
    scores = np.average(models,2,weights)
    ordered = np.sort(scores,axis=1)
    forward = scores-ordered[:,-2:-1]
    reverse = scores-np.sort(scores,axis=0)[-2:-1]
    strength = scores + .25*(forward+reverse)
    i,k = np.unravel_index(strength.argmax(),strength.shape)
    if min(forward[i,k],reverse[i,k])<=0 or scores[i,k]<.4:
        return None
    gallery = np.average(np.einsum("imd,jmd->ijm",a,a),2,weights)
    np.fill_diagonal(gallery,-1)
    calibrated = (strength-.25*gallery.max(1)).max(1)-1.5*ordered[:,:-1].std(1)
    if np.sort(calibrated)[-4:].mean()+.1*models[i,k,0]<threshold:
        return None
    clip = np.einsum("imd,jmd->ijm",p[meta[:,2]==keys[i]],a)
    support = int((np.average(clip,2,weights).argmax(1)==k).sum())
    return (strength[i,k],int(keys[i]),ids[k]) if support>=4 else None
