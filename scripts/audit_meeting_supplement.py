"""Measure cached R9 insertions with the deployed partition held fixed."""

from collections import Counter
from functools import lru_cache
from io import BytesIO
from unittest.mock import patch

import soundfile as sf

from scripts.check_speaker_large import scene, cases, c
from scripts import confirm_speaker_round9 as more
from scripts.limited_speaker_round9 import voice, frozen, load, OUT
from scripts.speaker_round8.score import edit
from scripts.speaker_round9 import norm


def evaluate():
    items = {
        n: (scene, src, people, kind, room) for n, src, people, kind, room in cases()
    }
    items.update(
        {
            n: (more.scene, src, people, "mix0", room)
            for n, src, people, room in more.cohort()
        }
    )
    read = c.read

    @lru_cache(1)
    def wave(n):
        build, *args = items[n]
        x, truth = build(*args)
        assert truth == load(frozen.score.D / (n + ".ref"))
        with BytesIO() as f:
            sf.write(f, x, 16000, format="WAV")
            f.seek(0)
            return sf.read(f, dtype="float32")[0]

    def cached(path, start=0, end=None):
        if path.stem in items and not path.exists():
            return wave(path.stem)[
                round(start * 16000) : None if end is None else round(end * 16000)
            ]
        return read(path, start, end)

    checks = []
    with patch.object(c, "read", cached):
        for phase in ("two", "large", "confirm4", "confirm6", "mix5"):
            data = load(OUT / (phase + ".limited"))
            scores = Counter()
            with frozen.sandbox() if phase.startswith("confirm") else frozen.routing():
                for n, row in data["rows"].items():
                    base = frozen.original(n)
                    words = voice.words(n)
                    turns, _ = voice.attribution(n)
                    with (
                        patch.object(frozen, "candidate", return_value=words),
                        patch.object(frozen, "coherent", return_value=turns),
                    ):
                        result = frozen.evaluate(n)
                    scores.update(
                        total=row["V"]["total"],
                        before=row["V"]["hit"],
                        frozen=row["candidate"]["hit"],
                        fixed=result["candidate"]["hit"],
                    )
                    for a, b, s, t, level in load(frozen.score.D / (n + ".ref")):
                        for label, seq in [("v", base), ("after", words)]:
                            text = "".join(
                                norm(w) for left, h, w in seq if a <= (left + h) / 2 < b
                            )
                            scores[label] += edit(norm(t), text)
            gain = 100 * (scores["fixed"] - scores["before"]) / scores["total"]
            checks.append(
                data["names_ok"]
                and scores["after"] <= scores["v"]
                and (gain >= 15 if phase in ("two", "large") else gain > 0)
            )
            print(phase, dict(scores), round(gain, 2), checks[-1])
    print("eligible", all(checks) and not any(load(OUT / "negatives.json").values()))


if __name__ == "__main__":
    evaluate()
