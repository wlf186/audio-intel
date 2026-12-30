"""Local read-only R12 replay using original aligned words. Never save embeddings."""
from collections import Counter
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from unittest.mock import patch

from asr import meeting, pipeline, verification
from asr.enhancement import enhanced_speech_regions, merge_regions
from asr.meeting_rules import evidence, frames
from audio_intel.audio_store import AudioStore
from audio_intel.config import settings
from scripts.private_speaker_round9 import read
from scripts.speaker_round5.stable import stable_cluster
from scripts.speaker_round12 import activity, segment, confirm
from scripts.speaker_readability import named, size


class MemorySource(AudioStore):
    """Decode the original float samples without a second playback file."""

    def __init__(self, path):
        super().__init__(path, memory_limit_bytes=320*1024**2)

    def finish(self, normalized):
        self.scale = max(1., self.peak)
        self.sealed = True
        return self


def replay(job, *, r13=False, r14=False, plus=False):
    if not settings.speaker_verification or settings.mock_mode:
        raise ValueError("Requires real offline V2 analysis")
    directory, result, people = read(job)
    if not 0 < result["duration"] <= 4500:
        raise ValueError("Unsupported duration")
    with sqlite3.connect("file:data/audio_intel.sqlite3?mode=ro", uri=True) as db:
        source = json.loads(db.execute("SELECT request_json FROM jobs WHERE id=?", (job,)).fetchone()[0])["input_path"]
    words = [w for s in result["segments"] for w in s["words"]]
    if not words or result["timestamp_precision"] != "word_or_character":
        raise ValueError("Requires stored word timings")
    chunks = [dict(text=result["text"], words=words)]
    wet = directory/"enhanced.wav"
    if not wet.is_file() or result.get("audio_enhancement", {}).get("status") != "applied":
        raise ValueError("This comparison requires the original enhanced file")
    with tempfile.TemporaryDirectory(dir=settings.temp_dir) as work:
        playback = Path(work)/"source.wav"
        playback.symlink_to((directory/"playback.wav").resolve())
        post = meeting.extract(playback)
        _, raw, _ = activity(post)
        turns = [[a/100, b/100, k] for a,b,k in raw]
        captured = []
        native = verification.verify

        def verify(model, *args):
            captured.append(model)
            return native(model, *args)

        with patch.object(pipeline, "AudioStore", MemorySource), patch.object(
            pipeline, "_cluster_speakers", side_effect=lambda x, n, backend: stable_cluster(x, backend)
        ), patch.object(verification, "save_analysis", return_value=None), patch.object(
            verification, "verify", side_effect=verify
        ):
            audio, rate = pipeline.decode_audio(Path(source), Path(work)/"memory.wav")
            with audio:
                vad = merge_regions(pipeline.run_vad(audio, rate), enhanced_speech_regions(wet))
                tracks, matches, status = pipeline.diarize(audio, vad, None, 16, people, True, wet)
                if not captured or "decisions" not in status or len(status["decisions"]) > 8:
                    raise ValueError("Base verification unavailable or over speaker limit")
                data = meeting.evidence(captured[0], people, playback, post, turns, True)
        past = frames([(s["start"], s["end"], int(s["speaker"][8:])) for s in tracks], len(post))
        rows = evidence(*data, method="center") if data else []
        if plus:
            from scripts.speaker_plus import review
            out, _ = review(chunks, post, rows, past, meeting.ids(matches), result["segments"])
        elif r14:
            from scripts.speaker_round14 import review
            out, _ = review(chunks, post, rows, past, meeting.ids(matches), result["segments"])
        elif r13:
            from scripts.speaker_round13 import review
            out, _ = review(chunks, post, rows, past, meeting.ids(matches))
        else:
            out, _ = segment(chunks, post, rows)
        assert "".join(s["text"] for s in out) == result["text"]
        for original, updated in zip(words, (w for s in out for w in s["words"]), strict=True):
            assert all(original[k] == updated[k] for k in ("text", "start", "end"))
        for mode in (("plus",) if plus else ("r14",) if r14 else ("r13",) if r13 else ("track", "context")):
            if mode == "context":
                confirm(out, post, past, meeting.ids(matches))
            counts = Counter(named(s) for s in out)
            print(json.dumps(dict(mode=mode, rows=len(out), short=sum(1 <= size(s) <= 2 for s in out),
                                  unnamed_short=sum(not named(s) and 1 <= size(s) <= 2 for s in out),
                                  named_people=len(set(counts)-{""}), unnamed=counts[""])))


if __name__ == "__main__":
    replay(sys.argv[1], r13="--r13" in sys.argv[2:], r14="--r14" in sys.argv[2:],
           plus="--plus" in sys.argv[2:])
