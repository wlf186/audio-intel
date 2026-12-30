"""Frozen word-level per-person evaluation. Only this module sees references."""

from collections import Counter
import json
import sys
import numpy as np
from scripts.speaker_readability import read, load, R, D, OUT, sessions, named, size, metrics
from pathlib import Path
from scripts.speaker_plus import preserve
from scripts.speaker_round14 import review
from scripts.evaluate_speaker_plus import product
from scripts.evaluate_speaker_round12 import compare
from scripts.speaker_final_audit import aligned


def coverage(out, ref, known):
    total = Counter()
    correct = Counter()
    for s in out:
        for w in s["words"]:
            i = round((w["start"] + w["end"]) * 50)
            if i < len(ref) and ref[i] in known:
                key = ref[i]
                total[key] += size(w)
                if named(s) == key:
                    correct[key] += size(w)
    scores = [correct[k] / total[k] for k in sorted(total) if total[k]]
    return dict(
        coverage=100 * sum(scores) / len(scores),
        eligible=len(scores),
        missing=sum(x == 0 for x in scores),
    )


def run(phase, modes):
    for n in sessions(phase):
        data, ref, args = read(n)
        base = [dict(s, _index=i) for i, s in enumerate(x for x in data if x["text"].strip())]
        path = Path("tmp/splab9/refresh") / (n + ".real")
        chunks = load(path if path.exists() else D / (n + ".real"))
        ann = load(R / (n + ".trans.json"))
        speakers, _, _, _, ov, _ = metrics.table(load(R / (n + ".truth.json")), [])
        trials = load(D / (n + ".check"))["V"]["trials"]
        known = set(trials) - {"full"}
        verified = {int(k): v for k, v in trials["full"].items()}
        words = [(w["start"], w["end"], w["text"]) for s in base for w in s["words"]]
        order = sorted(range(len(words)), key=lambda i: sum(words[i][:2]))
        hits = [(who, ix) for who, _, ix in aligned(ann, [words[i] for i in order]) if who in known]
        if args:
            meta, rows, post, *_, past = args
            lines, _ = review(chunks, post, rows, past, verified, base)
            with np.load(OUT / (n + ".tile.npz")) as z:
                vectors = z["v"][len(z["refs"]) :]
        for mode in modes:
            out = base
            if args and mode != "r11":
                if mode == "plus":
                    out = preserve(lines, post, base, rows, verified)
                else:
                    from asr.meeting_r15 import refine

                    details = {e["s"]: dict(person_id=e["s"], name=e["s"]) for e in rows}
                    out = refine(chunks, base, post, past, verified, details, (rows, meta, vectors))
                out = [dict(s, _index=i) for i, s in enumerate(out)]
            c = compare(base, out, ref, ann, ov, speakers)
            c.update(product(out, ref))
            c.update(coverage(out, ref, known))
            names = np.array([named(s) for s in out for w in s["words"]])[order]
            c["joint"] = sum(int((names[ix] == who).sum()) for who, ix in hits)
            print(json.dumps([n, mode, c]), flush=True)


def summarize(records):
    paired = {}
    for n, mode, counts in records:
        pair = paired.setdefault(n, {})
        if mode in pair:
            raise ValueError("Duplicate meeting result")
        pair[mode] = Counter(counts)
    if len(paired) != 50 or any(set(pair) != {"r11", "plus", "r15"} for pair in paired.values()):
        raise ValueError("Expected the full 50-meeting comparison")
    totals = {}
    for mode in ("r11", "plus", "r15"):
        totals[mode] = sum((row[mode] for row in paired.values()), Counter())
    baseline = totals["r11"]
    if (baseline["people"], baseline["bad_chars"], baseline["bad_cs"]) != (169, 2471, 50532):
        raise ValueError("Unexpected reference scores")
    for mode, c in totals.items():
        delta = {n: row[mode]["coverage"] - row["r11"]["coverage"] for n, row in paired.items()}
        c["wins"] = sum(v >= 1 for v in delta.values())
        c["losses"] = sum(v <= -5 for v in delta.values())
        c["average"] = c["coverage"] / len(delta)
        c["precision"] = c["correct_chars"] / max(c["correct_chars"] + c["bad_chars"], 1)
        for key in ("bad_chars", "bad_cs"):
            diff = [r[mode][key] - r["r11"][key] for r in paired.values()]
            c["without_best_" + key] = sum(diff) - min(diff)
        c["worst"] = sorted(delta.items(), key=lambda t: t[1])[:5]
    c = totals["r15"]
    checks = dict(
        coverage=c["average"] >= baseline["average"] + 5,
        wins=c["wins"] >= 30,
        losses=c["losses"] <= 5,
        people=c["people"] >= 170,
        absent=c["absent"] == 0,
        precision=c["precision"] >= baseline["precision"],
        bad_chars=c["bad_chars"] <= baseline["bad_chars"],
        bad_time=c["bad_cs"] <= baseline["bad_cs"],
        fragments=c["inner"] <= 150,
        anonymous=c["fragment_only"] <= 3,
    )
    return dict(
        metrics=totals,
        failed=[k for k, v in checks.items() if not v],
        robust=all(c["without_best_" + k] <= 0 for k in ("bad_chars", "bad_cs")),
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["summary"]:
        print(json.dumps(summarize(map(json.loads, sys.stdin))))
    else:
        for phase in sys.argv[1:]:
            run(phase, ("r11", "plus", "r15"))
