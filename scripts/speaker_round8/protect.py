"""Keep verified intervals distinct from all newly recovered speech."""
import numpy as np
from scripts.speaker_round3.refine import frames
from scripts.speaker_round7.refine import runs


def protected(old,new,names,agreed,policy):
    length=round(max(t[1] for t in old+new)*100)+1
    a,b=(frames(t,length) for t in (old,new))
    if not names:
        return new,{}
    # Strong independent corroboration permits trimming contaminated edges.
    out=b.copy()
    assigned={}
    offset=int(b.max())+1
    for k,name in names.items():
        mask=a==k
        target=next((u for u,s in agreed.items() if s==name),None)
        if policy=="conservative":
            # Avoid extrapolation from only a few turns in short recordings.
            policy_for_name = "strict" if length>=30000 else "confirm"
        elif policy=="supported":
            # Three disjoint three-second intervals, no single utterance can dominate.
            count=sum(1 for l,h,u in new if u==target and h-l>=3)
            policy_for_name = "strict" if count>=3 and int(mask.sum())>=1500 else "confirm"
        else:
            policy_for_name = policy
        if policy_for_name in ("bridge","strict","pure") and target is not None:
            overlap = (b==target)&mask
            ratio = overlap.sum()/max(1,mask.sum())
            purity = overlap.sum()/max(1,(b==target).sum())
            if ratio>.55 and purity>dict(bridge=.55,strict=.8,pure=.93)[policy_for_name]:
                out[mask&(b<0)]=target
                assigned[target]=name
                continue
        if policy!="keep" and target is not None and (b[mask]==target).mean()>.6:
            mask &= (b==target)|(b<0)
        out[mask]=offset+k
        assigned[offset+k]=name
    return [[l/100,h/100,k] for l,h,k in runs(out)],assigned
