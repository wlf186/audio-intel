"""Check production-compatible frame metrics against DIHARD's scorer."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from scripts.speaker_round4.common import ROOT, load
from scripts.speaker_round4.dev import reference, score


def audit(n, turns):
    with tempfile.TemporaryDirectory(dir=ROOT) as td:
        base = Path(td)
        for name, rows in [("r", reference(n)), ("s", turns)]:
            (base / name).write_text(
                "".join(
                    f"SPEAKER {n} 1 {a:.6f} {b - a:.6f} <NA> <NA> {s} <NA> <NA>\n"
                    for a, b, s in rows
                    if b > a
                )
            )
        env = dict(os.environ, PYTHONPATH=str(ROOT.resolve() / "metrics"))
        out = {}
        for field, opts in [("der", ["--ignore_overlaps"]), ("full_der", [])]:
            text = subprocess.check_output(
                [
                    sys.executable,
                    str(ROOT / "dscore/score.py"),
                    "-r",
                    str(base / "r"),
                    "-s",
                    str(base / "s"),
                    *opts,
                ],
                text=True,
                env=env,
            )
            row = next(
                s.replace("*", "").replace("=", "").replace("OVERALL", "").split()
                for s in text.splitlines()
                if "OVERALL" in s
            )
            out[field] = [float(row[0]), float(row[1]), 100 * score(reference(n), turns)[field]]
        return out


if __name__ == "__main__":
    n = "MTG_32100"
    print(audit(n, load(ROOT.parent / "splab3" / f"{n}.scores.json")["A"]["turns"]))
