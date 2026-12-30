"""Fresh, isolated V2/production paired measurements on local meeting fixtures."""

import sys
import os
import hashlib
import json
import resource
from unittest.mock import patch
from scripts import benchmark_speaker_trial as bench
from scripts.speaker_round4.timing import sources
from scripts.speaker_round10 import D, R
from scripts.speaker_round2 import acoustics
from asr import pipeline
import numpy as np


def run(case, arm):
    name = "CN20200706_L_R001S01C01"
    root = R
    if case == "short":
        from scripts.speaker_recovery.followup import examples

        name, src = next(examples())[:2]
        root = D
    else:
        src = name
    os.environ["AUDIO_INTEL_SPEAKER_PIPELINE"] = arm

    def gallery(n):
        return {
            k: v
            for k, v in sources(src).items()
            if case != "anonymous" or "absent" in k
        }

    original = pipeline.process_job
    report = {}

    def record(ctx):
        result = original(ctx)
        words = [
            (w["start"], w["end"], w["text"])
            for s in result["segments"]
            for w in s["words"]
        ]
        labels = [
            (s["speaker"], s["speaker_label"], s["start"], s["end"])
            for s in result["segments"]
        ]
        report.update(
            text=hashlib.sha256(repr((result["text"], words)).encode()).hexdigest(),
            labels=hashlib.sha256(repr(labels).encode()).hexdigest(),
            pipeline=result["voiceprint_library"].get("pipeline", "legacy"),
            matches=result["voiceprint_library"].get("matched_speakers"),
        )
        return result

    def io():
        return sum(resource.getrusage(k).ru_oublock * 512 for k in (0, -1))

    with (
        patch.object(bench, "ROOT", D),
        patch.object(bench, "OLD", root),
        patch.object(bench, "sources", gallery),
        patch.object(acoustics, "embedding", lambda x: np.ones(1)),
        patch.object(pipeline, "process_job", record),
    ):
        before = io()
        row = bench.run("B", None, name)
        return dict(row, **report, writes=io() - before, arm=arm, case=case)


if __name__ == "__main__":
    print(json.dumps(run(*sys.argv[1:])))
