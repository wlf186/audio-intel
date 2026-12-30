"""Local Linux GPU meeting review, separate from transcription and alignment."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import logging
import os
import re
import subprocess
import sys

import numpy as np
from audio_intel.config import settings
from audio_intel.gpu import gpu_lease
from audio_intel.model_registry import model_installation, models_for
from . import meeting_rules as rules
from .speaker_index import SpeakerIndex
from .verification import signal_quality, verify


def extract(path: Path) -> np.ndarray:
    root = Path(__file__).resolve().parents[1]
    target = path.with_name("meeting.npy")
    env = dict(
        os.environ,
        PYTHONPATH=os.pathsep.join([str(root / ".runtime/meeting"), str(root)]),
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    try:
        subprocess.run(
            [sys.executable, "-B", "-m", "asr.meeting_frames", str(path), str(target)],
            cwd=root,
            env=env,
            check=True,
            timeout=240,
        )
        return np.load(target, allow_pickle=False).astype("f")
    finally:
        target.unlink(missing_ok=True)


def encode(model, clips):
    import torch
    from funasr.models.eres2net.eres2netv2 import ERes2NetV2
    from funasr.models.campplus.utils import extract_feature

    info = next(m for m in models_for("asr") if m["name"] == "ERes2NetV2")
    if not model_installation(settings.models_dir, info)["installed"]:
        raise ValueError("Missing meeting verifier")
    other = ERes2NetV2()
    other.load_state_dict(
        torch.load(
            settings.models_dir / info["name"] / info["required_files"][0],
            weights_only=True,
            map_location="cpu",
        )
    )
    groups = defaultdict(list)
    for i, x in enumerate(clips):
        groups[len(x)].append(i)
    result = [None] * len(clips)
    with gpu_lease(), torch.no_grad():
        try:
            nets = [model.model.cuda().eval(), other.cuda().eval()]
            for indices in groups.values():
                for start in range(0, len(indices), 24):
                    idx = indices[start : start + 24]
                    features = extract_feature(
                        [torch.from_numpy(clips[j].copy()) for j in idx]
                    )[0].cuda()
                    vectors = np.stack(
                        [rules.unit(net(features).cpu().numpy()) for net in nets], 1
                    )
                    for j, v in zip(idx, vectors, strict=True):
                        result[j] = v
        finally:
            model.model.cpu()
            other.cpu()
            torch.cuda.empty_cache()
    return np.stack(result)


def evidence(model, people, path, post, new, tiles):
    import soundfile as sf

    refs, clips = [], []
    for person in people:
        for sample in person["samples"]:
            if sample.get("state") != "ready" or not sample.get("audio_path"):
                continue
            try:
                x, rate = sf.read(
                    sample["audio_path"], frames=96000, dtype="float32", always_2d=True
                )
            except (OSError, sf.LibsndfileError):
                continue
            x = x[:, 0]
            if rate == 16000 and signal_quality(x) not in ("short", "clipped"):
                refs.append(person["id"])
                clips.append(x)
    if len(set(refs)) < 2:
        return None
    # Only slice the short observation windows. Avoid copying the full recording.
    with sf.SoundFile(path) as f:

        class Windows:
            def __getitem__(self, span):
                f.seek(span.start)
                return f.read(span.stop - span.start, dtype="float32")

        x = Windows()
        data, clips = rules.collect(refs, clips, x, post, new, tiles)
    if not data["meta"] or (not tiles and len(data["meta"]) < 10):
        return None
    return np.asarray(refs), encode(model, clips), np.asarray(data["meta"])


def ids(matches):
    return {int(k.rsplit("_", 1)[1]): v["person_id"] for k, v in matches.items()}


def review(state, model, people, audio, old, enhanced, excluded, matches):
    import torch
    from audio_intel.asr_resources import AsrResourceLimitError

    args = (model, people, audio, old, enhanced, excluded, matches)
    if state["mode"] != "r15":
        return _review(state, *args)
    # Shared frame extraction failures follow the existing legacy fallback.
    state["pending"].result()
    try:
        _review(state, *args)
    except (AsrResourceLimitError, MemoryError, torch.cuda.OutOfMemoryError):
        raise
    except Exception:
        logging.getLogger(__name__).exception(
            "Job %s R15 evidence failed, retrying R11", state.get("job_id")
        )
        state["mode"] = "r11"
        _review(state, *args)


def _review(state, model, people, audio, old, enhanced, excluded, matches):
    from scipy.ndimage import uniform_filter1d

    post = state["pending"].result()
    p = uniform_filter1d(post, 11, axis=0)
    new = [
        [a / 100, b / 100, k]
        for a, b, k in rules.runs(np.where(p.max(1) > 0.35, p.argmax(1), -1))
    ]
    if not new:
        return
    v = ids(matches)
    # Each vote requires a distinct turn of at least two seconds.
    first = (
        not v and state["mode"] in ("r11", "r15") and sum(b - a >= 2 for a, b, _ in new) >= 10
    )
    second = (
        ids(verify(model, people, audio, new, enhanced, excluded)[0])
        if people and (v or first)
        else {}
    )
    turns, bound = rules.protected(old, new, v, second)
    alias = np.full(len(post), "", dtype="U64")
    for a, b, k in rules.intersect(old, turns, v, bound):
        alias[round(a * 100) : round(b * 100)] = bound[k]
    group = rules.frames(turns, len(post))
    previous = rules.frames(old, len(post))
    refine = state["mode"] == "r15"
    data = (
        evidence(model, people, state["path"], post, new, bool(v) or refine)
        if v or first or (refine and people)
        else None
    )
    rows = []
    extra = {}
    if refine:
        extra.update(post=post, previous=previous, needs_gallery=bool(people))
    if data and first:
        refs, vectors, meta = data
        # R11 first-match voting excludes diagnostic windows.
        if refine:
            valid = meta[:, 3] > 0
            meta = meta[valid]
            vectors = np.concatenate([vectors[:len(refs)], vectors[len(refs):][valid]])
        rows = rules.align(rules.rank(refs, vectors, meta), meta, group, previous)
        for e in rows:
            e["confirmed"] = second.get(e["k"]) == e["s"]
        extra.update(
            choice=rules.choose(rows),
            meta=meta,
            confidence=2 * post.max(1) - post.sum(1),
        )
    elif data and v:
        refs, vectors, meta = data
        rows = rules.evidence(refs, vectors, meta, method="center")
    out = rules.predict(
        data[2] if data else None,
        rows if v else [],
        post,
        group,
        alias,
        bound,
        previous,
    )
    candidates = rows
    if refine and data:
        refs, vectors, meta = data
        if not v:
            candidates = rules.evidence(refs, vectors, meta, method="center")
        if candidates:
            extra["evidence"] = candidates, meta, vectors[len(refs):]
    details = {m["person_id"]: m for m in matches.values()}
    by_id = {p["id"]: p for p in people}
    for e in candidates:
        person = by_id[e["s"]]
        details.setdefault(
            e["s"],
            dict(
                person_id=e["s"],
                name=person["name"],
                note=person.get("note"),
                score=round(float(e["score"].mean()), 4),
            ),
        )
    state.update(
        old=old,
        v=v,
        turns=turns,
        bound=bound,
        group=group,
        alias=alias,
        out=out,
        details=details,
        **extra,
    )


def timeline(turns):
    return [dict(start=a, end=b, speaker=f"Speaker_{k}") for a, b, k in turns]


def names_for_words(state, words):
    out = state["out"]

    def labels(t):
        idx = SpeakerIndex(timeline(t))
        return np.array(
            [int(idx.speaker_at(w["start"], w["end"]).split("_")[-1]) for w in words]
        )

    anon = labels(state["turns"])
    old = labels(state["old"])
    times = np.array([round(50 * (w["start"] + w["end"])) for w in words], dtype=int)
    valid = (times >= 0) & (times < len(out))
    if state.get("choice"):
        size = np.array(
            [
                len(
                    re.findall(
                        r"[\u3400-\u9fffa-z0-9]",
                        re.sub("<[^>]*>", "", w["text"].lower()),
                    )
                )
                for w in words
            ]
        )
        claim = rules.expose(
            state["choice"],
            state["meta"],
            state["group"],
            state["confidence"],
            times[valid],
            size[valid],
            anon[valid],
        )
        if claim:
            out[claim[1]] = claim[0]
    names = []
    for w, i, k, j, ok in zip(words, times, anon, old, valid, strict=True):
        who = state["out"][i] if ok else ""
        original = state["v"].get(j)
        if (
            original
            and original == state["bound"].get(k)
            and ok
            and out[i] == state["alias"][i]
        ):
            who = original
        elif ok and k != state["group"][i]:
            who = ""
        if who and not np.all(
            out[round(100 * w["start"]) : round(100 * w["end"])] == who
        ):
            who = ""
        names.append(str(who))
    return iter(names)


def render(state, chunks, expose):
    from .pipeline import _aligned_word_offsets, _speaker_turns
    from audio_intel.asr_speakers import speaker_label

    words = [w for chunk in chunks for w in (chunk.get("words") or [])]
    names = names_for_words(state, words)
    index = SpeakerIndex(timeline(state["turns"]))
    result = []
    for chunk in chunks:
        aligned = (
            _aligned_word_offsets(chunk["text"], chunk.get("words") or []) is not None
        )

        class Split:
            first = True
            last = 0
            region = 0

            def speaker_at(self, a, b):
                k = index.speaker_at(a, b)
                if self.first:
                    self.first = False
                    return k + "|0|"
                who = next(names)
                if who and not np.all(state["out"][self.last : round(100 * a)] == who):
                    self.region += 1
                self.last = round(100 * b)
                return f"{k}|{self.region}|{who if aligned else ''}"

        for seg in _speaker_turns(chunk, [], True, Split())[0]:
            k, _, who = seg["speaker"].split("|")
            seg.update(id=len(result), speaker=k, speaker_label=k.replace("_", " "))
            for w in seg["words"]:
                w["speaker"] = w["speaker"].split("|")[0]
            if who and seg["words"]:
                a = max(seg["start"], seg["words"][0]["start"])
                b = min(seg["end"], seg["words"][-1]["end"])
                zone = state["out"][round(a * 100) : round(b * 100)]
                if len(zone) and np.all(zone == who):
                    match = state["details"][who]
                    seg.update(
                        start=a,
                        end=b,
                        voiceprint_match=match,
                        speaker_label=speaker_label(match["name"], match.get("note")),
                    )
            if not expose:
                seg["words"] = []
            result.append(seg)
    return result


def render_review(state, chunks, expose):
    """Report only the pipeline that actually produced the segments."""
    import torch
    from audio_intel.asr_resources import AsrResourceLimitError

    if state["mode"] != "r15":
        return render(state, chunks, expose), state["mode"]
    segments = render(state, chunks, True)
    mode = "r11"
    if not any(chunk["text"].strip() for chunk in chunks):
        logging.getLogger(__name__).info("Job %s empty transcript, retaining R11", state.get("job_id"))
    elif state.get("evidence") is not None or not state["needs_gallery"]:
        try:
            from .meeting_r15 import refine

            segments = refine(
                chunks, segments, state["post"], state["previous"], state["v"],
                state["details"], state.get("evidence"),
            )
            mode = "r15"
        except (AsrResourceLimitError, MemoryError, torch.cuda.OutOfMemoryError):
            raise
        except Exception:
            logging.getLogger(__name__).exception(
                "Job %s R15 refinement failed, retaining R11", state.get("job_id")
            )
    else:
        logging.getLogger(__name__).info(
            "Job %s insufficient R15 evidence, retaining R11", state.get("job_id")
        )
    if not expose:
        for segment in segments:
            segment["words"] = []
    return segments, mode
