"""Require agreement plus independent alignment evidence in short gaps."""
from scripts.score_round9 import merge, rows, norm


def short(n,old,threshold=.7,limit=8,margin=.08):
    extra=[]
    for d,a in zip(rows(n,"shortD"),rows(n,"shortA"),strict=True):
        if d["prob"]<threshold or d["ratio"]>.75:
            continue
        text=norm(d["text"])
        if not text or text!=norm(a["text"]) or len(text)>limit:
            continue
        left=d["start"]+.12
        right=d["end"]-.14
        if len(text)>8*(right-left) or len(d["words"])!=len(a["words"]):
            continue
        if any(l<right+margin and h>left-margin for l,h,_ in old):
            continue
        if any(abs((x["start"]+x["end"])-(y["start"]+y["end"]))>.36
               for x,y in zip(d["words"],a["words"])):
            continue
        additions=[[max(left,w["start"]),min(right,w["end"]),w["text"]] for w in d["words"]]
        if all(l<=h for l,h,_ in additions):
            extra.extend(additions)
    return merge(old,extra)
