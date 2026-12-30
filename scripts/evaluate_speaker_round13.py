"""Paired evaluation against frozen R11 word and sentence units."""

from collections import Counter
from scripts.speaker_readability import size
from scripts.speaker_round13 import review
from scripts.evaluate_speaker_round12 import evaluate


def transitions(out, ref):
    counts = Counter()
    previous = None
    for s in out:
        for w in s["words"]:
            if not size(w):
                continue
            ix = round(50 * (w["start"] + w["end"]))
            who = ref[ix] if ix < len(ref) else ""
            if who and previous and previous[1] and 0 <= w["start"] - previous[0] <= 0.3001:
                key = "change" if who != previous[1] else "same"
                counts[key] += 1
                counts[key + "_split"] += int(previous[2] != s["speaker"])
            previous = w["end"], who, s["speaker"]
    return counts


def failures(counts, baseline, meetings):
    """Only a passed paired screen may advance to independent validation."""
    limits = {
        "fragment_rate": counts["short"] <= 0.15 * counts["rows"],
        "internal_fragments": counts["inner"] <= 334,
        "identity_switches": counts["switches"] <= 583,
        "short_precision": counts["short_named"] * 400
        <= 438 * (counts["short_named"] - counts["short_wrong"]),
        "correct": counts["short_named"] - counts["short_wrong"] >= 800,
        "boundaries": counts["change"] == baseline["change"] == 839
        and counts["change_split"] >= baseline["change_split"],
        "release_precision": counts["short_named"] > 0
        and counts["short_wrong"] * 100 <= counts["short_named"] * 3,
        "wrong_characters": counts["bad_chars"] <= baseline["bad_chars"],
        "wrong_time": counts["bad_cs"] <= baseline["bad_cs"],
        "joint": counts["joint"] >= baseline["joint"],
        "diarization": counts["der_sum"] <= 5.0,
        "minor_recall": counts["minor"] >= baseline["minor"],
        "weak_speech": counts["weak_errors"] <= baseline["weak_errors"],
        "complete": meetings == 50 and baseline["rows"] == 17142,
    }
    return [metric for metric, passed in limits.items() if not passed]


def candidate(chunks, post, rows, past, verified, meta, mode):
    return review(chunks, post, rows, past, verified)


if __name__ == "__main__":
    evaluate([("r11",), ("r13",)], candidate, failures, transitions)
