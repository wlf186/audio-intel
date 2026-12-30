"""Offline paired screen. No model calls, writes or reference access in inference."""

from scripts.identity_round10 import cache, metrics
from scripts.speaker_round10 import D, R, load, norm, sessions, OUT
from asr.meeting import render, timeline
from asr import meeting_rules as rules
from asr.pipeline import assemble
from pathlib import Path
from collections import Counter, defaultdict
import re

import numpy as np


def read(n):
    args, (o, v, t, b) = cache(n, "tile")
    path = Path("tmp/splab9/refresh") / (n + ".real")
    chunks = load(path if path.exists() else D / (n + ".real"))
    speakers, _, _, _, ref, _ = metrics.table(load(R / (n + ".truth.json")), [])
    ref = np.where(ref.sum(0) == 1, np.array(speakers)[ref.argmax(0)], "")

    base = assemble(
        chunks,
        timeline(o),
        chunks[-1]["end"],
        True,
        voiceprint_matches={
            f"Speaker_{k}": dict(name=s, person_id=s) for k, s in v.items()
        },
    )["segments"]
    if len(set(k for a, h, k in o)) > 8:
        return base, ref, None
    meta, rows, post, group, alias, bound, past = args
    extra = {}
    if not v:
        with np.load(OUT / f"{n}.tile.npz") as z:
            m = z["meta"]
            ok = m[:, 3] > 0
            rows = rules.align(
                rules.rank(
                    z["refs"],
                    np.concatenate(
                        [z["v"][: len(z["refs"])], z["v"][len(z["refs"]) :][ok]]
                    ),
                    m[ok],
                ),
                m[ok],
                group,
                past,
            )
            second = load(D / (n + ".check"))["N"]["trials"]["full"]
            for e in rows:
                e["confirmed"] = second.get(str(e["k"])) == e["s"]
            extra = dict(
                choice=rules.choose(rows),
                meta=m[ok],
                confidence=2 * post.max(1) - post.sum(1),
            )

    details = {
        s: dict(person_id=s, name=s)
        for s in (set(v.values()) | set(b.values()) | {e["s"] for e in rows})
    }
    stage = assemble(chunks, timeline(t), chunks[-1]["end"], True)["segments"]
    final = render(
        dict(
            old=o,
            v=v,
            turns=t,
            bound=b,
            alias=alias,
            group=group,
            details=details,
            out=rules.predict(*args),
            **extra,
        ),
        chunks,
        True,
    )
    assert (
        "".join(x["text"] for x in final)
        == "".join(x["text"] for x in stage)
        == "".join(x["text"] for x in base)
    )
    return final, ref, args


def truth(s, ref):
    ix = [round((w["start"] + w["end"]) * 50) for w in s["words"] if norm(w["text"])]
    if not ix or max(ix) >= len(ref):
        return ""
    real = set(ref[ix])
    return next(iter(real)) if len(real) == 1 else ""


def close(a, b):
    return (
        a
        and b
        and a["speaker"] == b["speaker"]
        and -0.00001 <= b["start"] - a["end"] <= 0.30001
    )


def size(s):
    return len(norm(s["text"]))


named = lambda s: (
    s["speaker_label"]
    if s and s["speaker_label"] != s["speaker"].replace("_", " ")
    else ""
)


def review(ss, args, mode):
    labels = [named(s) for s in ss]
    cuts = [True] * len(ss)
    if args is None or mode == "R11":
        return labels, cuts
    meta, rows, post, group, alias, bound, past = args
    top = post.argmax(1)
    confidence = 2 * post.max(1) - post.sum(1)
    original = labels.copy()
    seen = {e["s"]: e for e in rules.select(rows).values()}
    if "B" in mode:
        for i, s in enumerate(ss):
            if not 1 <= size(s) <= 2 or s["end"] - s["start"] > 1:
                continue
            k = int(s["speaker"][8:])
            a, b = round(s["start"] * 100), round(s["end"] * 100)
            if a >= b or b > len(post):
                continue
            neighbors = [
                j
                for j in (i - 1, i + 1)
                if 0 <= j < len(ss)
                and close(ss[min(i, j)], ss[max(i, j)])
                and not re.search("[。！？!?…]$", ss[min(i, j)]["text"].strip())
            ]
            candidates = {
                original[j] for j in neighbors if original[j] and size(ss[j]) >= 3
            }
            if len(candidates) != 1 or labels[i]:
                continue
            who = candidates.pop()
            if bound.get(k, who) != who:
                continue
            ix = slice(a, b)
            agree = (top[ix] == k) & (group[ix] == k)
            if (
                not agree.all()
                or (confidence[ix] < -0.05).any()
                or np.mean(post[ix, k]) < 0.6
            ):
                continue
            support = (alias[ix] == who).mean() >= 0.8
            e = seen.get(who)
            if e and e["k"] == k:
                fits = (meta[:, 0] <= a) & (meta[:, 1] >= b) & (meta[:, 2] == k)
                support |= np.any(
                    fits & (e["local"].min(1) >= 0.45) & (e["margin"].min(1) >= 0.12)
                )
            if mode == "AB-strict":
                support = (
                    support
                    and len(neighbors) == 2
                    and all(original[j] == who for j in neighbors)
                    and np.mean(confidence[ix]) >= 0.55
                    and (alias[ix] == who).all()
                )
            if support:
                labels[i] = who
    run = 0
    for i in range(1, len(ss)):
        left, right = ss[i - 1 : i + 1]
        if "A" not in mode and original[i - 1] == original[i]:
            continue
        if (
            not close(left, right)
            or labels[i - 1] != labels[i]
            or re.search("[。！？!?…]$", left["text"].strip())
        ):
            run = i
            continue
        if right["end"] - ss[run]["start"] > 18 or min(size(left), size(right)) > 2:
            run = i
            continue
        a, b = round(left["end"] * 100), round(right["start"] * 100)
        k = int(right["speaker"][8:])
        if np.any((top[a:b] != k) & (confidence[a:b] > 0.2)):
            run = i
            continue
        cuts[i] = False
    return labels, cuts


def measure(ss, ref, ann, labels, cuts):
    c = Counter()
    real = [truth(s, ref) for s in ss]
    groups = []
    for i, (s, h, v) in enumerate(zip(ss, labels, real)):
        if cuts[i]:
            groups.append([])
        groups[-1].append(s)
        if v and h:
            c["named"] += 1
            c["wrong"] += int(h != v)
            if 1 <= size(s) <= 2:
                c["short_named"] += 1
                c["short_wrong"] += int(h != v)
        if (
            i
            and real[i - 1]
            and v
            and -0.0001 <= s["start"] - ss[i - 1]["end"] <= 0.3001
        ):
            same = (labels[i - 1] or ss[i - 1]["speaker"]) == (h or s["speaker"])
            if real[i - 1] == v:
                c["switches"] += int(not same)
            else:
                c["collapsed"] += int(same)
        for w in s["words"]:
            t = round(50 * (w["start"] + w["end"]))
            if t < len(ref) and ref[t] and h and ref[t] != h:
                c["bad_chars"] += len(norm(w["text"]))
    for g in groups:
        c["rows"] += 1
        s = dict(
            text="".join(r["text"] for r in g), words=[w for r in g for w in r["words"]]
        )
        h = labels[g[0]["_index"]]
        if h:
            y = ref[round(g[0]["start"] * 100) : round(g[-1]["end"] * 100)]
            c["bad_cs"] += int(((y != "") & (y != h)).sum())
        if not 1 <= size(s) <= 2:
            continue
        c["short"] += 1
        v = truth(s, ref)
        if not v:
            continue
        x = [w for w in s["words"] if norm(w["text"])]
        a, b = x[0]["start"], x[-1]["end"]
        actual = [z for z in ann if z[0] <= (a + b) / 2 < z[1] and z[2] == v]
        if len(actual) == 1:
            l, r, _, txt = actual[0]
            if (
                len(norm(txt)) >= 5
                and l + 0.1 <= a
                and b + 0.1 <= r
                and norm(s["text"]) in norm(txt)
            ):
                c["inner"] += 1
    return c


def main():
    import json

    totals = defaultdict(Counter)
    paired = defaultdict(list)
    for phase in ["dev", "one", "two"]:
        for n in sessions(phase):
            rows, ref, args = read(n)
            ss = [
                dict(s, _index=i)
                for i, s in enumerate(x for x in rows if x["text"].strip())
            ]
            ann = load(R / (n + ".trans.json"))
            for m in ["R11", "A", "B", "AB", "AB-strict"]:
                h, c = review(ss, args, m)
                result = measure(ss, ref, ann, h, c)
                totals[m].update(result)
                paired[m].append(result)
                print(json.dumps([phase, n, m, result]), flush=True)
        print(json.dumps(["cumulative", phase, totals]), flush=True)

    rng = np.random.default_rng(42)
    samples = rng.integers(len(paired["R11"]), size=(10000, len(paired["R11"])))
    for name, scores in paired.items():
        for key in ("switches", "bad_chars", "inner", "bad_cs"):
            diff = np.array(
                [a[key] - b[key] for a, b in zip(scores, paired["R11"], strict=True)]
            )
            ci = np.percentile(diff[samples].sum(1), [2.5, 97.5])
            print(
                json.dumps(
                    [name, key, int(diff.sum()), ci.tolist(), int((diff > 0).sum())]
                )
            )


if __name__ == "__main__":
    main()
