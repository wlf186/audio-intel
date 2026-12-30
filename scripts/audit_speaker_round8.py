"""Verify frozen scores and stored artifacts independently from GPU inference."""
from __future__ import annotations

import hashlib
from pathlib import Path
import sys

from scripts.speaker_round8.data import D, load
from scripts.speaker_round8.gates import compare
from scripts.speaker_round8.validate import seal


def followup() -> None:
    recorded = load(D/"extra.seal")
    sources = {str(f) for folder in ("speaker_round8","speaker_recovery")
               for f in Path("scripts",folder).glob("*.py")}
    if not sources.issubset(recorded):
        raise ValueError("Follow-up code changed")
    for name, digest in recorded.items():
        path = Path(name)
        if path.is_absolute() or ".." in path.parts or path.parent not in (
            Path("scripts/speaker_round8"), Path("scripts/speaker_recovery")
        ):
            raise ValueError("Unexpected manifest entry")
        # Discarded experimental branches are only retained with the local run.
        if not path.exists():
            path = D/"experiments"/path
        if hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            raise ValueError(f"Follow-up code changed in {name}")
    from scripts.speaker_recovery.followup import examples
    expected = {n for n,*_ in examples()}
    if set(load(D/"extra.results"))!=expected:
        raise ValueError("Incomplete follow-up")


def review() -> None:
    followup()
    for phase in ("dev","one","two"):
        if not (D/(phase+".seal")).exists():
            raise ValueError("Missing candidate seal")
        seal(phase)
        rows = load(D/(phase+"-V-adaptive-adaptive.json"))
        evaluation = load(D/(phase+".evaluation"))
        if compare(rows,"adaptive")["groups"]!=evaluation["groups"]:
            raise ValueError(f"Stale evaluation for {phase}")
    from scripts.check_speaker_large import cases, plan
    if not (D/"large.seal").is_file():
        raise ValueError("Missing stress regression seal")
    plan()
    rows = {n:load(D/(n+".result")) for n,*_ in cases()}
    if len(rows)!=248 or compare(rows,"A")["groups"]!=load(D/"large.results")["groups"]:
        raise ValueError("Stress regression is incomplete")
    cohort = load(D/"real50.results")
    aliases = load(D/"aliases.results")
    if len(aliases)!=50 or set(aliases)!=set(cohort["rows"]):
        raise ValueError("Incomplete identity trials")
    for name,row in aliases.items():
        if any(row["clipped"].get(key,0)>row["base"].get(key,0)
               for key in ("wrong_frames","wrong_words","wrong","fa")):
            raise ValueError(f"Alias regression in {name}")
    print("Verified frozen reports, 50 real sessions, 160 initial, 52 follow-up and 248 large simulations")
    print("Second cohort quality failures", load(D/"two.evaluation")["failures"])
    print("Large meeting quality failures", load(D/"large.results")["failures"])


if __name__=="__main__":
    if sys.argv[1:]==["followup"]:
        followup()
    else:
        review()
