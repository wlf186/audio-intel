from scripts.speaker_round14 import review
from scripts.evaluate_speaker_round12 import evaluate
from scripts.evaluate_speaker_round13 import transitions, failures as previous
from scripts.speaker_readability import size, truth, named


def extra(out, ref):
    c = transitions(out, ref)
    for s in out:
        if 1 <= size(s) <= 2 and named(s) and (who := truth(s, ref)):
            c["visible_ok" if who == named(s) else "visible_wrong"] += 1
    return c


def candidate(chunks, post, rows, past, verified, meta, mode, pause, base):
    return review(chunks, post, rows, past, verified, base, pause)


def failures(counts, baseline, meetings):
    failed = previous(counts, baseline, meetings)
    correct = counts["short_named"] - counts["short_wrong"]
    visible = counts["visible_ok"]
    for key, passed in {
        "fixed_coverage": correct >= 900,
        "visible_coverage": visible >= 200,
        "fixed_precision": correct >= 19 * counts["short_wrong"],
        "visible_precision": visible >= 19 * counts["visible_wrong"],
        "release_visible_precision": 3 * visible >= 97 * counts["visible_wrong"],
        "inner_limit": counts["inner"] <= 110,
        "overlap": counts["overlap_wrong"] <= 46,
        "character_limit": counts["bad_chars"] <= 2186,
        "duration_limit": counts["bad_cs"] <= 46475,
        "robust_characters": counts["bad_chars"] + counts["best_gain_bad_chars"]
        <= baseline["bad_chars"],
        "robust_duration": counts["bad_cs"] + counts["best_gain_bad_cs"] <= baseline["bad_cs"],
    }.items():
        if not passed:
            failed.append(key)
    return failed


if __name__ == "__main__":
    evaluate([("r11",), ("r14", 0.15)], candidate, failures, extra, include_base=True)
