"""Compare deployed R11 with R14 and a conservative hybrid on the same words."""

from collections import Counter, defaultdict
import json
from scripts.speaker_readability import named, size
from scripts.evaluate_speaker_round12 import evaluate
from scripts.speaker_round14 import review as r14
from scripts.speaker_plus import review


def product(out, ref):
    durations = defaultdict(Counter)
    anon = defaultdict(list)
    c = Counter()
    for s in out:
        name = named(s)
        if name:
            y = ref[round(s["start"] * 100) : round(s["end"] * 100)]
            durations[name].update(y[y != ""].tolist())
        elif size(s):
            anon[s["speaker"]].append(size(s))
    speakers = set(ref)
    for name, totals in durations.items():
        c["people" if 2 * totals[name] > sum(totals.values()) else "wrong_people"] += 1
        c["absent"] += int(name not in speakers)
        c["right_cs"] += totals[name]
    c["fragment_only"] = sum(max(group) <= 2 for group in anon.values())
    c["anon"] = len(anon)
    return c


def candidate(chunks, post, rows, past, verified, meta, mode, base):
    return (r14 if mode == "r14" else review)(chunks, post, rows, past, verified, base)


def failures(c, b, n):
    checks = dict(
        consistency=c["wins"] > c["losses"],
        complete=n == 50 and b["joint"] == 143240,
        people=c["people"] >= b["people"],
        absent=c["absent"] <= b["absent"],
        wrong_people=c["wrong_people"] <= b["wrong_people"],
        wrong_chars=c["bad_chars"] <= b["bad_chars"],
        wrong_time=c["bad_cs"] <= b["bad_cs"],
        joint=c["joint"] >= b["joint"],
        fragments=10 * c["inner"] <= 3 * b["inner"],
        fragment_only=c["fragment_only"] < b["fragment_only"],
    )
    return [k for k, v in checks.items() if not v]


def report_regressions(pairs):
    """Keep meeting-level losses visible even when the pooled score improves."""
    for mode in ("r14", "plus"):
        deltas = []
        for meeting, scores in pairs.items():
            baseline = scores["r11"]
            delta = {
                key: scores[mode][key] - baseline[key]
                for key in ("joint", "people", "bad_chars", "bad_cs")
            }
            deltas.append(dict(meeting=meeting, **delta))
        print(json.dumps(dict(mode=mode, worst=sorted(deltas, key=lambda d: d["joint"])[:5])))


if __name__ == "__main__":
    pairs = {}
    evaluate(
        [("r11",), ("r14",), ("plus",)],
        candidate,
        failures,
        product,
        include_base=True,
        pairs=pairs,
    )
    report_regressions(pairs)
