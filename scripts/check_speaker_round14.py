"""Counterfactual gallery audit using frozen meeting decisions."""

from collections import Counter
from pathlib import Path
import numpy as np
from asr import meeting_rules as rules
from asr.meeting import render
from scripts.identity_round10 import cache
from scripts.speaker_readability import D, OUT, load, read, sessions, named
from scripts.speaker_round14 import review as review14


def majority_error(out, ref, target):
    votes = {}
    for s in out:
        name = named(s)
        if not name:
            continue
        assert name != target
        y = ref[round(100 * s["start"]) : round(100 * s["end"])]
        votes.setdefault(name, Counter()).update(y[y != ""].tolist())
    return any(c[target] * 2 > sum(c.values()) for c in votes.values())


def main(review=review14, label="r14"):
    counts = Counter()
    for phase in ("dev", "one", "two"):
        for n in sessions(phase):
            base, ref, full = read(n)
            path = Path("tmp/splab9/refresh") / (n + ".real")
            chunks = load(path if path.exists() else D / (n + ".real"))
            trials = load(D / (n + ".check"))
            enrolled = set(trials["V"]["trials"]) - {"full"}
            if full is None:
                counts["fallback"] += len(enrolled)
                continue
            base = [s for s in base if s["text"].strip()]
            meta, rows, p, *_, past = full
            with np.load(OUT / (n + ".tile.npz")) as z:
                refs, v = z["refs"], z["v"]
            expected = None
            for target in [None, "empty", *sorted(enrolled)]:
                keep = ~np.isin(refs, list(enrolled)) if target == "empty" else refs != target
                reduced = np.concatenate([v[: len(refs)][keep], v[len(refs) :]])
                candidates = rules.evidence(refs[keep], reduced, meta, method="center")
                if target is None:
                    original = base
                    verified = {int(k): x for k, x in trials["V"]["trials"]["full"].items()}
                elif target == "empty":
                    verified = {}
                    original = [
                        dict(s, voiceprint_match=None, speaker_label=s["speaker"].replace("_", " "))
                        for s in base
                    ]
                else:
                    args, (old, verified, turns, bound) = cache(n, "tile", trial=target)
                    details = {
                        u: dict(name=u, person_id=u)
                        for u in (
                            set(verified.values())
                            | set(bound.values())
                            | {e["s"] for e in candidates}
                        )
                    }
                    state = dict(
                        old=old,
                        v=verified,
                        turns=turns,
                        bound=bound,
                        group=args[3],
                        alias=args[4],
                        details=details,
                        out=rules.predict(*args),
                    )
                    if not verified:
                        valid = meta[:, 3] > 0
                        clips = np.concatenate([v[: len(refs)][keep], v[len(refs) :][valid]])
                        ranked = rules.align(
                            rules.rank(refs[keep], clips, meta[valid]), meta[valid], args[3], past
                        )
                        second = trials["N"]["trials"][target]
                        for e in ranked:
                            e["confirmed"] = second.get(str(e["k"])) == e["s"]
                        state.update(
                            choice=rules.choose(ranked),
                            meta=meta[valid],
                            confidence=2 * p.max(1) - p.sum(1),
                        )
                    original = [s for s in render(state, chunks, True) if s["text"].strip()]
                out, _ = review(chunks, p, candidates, past, verified, original)
                if label == "r15":
                    from scripts.speaker_round15 import restore

                    out = restore(
                        out, p, original, candidates, verified, meta, v[len(refs) :], past
                    )
                keys = [(s["speaker"], s["start"], s["end"], s["text"]) for s in out]
                if label in ("plus", "r15"):
                    # Retaining named spans may change display breaks, never word ownership.
                    keys = [
                        (s["speaker"], w["start"], w["end"], w["text"])
                        for s in out
                        for w in s["words"]
                    ]
                if target is None:
                    expected = keys
                else:
                    assert keys == expected
                    if target == "empty":
                        counts.update(distractors=1, accepted=int(any(map(named, out))))
                    else:
                        counts.update(
                            omissions=1,
                            r11=int(majority_error(original, ref, target)),
                            **{label: int(majority_error(out, ref, target))},
                        )
        print(phase, dict(counts), flush=True)


if __name__ == "__main__":
    import sys

    if "--r15" in sys.argv:
        main(review14, "r15")
    elif "--plus" in sys.argv:
        from scripts.speaker_plus import review

        main(review, "plus")
    else:
        main()
