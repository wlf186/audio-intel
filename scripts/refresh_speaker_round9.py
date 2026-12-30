"""Recheck historical caches whose original exporter omitted point timestamps."""
from unittest.mock import patch

from scripts import round9_review as review, speaker_round9 as lab, score_round9
from scripts.speaker_round8 import decode, gaps
from scripts.speaker_round9 import OUT, R, load, save


def refresh() -> None:
    work = OUT / "refresh"
    work.mkdir(exist_ok=True)
    names = [n for n in load(OUT / "real.json")["rows"] if (R / (n + ".words.json")).exists()]
    old = {n: gaps.original(n) for n in names}
    # Use the existing source paths while avoiding the truncated word cache.
    ranges = decode.ranges
    with patch.object(decode, "R", work), patch.object(decode, "D", work), \
            patch.object(decode, "ranges", lambda _, n: ranges(R, n)):
        for n in names:
            with patch.object(decode, "load", return_value={"refresh": {"real": [n]}}):
                decode.run("refresh", "real")
    with patch.object(gaps, "D", work), patch.object(gaps, "R", work):
        full = {n: gaps.original(n) for n in names}
        with patch.object(lab, "OUT", work):
            lab.decode(names, "AD", "short")
    diffs = {n: dict(points=sum(a == b for a, b, _ in full[n]),
                     same=[w for w in full[n] if w[0] != w[1]] == old[n]) for n in names}
    print(diffs)
    save(work / "comparison.json", diffs)
    for n in load(OUT / "real.json")["rows"]:
        if n not in full:
            for mode in ("shortA", "shortD"):
                save(work / f"{n}.{mode}", load(OUT / f"{n}.{mode}"))
    with patch.object(review, "original", lambda n: full[n] if n in full else gaps.original(n)), \
            patch.object(review, "OUT", work), patch.object(score_round9, "OUT", work):
        review.review()
        from scripts import audit_speaker_round9 as audit
        from scripts.speaker_round8 import score, iterate
        from scripts.round9_review import bootstrap
        with patch.object(audit, "original", review.original), patch.object(score, "original", review.original):
            added = audit.added_words()
            errors = []
            for n in load(work / "real.json")["rows"]:
                turns, _ = score_round9.attribution(n)
                before = score.real(n, iterate.timeline(n, "V"))
                after = score.real(n, turns)
                errors.append([*before[1], *after[1], *before[0], *after[0]])
            totals = score.np.sum(errors, axis=0).tolist()
            gains = [int(r[1] - r[3]) for r in errors]
            result = dict(added=added, totals=totals, net=sum(gains), ci=bootstrap(gains),
                          without_best=sum(gains)-max(gains))
            save(work / "attribution.json", result)
            print(result)


if __name__ == "__main__":
    refresh()
