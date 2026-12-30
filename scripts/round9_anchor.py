"""Time-regularized sequence alignment. Only add supported insertion runs."""
from scripts.score_round9 import merge,norm,rows,load,D,original,trigger,attribution,simulated,names,Counter
from scripts.speaker_round8.select import path
from scripts.speaker_round8.sweep import level


def anchored(old,new,slack=.32):
    x=[norm(t) for l,h,t in old]
    y=[norm(t) for l,h,t in new]
    dp=[[(j,'i') for j in range(len(y)+1)]]
    for i,s in enumerate(x):
        row=[(i+1,'d')]
        for j,t in enumerate(y):
            delta=abs(sum(old[i][:2])-sum(new[j][:2]))*.5
            row.append(min((dp[i][j][0]+(0 if s==t else 1.1)+min(2,delta*.9),'m'),
                           (row[j][0]+1,'i'),(dp[i][j+1][0]+1,'d')))
        dp.append(row)
    i,j=len(x),len(y)
    groups={}
    while i or j:
        op=dp[i][j][1]
        if op=='i':
            groups.setdefault(i,[]).append(new[j-1])
        i-=op!='i'
        j-=op!='d'
    out=[]
    for i,items in groups.items():
        seq=items[::-1]
        l=max(old[i-1][1] if i else 0,seq[0][0])
        h=min(old[i][0] if i<len(old) else seq[-1][1],seq[-1][1])
        if h-l<.045*len(seq):
            continue
        # Partition an available gap at the original acoustic boundaries.
        edges=[l]
        for k,(a,b,t) in enumerate(seq[:-1]):
            edges.append(min(h-.045*(len(seq)-1-k),max(edges[-1]+.045,(b+seq[k+1][0])/2)))
        edges.append(h)
        if all(abs((edges[k]+edges[k+1]-a-b)/2)<=slack for k,(a,b,t) in enumerate(seq)):
            out.extend([[edges[k],edges[k+1],w[2]] for k,w in enumerate(seq)])
    return sorted(out)


def recover(n,mode,slack=.32):
    base=original(n)
    accepted=[]
    for m in mode.split('+'):
        if m=="prior":
            items=load(D/(n+'.'+path(n)))
        elif m=="wet":
            items=load(D/(n+'.gapwet'))
        else:
            items=rows(n,m)
        for q in items:
            a,b=q['start'],q['end']
            if any(a<=(l+h)/2<b for l,h,t in accepted):
                continue
            new=[[w['start'],w['end'],w['text']] for w in q['words'] if norm(w['text']) and a<=w['start']<=w['end']<=b]
            text=''.join(norm(t) for l,h,t in new)
            if len(text)<2 or len(text)>9*(b-a) or any(text.count(text[j:j+2])>=3 for j in range(len(text)-1)):
                continue
            old=[w for w in base if a<=(w[0]+w[1])/2<b]
            accepted.extend(anchored(old,new,slack) if old else new)
    return merge(base,accepted)


if __name__=="__main__":
    import sys
    for phase in sys.argv[1:]:
        for mode in ("prior+wet","prior+D+wet","G+wet","mixA+wet","H+wet","D+wet","padH+wet"):
            r=Counter()
            for n in names(phase):
                t,k=attribution(n)
                r.update(simulated(n,t,recover(n,mode),k))
            print(phase,mode,r['text'],r['hit'],r['edits'])
