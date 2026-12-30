"""Limit display names per interval, preserving an independent anonymous speaker ID."""
from collections import Counter

from asr.speaker_index import SpeakerIndex
from scripts.speaker_lab import metrics
from scripts.speaker_round8.data import D, R, c, load, norm
from scripts.speaker_round8.gaps import original
from scripts.speaker_round8.iterate import timeline
from scripts.speaker_round8.protect import protected


def intersect(old, new, old_names, new_names):
    """Only emit an alias for time that already had the same alias under V2."""
    active = []
    cursor = 0
    for a,b,k in new:
        if k not in new_names:
            continue
        while cursor < len(old) and old[cursor][1] <= a:
            cursor += 1
        j = cursor
        while j < len(old) and old[j][0] < b:
            l,h,s = old[j]
            if old_names.get(s) == new_names[k] and max(a,l) < min(b,h):
                active.append([max(l,a),min(h,b),k])
            j += 1
    return active


def word_names(turns, names, words):
    index = SpeakerIndex([dict(start=a,end=b,speaker=str(k)) for a,b,k in turns])
    return [names.get(int(index.speaker_at(a,b))) for a,b,_ in words]


def evaluate(n):
    truth = load(R/(n+".truth.json"))
    item = load(D/(n+".check"))
    old,fresh = [timeline(n,k) for k in ("V","N")]
    known = set(item["V"]["trials"])-{"full"}
    before,after = Counter(),Counter()
    for trial in sorted(known|{"full"}):
        v,names = [{int(k):s for k,s in item[m]["trials"][trial].items()} for m in ("V","N")]
        new,bound = protected(old,fresh,v,names,"conservative")
        matched = intersect(old,new,v,bound)
        for counter,t,ids in [(before,old,v),(after,matched,bound)]:
            tab = metrics.table(truth,t)
            stats = metrics.identity(tab,known if trial=="full" else known-{trial},ids)
            if trial=="full":
                counter.update(correct=stats["correct"], wrong=stats["accepted"]-stats["correct"],
                               right_frames=stats["right_frames"],wrong_frames=stats["named_frames"]-stats["right_frames"])
            else:
                # Omit one enrolled identity, exactly as in the round-eight scorer.
                grid = tab[2][1:,1:]
                for identity in set(ids.values()):
                    weights = grid[:,[j for j,k in enumerate(tab[1]) if ids.get(k)==identity]].sum(1)
                    if 2*weights[tab[0].index(trial)]>weights.sum():
                        counter["fa"]+=1
                        break
        if trial=="full":
            words = original(n)
            old_words = word_names(old,v,words)
            new_words = word_names(new,bound,words)
            speakers,_,_,_,ref,_ = metrics.table(truth,[])
            for (a,b,w),x,y in zip(words,old_words,new_words):
                frame = round(50*(a+b))
                if frame >= ref.shape[1] or ref[:,frame].sum()!=1 or x is None:
                    continue
                kind = "right_words" if x==speakers[ref[:,frame].argmax()] else "wrong_words"
                before[kind]+=len(norm(w))
                if x==y:
                    after[kind]+=len(norm(w))
    return dict(base=before,clipped=after)


if __name__=="__main__":
    rows = {n:evaluate(n) for n in load(D/"real50.results")["rows"]}
    for k in ("base","clipped"):
        print(k,sum((Counter(r[k]) for r in rows.values()),Counter()))
    for k in ("wrong_frames","wrong_words","wrong","fa"):
        print(k,"regressions",sum(r["clipped"][k]>r["base"][k] for r in rows.values()))
    c.save(D/"aliases.results",rows)
