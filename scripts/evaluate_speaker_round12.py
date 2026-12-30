"""Paired evaluation against frozen R11 word and sentence units."""
from collections import Counter, defaultdict
from pathlib import Path
import json
import numpy as np

from scripts.speaker_readability import D, R, read, load, metrics, measure, sessions, size, truth, named
from scripts.speaker_round12 import segment, confirm, corroborate
from scripts.speaker_final_audit import aligned
from scripts.identity_round10 import cache
from asr.meeting_rules import runs


def compare(base, candidate, ref, annotation, overlap, speakers):
    counts = measure(candidate, ref, annotation, list(map(named, candidate)), [True]*len(candidate))
    for key in ("switches", "collapsed", "short_wrong", "short_named", "named", "wrong"):
        counts[key] = 0
    def stream(rows):
        return [(w["text"], w["start"], w["end"]) for s in rows for w in s["words"]]
    assert stream(base) == stream(candidate)
    assert "".join(s["text"] for s in base) == "".join(s["text"] for s in candidate)
    output = iter((named(s), s["speaker"]) for s in candidate for w in s["words"])
    previous = None
    for s in base:
        items = [(w, next(output)) for w in s["words"]]
        real = truth(s, ref)
        if real and items:
            names = {name for _, (name, _) in items if name}
            if names:
                counts["named"] += 1
                counts["wrong"] += int(names != {real})
                if 1 <= size(s) <= 2:
                    counts["short_named"] += 1
                    counts["short_wrong"] += int(names != {real})
            if previous and 0 <= s["start"]-previous[0] <= .3001:
                same = previous[2] == next(x for x in items[0][1] if x)
                counts["switches" if real == previous[1] else "collapsed"] += int(same != (real == previous[1]))
            previous = s["end"], real, next(x for x in items[-1][1] if x)
        else:
            previous = None
        for w, (name, _) in items:
            ix = round((w["start"]+w["end"])*50)
            if ix < len(ref) and name:
                if ref[ix] == name:
                    counts["correct_chars"] += size(w)
                if overlap[:, ix].sum() > 1:
                    counts["overlap_named"] += size(w)
                    if name not in speakers or not overlap[speakers.index(name), ix]:
                        counts["overlap_wrong"] += size(w)
    return counts


def failures(counts, baseline, meetings):
    """Only a passed paired screen may advance to independent validation."""
    limits = {
        "fragment_rate": counts["short"] <= .18 * counts["rows"],
        "internal_fragments": counts["inner"] <= 334,
        "identity_switches": counts["switches"] <= 583,
        "short_precision": counts["short_named"] > 0 and
                           counts["short_wrong"] * 100 <= counts["short_named"] * 3,
        "wrong_characters": counts["bad_chars"] <= baseline["bad_chars"],
        "wrong_time": counts["bad_cs"] <= baseline["bad_cs"],
        "joint": counts["joint"] >= baseline["joint"],
        "diarization": counts["der_sum"] <= baseline["der_sum"],
        "minor_recall": counts["minor"] >= baseline["minor"],
        "weak_speech": counts["weak_errors"] <= baseline["weak_errors"],
        "complete": meetings == 50 and baseline["rows"] == 17142,
    }
    return [metric for metric, passed in limits.items() if not passed]


def evaluate(modes, candidate, check, extra=None, *, include_base=False, pairs=None):
    totals = defaultdict(Counter)
    evaluated = set()
    for phase in ("dev", "one", "two"):
        for n in sessions(phase):
            if n in evaluated:
                raise ValueError("Repeated meeting")
            evaluated.add(n)
            data, ref, args = read(n)
            base = [dict(s, _index=i) for i, s in enumerate(x for x in data if x["text"].strip())]
            path = Path("tmp/splab9/refresh") / (n+".real")
            chunks = load(path if path.exists() else D/(n+".real"))
            ann = load(R/(n+".trans.json"))
            labels = load(R/(n+".truth.json"))
            speakers, _, _, _, overlap, _ = metrics.table(labels, [])
            trials = load(D/(n+".check"))["V"]["trials"]
            known = set(trials)-{"full"}
            verified = {int(k): v for k,v in trials["full"].items()}
            words = [(w["start"],w["end"],w["text"]) for s in base for w in s["words"]]
            order = sorted(range(len(words)), key=lambda i: sum(words[i][:2]))
            hits = [(who, ix) for who, _, ix in aligned(ann, [words[i] for i in order]) if who in known]
            old, _, turns, _ = cache(n, "tile")[1]
            low = np.load(D/(n+".low.npy"))
            for mode, *options in modes:
                out = base
                timeline = turns if args is not None else old
                if mode != "r11" and args is not None:
                    _, rows, post, *_ = args
                    out, raw = candidate(chunks, post, rows, args[-1], verified, args[0], mode, *options, **({"base": base} if include_base else {}))
                    grid = np.full(len(post), -1)
                    for a,b,k in raw:
                        grid[a:b] = k
                    for s in out:
                        for w in s["words"]:
                            span = grid[round(w["start"]*100):round(w["end"]*100)]
                            span[span>=0] = int(s["speaker"][8:])
                    timeline = [[a/100,b/100,k] for a,b,k in runs(grid)]
                    out = [dict(s, _index=i) for i,s in enumerate(out)]
                counts = compare(base, out, ref, ann, overlap, speakers)
                if extra is not None:
                    counts.update(extra(out, ref))
                names = np.array([named(s) for s in out for w in s["words"]])[order]
                counts["joint"] = sum(int((names[ix] == who).sum()) for who,ix in hits)
                table = metrics.table(labels, timeline)
                counts["der_sum"] = metrics.separation(table)["der"]
                matrix = table[2][1:,1:]
                mapping = metrics.align(matrix)[1]
                minor = np.argsort(table[4].sum(1),kind="stable")[:(len(speakers)+3)//4]
                counts["minor"] = int(sum(i in minor and 2*matrix[i,j]>table[2][i+1].sum()
                                          for j,i in mapping.items()))
                lookup = {f"Speaker_{table[1][j]}":speakers[i] for j,i in mapping.items()}
                for s in out:
                    for w in s["words"]:
                        t = round(50*(w["start"]+w["end"]))
                        if t < len(ref) and ref[t] and low[t] and lookup.get(s["speaker"]) != ref[t]:
                            counts["weak_errors"] += size(w)
                if include_base:
                    if mode == "r11":
                        original_counts = counts
                    else:
                        for key in ("bad_chars", "bad_cs"):
                            field = "best_gain_" + key
                            gain = original_counts[key] - counts[key]
                            totals[mode][field] = max(totals[mode][field], gain)
                if pairs is not None:
                    pair = pairs.setdefault(n, {})
                    pair[mode] = counts
                    delta = counts["joint"] - pair["r11"]["joint"]
                    if delta:
                        totals[mode]["wins" if delta > 0 else "losses"] += 1
                totals[mode].update(counts)
                print(json.dumps([phase, n, mode, counts]), flush=True)
        print(json.dumps(["total", phase, totals]), flush=True)


    for mode, counts in totals.items():
        if mode != "r11":
            print(json.dumps(dict(mode=mode, failed=check(counts, totals["r11"], len(evaluated)))))


def candidate(chunks, post, rows, past, verified, meta, mode, penalty, protect, floor, edge, guard):
    out, raw = segment(chunks, post, rows, penalty, protect)
    if mode != "track":
        confirm(out, post, past, verified, floor, edge, guard)
    if mode not in {"context", "track"}:
        corroborate(out, meta, rows, post, mode)
    return out, raw


def main():
    modes = [
        ("r11", 0, 0, 0, 0, 0),
        ("context", .6, 1., .65, 0, 0),
        ("track", .6, 1., .65, 0, 0),
        ("stable", .6, 1., .65, 0, 0),
        ("selective", .6, 1., .65, 0, 0),
        ("local", .6, 1., .65, 0, 0),
        ("core", .6, 1., .65, 0, 0),
        ("combined", .6, .3, .65, 5, .12)]
    evaluate(modes, candidate, failures)


if __name__ == "__main__":
    main()
