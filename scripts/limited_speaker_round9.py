"""Limit anonymous changes to a bounded duration per recording. Offline only."""
import hashlib
from collections import Counter
from pathlib import Path
from unittest.mock import patch
import sys

from scripts import multiscale_speaker_round9 as multi, audit_speaker_round9 as audit
from scripts.multiscale_speaker_round9 import context, voice, frozen, lab, frames, OUT, save
from scripts.speaker_round8_result import paired
from scripts.speaker_round9 import load, names, D


def seal():
    frozen.seal()
    paths = [Path(m.__file__) for m in (multi, voice, context)]
    paths += [Path(__file__), Path("scripts/bridge_speaker_round9.py")]
    hashes = {f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in paths}
    dest = OUT / "limited.seal"
    if not dest.exists():
        save(dest, hashes)
    if load(dest) != hashes:
        raise ValueError("Changed experimental candidate")


def limited(inputs, proposal, seconds=8):
    _, turns, _, track, spans, _ = inputs
    if proposal == turns:
        return turns
    new = frames(proposal, len(track))
    changed = 0
    for a,b in spans:
        before = Counter(track[a:b]).most_common()[0][0]
        after = Counter(new[a:b]).most_common()[0][0]
        if before != after:
            changed += b-a
    return turns if changed > 100*seconds else proposal


def check(phase, files, source, durations=(8,)):
    trials = {limit:{} for limit in durations}
    checks = {}
    for n in files:
        inputs = voice.matrices(n)
        proposal = multi.assign(n, inputs)
        for limit in durations:
            turns = limited(inputs, proposal, limit)
            with patch.object(frozen, "candidate", voice.words), patch.object(frozen, "coherent", return_value=turns):
                trials[limit][n] = frozen.evaluate(n)
        # Leave-one verification has its own aliases. Changes never grant a
        # name, and the display region is intersected with the old timeline.
        def anonymous(t, w, ids):
            grouped = voice.coherent(t, w, .4)
            if grouped == inputs[1] and ids == inputs[2]:
                return limited(inputs, proposal)
            track = frames(grouped, len(inputs[3]))
            modified = (w, grouped, ids, track, inputs[4], inputs[5])
            return limited(modified, multi.assign(n, modified))
        with patch.object(audit, "candidate", voice.words):
            checks[n] = audit.verify(n, source, anonymous)
    totals = [sum((q[i] for q in checks.values()),Counter()) for i in (0,1)]
    names_pass = totals[1]["correct"] >= totals[0]["correct"] and all(
        y[key] <= x[key] for x,y in checks.values() for key in ("fa","wrong","wrong_frames"))
    for limit, rows in trials.items():
        stats = [sum((Counter(q[arm]) for q in rows.values()),Counter()) for arm in ("V","candidate")]
        ci = paired(rows,"candidate") if phase != "mix5" else []
        print(phase,limit,[(z["hit"],z["total"],z["edits"]) for z in stats],ci)
        if limit == 8:
            print("identities",names_pass,totals)
            save(OUT/(phase+".limited"),dict(rows=rows,stats=stats,ci=ci,names_ok=names_pass,identities=totals))


def run(phase):
    files = names(phase)
    with frozen.routing():
        lab.decode(files, "K", "dense")
        context.run(phase, ["agc_22_hybrid"])
        for folder in {lab.root(n) for n in files}:
            selection = [n for n in files if lab.root(n)==folder]
            with patch.object(voice,"D",folder),patch.object(voice,"names",lambda _:selection):
                voice.vectorize(phase)
        check(phase,files,D,(6,8,9) if phase in ("two","large") else (8,))


if __name__=="__main__":
    seal()
    for phase in sys.argv[1:]:
        run(phase)
