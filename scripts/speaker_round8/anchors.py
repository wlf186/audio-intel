"""Time-disjoint acoustic centres for short utterances. Leave the query out."""
from .data import np,D,R


def unit(x):
    return x/np.maximum(np.linalg.norm(x,axis=-1,keepdims=True),1e-7)


def revisit(n,t,policy):
    root=D if (D/(n+".npz")).exists() else R
    with np.load(root/(n+".npz")) as z:
        bounds=z["bounds"]
        centers=bounds.mean(axis=1)
        x=unit(z["raw"])
    vectors=[]
    indices=[]
    for i,(a,b,s) in enumerate(t):
        if b-a<1:
            continue
        mask=np.abs(centers-(a+b)/2)<max(.35,(b-a)/2-.3)
        if mask.any():
            vectors.append(unit(x[mask].mean(0)))
            indices.append(i)
    if len(indices)<3:
        return t
    labels=np.array([t[i][2] for i in indices])
    vs=np.stack(vectors)
    output=list(t)
    for j,i in enumerate(indices):
        a,b,k=t[i]
        if b-a>6:
            continue
        scores=[]
        for s in np.unique(labels):
            ids=np.flatnonzero((labels==s)&(np.arange(len(labels))!=j))
            if len(ids):
                q=vs[ids]@vs[j]
                scores.append((float(unit(vs[ids].mean(0))@vs[j]),s,len(ids),float(q.max())))
        scores.sort(reverse=True)
        if len(scores)<2:
            continue
        best,s,count,support=scores[0]
        if s!=k and count>=2 and best>=.42 and best-scores[1][0]>=.12 and support>=.44:
            output[i]=[a,b,int(s)]
    return output
