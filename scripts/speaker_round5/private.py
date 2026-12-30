"""One fresh process per seed. Never write analysis back to the live library."""

import filecmp
import os
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import httpx

from asr import pipeline
from asr import verification as v
from scripts.speaker_lab import features
from scripts.speaker_round4.replay import inputs
from scripts.speaker_round5.run import ORIGINAL, OUT, a, check, cluster, native, save


def get_records(base, ids, database):
    if httpx.URL(base).host not in ("localhost", "127.0.0.1", "::1"):
        raise ValueError("Local service required")
    with httpx.Client(
        base_url=base,
        trust_env=False,
        headers={"Authorization": "Bearer " + os.getenv("AUDIO_INTEL_API_KEY", "")}
        if os.getenv("AUDIO_INTEL_API_KEY")
        else {},
        timeout=30,
    ) as client:
        records = [client.get("/api/v1/jobs/" + j).raise_for_status().json() for j in ids]
        allpeople = client.get("/api/v1/voiceprints/people").raise_for_status().json()["items"]
    docs = []
    db = sqlite3.connect(Path(database).resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        for record in records:
            chosen = record["request"]["voiceprint_person_ids"]
            people = [
                dict(
                    p,
                    samples=[
                        dict(r)
                        for r in db.execute(
                            "SELECT * FROM voiceprint_samples WHERE person_id=? ORDER BY created_at DESC,id",
                            (p["id"],),
                        )
                    ],
                )
                for p in allpeople
                if p["id"] in chosen
            ]
            assert len(people) == len(chosen)
            folder = Path(record["request"]["input_path"]).parent.parent / "output"
            docs.append((folder, record["result"], people))
    finally:
        db.close()
    for f, r, p in docs[1:]:
        for name in ("playback.wav", "enhanced.wav"):
            assert filecmp.cmp(f / name, docs[0][0] / name, shallow=False)
    return docs


def run(seed, docs):
    folder = docs[0][0]
    enh = folder / "enhanced.wav"
    src = folder / "playback.wav"
    x, z, _ = inputs(src, enh, [])
    output = {}
    for mode in "ABC":
        check()
        with patch.object(pipeline, "_cluster_speakers", cluster if mode == "C" else ORIGINAL):
            row, centers = a.cluster(x, native(z), "A" if mode == "A" else "B", seed)
        t = row["turns"]
        lines = [dict(start=l, end=h, speaker=f"Speaker_{s}") for l, h, s in t]
        out = dict(turns=t, raw=len({s for _, _, s in t}), jobs=[])
        for _, r, people in docs:
            with (
                patch.object(v, "save_analysis", lambda *_: None),
                patch.object(pipeline, "update_voiceprint_sample", lambda *args, **kw: None),
            ):
                if mode == "A":
                    matches, status = pipeline._match_voiceprints(features.model(), centers, people)
                else:
                    matches, status = v.verify(features.model(), people, x, t, enh, row["excluded"])
            parts = [dict(s, language=r["language"]) for s in r["segments"]]
            result = pipeline.assemble(parts, lines, r["duration"], True, voiceprint_matches=matches)
            duration = Counter()
            for s in result["segments"]:
                duration[s["speaker_label"]] += s["end"] - s["start"]
            out["jobs"].append(
                dict(
                    selected=len(people),
                    display=duration,
                    decisions=status.get("decisions"),
                    coverage=status["coverage"],
                    names={k: m["name"] for k, m in matches.items()},
                )
            )
        output[mode] = out
        print(seed, mode, out["raw"], flush=True)
    save(OUT / f"native{seed}.json", output)


if __name__ == "__main__":
    seed, base, database, *ids = sys.argv[1:]
    run(int(seed), get_records(base, ids, database))
