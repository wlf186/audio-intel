"""Read-only paired audit of frozen meeting outputs. No private recordings."""

from collections import Counter
import json
from bisect import bisect_left

import numpy as np
from rapidfuzz.distance import Levenshtein

from scripts.identity_round10 import (
    cache,
    predict,
    score_data,
    metrics,
)
from scripts.speaker_round10 import sessions, R, load, norm, words_for
from scripts.accept_round10 import interval
from scripts.speaker_round8.score import match


def aligned(reference, words):
    """Match each hypothesis character at most once, even in overlap."""
    times = [(a + b) / 2 for a, b, _ in words]
    used = set()
    for a, b, s, text in sorted(reference):
        indices = [
            i
            for i in range(bisect_left(times, a), bisect_left(times, b))
            if i not in used
        ]
        used.update(indices)
        positions = [i for i in indices for _ in norm(words[i][2])]
        hyp = "".join(norm(words[i][2]) for i in indices)
        ref = norm(text)
        hits = []
        for op, i, j, left, h in Levenshtein.opcodes(ref, hyp):
            if op == "equal":
                hits.extend(positions[left:h])
        yield s, len(ref), hits


def separation(truth, turns, words, wi, actual, low):
    table = metrics.table(truth, turns)
    res = metrics.separation(table)
    m = table[2][1:, 1:]
    _, mapping = metrics.align(m)
    length = table[4].sum(1)
    minor = np.argsort(length, kind="stable")[: (len(length) + 3) // 4]
    recalled = sum(
        i in minor and m[i, j] * 2 > table[2][i + 1].sum() for j, i in mapping.items()
    )
    labels, lookup, *_ = match(words, turns, truth)
    errors = sum(
        len(norm(words[i][2]))
        for i, t in enumerate(wi)
        if t < len(actual) and actual[t] and low[t] and lookup[labels[i]] != actual[t]
    )
    return dict(der=res["der"], minor=int(recalled), total=len(minor), errors=errors)


def displayed(chunks, tracks, args, actual):
    from asr.meeting import render, timeline
    from asr import meeting_rules as rules
    from asr.pipeline import assemble

    old, ids, turns, bound = tracks
    all_ids = set(ids.values()) | set(bound.values()) | {e["s"] for e in args[1]}
    details = {s: dict(person_id=s, name=s) for s in all_ids}
    baseline = assemble(
        chunks,
        timeline(old),
        chunks[-1]["end"],
        True,
        voiceprint_matches={f"Speaker_{k}": details[s] for k, s in ids.items()},
    )
    labels = {
        s["id"]: s.get("voiceprint_match", {}).get("name", "")
        for s in baseline["speakers"]
    }
    state = dict(
        old=old,
        v=ids,
        turns=turns,
        bound=bound,
        alias=args[4],
        group=args[3],
        details=details,
    )
    result = {}
    counts = Counter()
    for key, out in [("v", None), ("nine", args[4]), ("bounded", rules.predict(*args))]:
        items = (
            baseline["segments"]
            if out is None
            else render(dict(state, out=out), chunks, True)
        )
        assert "".join(s["text"] for s in items) == baseline["text"]
        duration = {}
        rows = []
        for seg in items:
            name = (
                labels[seg["speaker"]]
                if out is None
                else seg.get("voiceprint_match", {}).get("name", "")
            )
            if name:
                y = actual[round(seg["start"] * 100) : round(seg["end"] * 100)]
                duration.setdefault(name, Counter()).update(y[y != ""].tolist())
                counts[key + "display"] += int(((y != "") & (y != name)).sum())
            for w in seg["words"]:
                rows.append(([w["start"], w["end"], w["text"]], name))
                i = round((w["start"] + w["end"]) * 50)
                if name and i < len(actual) and actual[i] and actual[i] != name:
                    counts[key + "displayerr"] += len(norm(w["text"]))
        assert [w for w, _ in rows] == [
            [w["start"], w["end"], w["text"]] for c in chunks for w in c["words"]
        ]
        for name, values in duration.items():
            counts[
                key
                + (
                    "people"
                    if values[name] * 2 > sum(values.values())
                    else "wrong_people"
                )
            ] += 1
        result[key] = np.asarray(
            [s for w, s in sorted(rows, key=lambda x: x[0][0] + x[0][1])]
        )
    return counts, result


def meeting(n):
    from pathlib import Path
    from scripts.speaker_round10 import D
    from asr import meeting_rules as rules

    args, tracks = cache(n, "tile")
    old, ids, new, bound = tracks
    data = score_data(n, tracks)
    actual, known = data[:2]
    np.testing.assert_array_equal(predict(*args), rules.predict(*args))
    if len(set(k for a, b, k in old)) > 8:
        new = old
        tracks = (old, ids, old, ids)
    path = Path("tmp/splab9/refresh") / (n + ".real")
    chunks = load(path if path.exists() else D / (n + ".real"))
    words = sorted(words_for(n), key=lambda w: w[0] + w[1])
    wi = np.array([round((a + b) * 50) for a, b, w in words])
    r, variants = displayed(chunks, tracks, args, actual)
    if new is old:
        for key in ["bounded", "nine"]:
            variants[key] = variants["v"]
            for suffix in ["people", "wrong_people", "display", "displayerr"]:
                r[key + suffix] = r["v" + suffix]
    for s, size, hits in aligned(load(R / (n + ".trans.json")), words):
        if s in known:
            r["ref"] += size
            for k, x in variants.items():
                r[k + "joint"] += int((x[hits] == s).sum())
    for k, x in variants.items():
        duration = 0
        for (a, b, _), name in zip(words, x):
            if name:
                y = actual[round(100 * a) : round(100 * b)]
                duration += int(((y != "") & (y != name)).sum())
        r[k + "bad_word_cs"] = duration
    from scripts.speaker_round10 import D

    low = np.load(D / (n + ".low.npy"))
    for key, labels in variants.items():
        for i, t in enumerate(wi):
            if t < len(actual) and actual[t] and low[t] and labels[i]:
                r[key + ("shownWeak" if labels[i] == actual[t] else "shownErr")] += len(
                    norm(words[i][2])
                )
    truth = load(R / (n + ".truth.json"))
    for k, t in [("v", old), ("nine", new)]:
        for key, value in separation(truth, t, words, wi, actual, low).items():
            r[k + key] = value
    return r


def main():
    rows = {n: meeting(n) for phase in ("dev", "one", "two") for n in sessions(phase)}
    assert len(rows) == 50
    totals = sum(rows.values(), Counter())
    print(json.dumps(dict(totals=totals, rows=rows)))
    for k in ["nine", "bounded"]:
        delta = [r[k + "joint"] - r["vjoint"] for r in rows.values()]
        regressed = {
            n
            for n, r in rows.items()
            if any(
                r[k + metric] > r["v" + metric] for metric in ["display", "displayerr"]
            )
        }
        print(
            k,
            interval(delta),
            sum(delta) - max(delta),
            sum(d > 0 for d in delta),
            sum(d < 0 for d in delta),
            sorted(regressed),
        )
        if k == "bounded":
            assert not regressed and interval(delta)[0] > 0 and sum(delta) > max(delta)
            for suffix in ["people", "shownWeak"]:
                assert totals[k + suffix] > totals["v" + suffix]
            assert (
                totals[k + "shownErr"] < totals["vshownErr"]
                and totals[k + "wrong_people"] <= totals["vwrong_people"]
            )
            assert (
                totals["nineder"] < totals["vder"]
                and totals["nineminor"] > totals["vminor"]
            )
            assert totals["nineerrors"] <= 0.8 * totals["verrors"]


def anonymous():
    """Score visible first-person claims after word clipping, including refusals."""
    from pathlib import Path
    from scripts.speaker_round10 import D, timeline, frames
    from scripts.split_round11 import confirmed_trials
    from scripts.speaker_round11 import meeting as fixture
    from asr import meeting_rules as rules
    from asr.meeting import render

    results = {k: Counter() for k in ["full", "only", "empty", "omit"]}
    for phase in ("dev", "one", "two"):
        for n in sessions(phase):
            path = Path("tmp/splab9/refresh") / (n + ".real")
            chunks = load(path if path.exists() else D / (n + ".real"))
            args, truth = fixture(n)
            old = timeline(n, "V")
            new = timeline(n, "N")
            past = frames(old, len(truth))
            covered = False
            for kind, target, rows, meta in confirmed_trials(n):
                r = results[kind]
                r["total"] += 1
                choice = rules.choose(rules.align(rows, meta, args[0], past))
                if not choice:
                    continue
                s = choice[0]["s"]
                empty = np.full(len(truth), "", dtype="U16")
                state = dict(
                    old=old,
                    v={},
                    turns=new,
                    bound={},
                    alias=empty.copy(),
                    group=args[0],
                    out=empty,
                    details={s: dict(name=s)},
                    choice=choice,
                    confidence=args[1],
                    meta=meta,
                )
                active = [
                    x for x in render(state, chunks, True) if x.get("voiceprint_match")
                ]
                if not active:
                    continue
                y = np.concatenate(
                    [
                        truth[round(x["start"] * 100) : round(x["end"] * 100)]
                        for x in active
                    ]
                )
                y = y[y != ""]
                hit = (
                    (y == s).sum() * 2 > len(y)
                    and kind != "empty"
                    and (kind != "only" or s == target)
                )
                r.update(
                    hit=int(hit),
                    wrong=int(not hit),
                    cs=len(y),
                    bad_cs=int((y != s).sum()),
                )
                if kind == "only" and hit and not covered:
                    r["meetings"] += 1
                    covered = True
                for x in active:
                    for w in x["words"]:
                        t = round((w["start"] + w["end"]) * 50)
                        if t < len(truth) and truth[t]:
                            count = len(norm(w["text"]))
                            r.update(chars=count, bad=count * int(truth[t] != s))
    print(json.dumps(results))
    assert (
        results["full"]["hit"] >= 40
        and results["only"]["hit"] >= 30
        and results["only"]["meetings"] >= 18
    )
    assert all(
        not r["wrong"] and r["bad"] * 100 <= r["chars"] and r["bad_cs"] * 100 <= r["cs"]
        for r in results.values()
    )


def omissions():
    """Rebuild the gallery for every omission, including first-name fallback."""
    from scripts.speaker_round10 import D
    from pathlib import Path
    from asr import meeting_rules as rules
    from asr.meeting import render
    from scripts.split_round11 import confirmed_trials

    total = Counter()
    for phase in ("dev", "one", "two"):
        for n in sessions(phase):
            path = Path("tmp/splab9/refresh") / (n + ".real")
            chunks = load(path if path.exists() else D / (n + ".real"))
            args, tracks = cache(n, "tile")
            truth, known = score_data(n, tracks)[:2]
            for target in sorted(known):
                args, tracks = cache(n, "tile", trial=target)
                old, ids, turns, bound = tracks
                grid = metrics.table(load(R / (n + ".truth.json")), old)
                base = metrics.identity(grid, known - {target}, ids)
                prior = metrics.identity(grid, known, ids)
                before = base["fa"] - prior["fa"]
                total.update(count=1, before=before)
                if len(set(k for _, _, k in old)) > 8:
                    total.update(after=before)
                    continue
                who = set(ids.values()) | {e["s"] for e in args[1]}
                state = dict(
                    old=old,
                    v=ids,
                    turns=turns,
                    bound=bound,
                    alias=args[4],
                    group=args[3],
                    out=rules.predict(*args),
                    details={s: dict(name=s) for s in who},
                )
                if not ids:
                    rows, meta = next(
                        (rows, meta)
                        for kind, t, rows, meta in confirmed_trials(n)
                        if kind == "omit" and t == target
                    )
                    state.update(
                        choice=rules.choose(rules.align(rows, meta, args[3], args[6])),
                        meta=meta,
                        confidence=2 * args[2].max(1) - args[2].sum(1),
                    )
                votes = {}
                for seg in render(state, chunks, True):
                    if "voiceprint_match" in seg:
                        name = seg["voiceprint_match"]["name"]
                        assert name != target
                        y = truth[round(100 * seg["start"]) : round(100 * seg["end"])]
                        votes.setdefault(name, Counter()).update(y[y != ""].tolist())
                total["after"] += int(
                    any(c[target] * 2 > sum(c.values()) for c in votes.values())
                )
    print(dict(total))
    assert total["count"] == 212 and total["after"] <= total["before"]


if __name__ == "__main__":
    main()
    anonymous()
    omissions()
