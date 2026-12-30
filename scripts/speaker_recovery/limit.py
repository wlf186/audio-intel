"""An optimistic, reference-only bound. Cost-free missing characters are allowed."""
from scripts.speaker_round8.data import samples,D,load,norm
from scripts.speaker_round8.iterate import combine
from scripts.speaker_round8.score import edit
from collections import Counter


def bound(ref,frozen):
    last=list(range(len(frozen)+1))
    for x in ref:
        row=[0]
        for j,y in enumerate(frozen):
            row.append(min(last[j]+(x!=y),last[j+1],row[j]+1))
        last=row
    return last[-1]


def main():
    for phase in ("dev","one","two"):
        stat=Counter()
        for n,*_ in samples(phase,["mix0"]):
            old=combine(n,"base")
            for a,b,s,t,v in load(D/(n+".ref")):
                if v!=-44:
                    continue
                ref=norm(t)
                text="".join(norm(w) for l,h,w in old if a<=(l+h)/2<b)
                if not text:
                    stat["empty"]+=1
                elif edit(ref,text)<=.2*len(ref):
                    stat["correct"]+=1
                elif bound(ref,text)<=.2*len(ref):
                    stat["partial"]+=1
                else:
                    stat["impossible"]+=1
        print(phase,stat)


if __name__=="__main__":
    main()
