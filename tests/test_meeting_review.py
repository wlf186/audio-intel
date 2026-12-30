from copy import deepcopy

import numpy as np

from asr.meeting import render
from audio_intel.asr_speakers import merge_speakers
from audio_intel.transcript import paragraphs
from audio_intel.transcript_export import format_transcript
from audio_intel.api_models import SegmentResponse


def fixture():
    turns = [[0, 4, 0]]
    words = [dict(start=i, end=i + 0.5, text=s) for i, s in enumerate("甲乙丙丁")]
    blocks = [dict(start=0, end=4, text="甲乙丙丁", words=words)]
    out = np.full(400, "", dtype="U16")
    out[0:50] = out[100:150] = out[300:330] = "p"
    state = dict(
        turns=turns,
        old=turns,
        group=np.zeros(400),
        alias=np.full(400, ""),
        out=out,
        v={},
        bound={},
        details={"p": dict(name="示例", person_id="p", score=0.86)},
    )
    return state, blocks


def test_boundaries_word_integrity_and_group_override():
    state, blocks = fixture()
    before = deepcopy(blocks)
    rows = render(state, blocks, True)
    assert blocks == before
    assert [s["speaker_label"] for s in rows] == ["示例", "示例", "Speaker 0"]
    assert [(s["start"], s["end"]) for s in rows[:2]] == [(0, 0.5), (1, 1.5)]
    assert {w["speaker"] for s in rows for w in s["words"]} == {"Speaker_0"}
    assert "".join(s["text"] for s in rows) == blocks[0]["text"]
    assert SegmentResponse.model_validate(rows[0]).voiceprint_match.person_id == "p"
    assert len(paragraphs(rows)) == 2
    result = dict(speakers=[dict(id="Speaker_0", label_source="default")], segments=rows)
    assert merge_speakers(result)[0]["segments"][0]["speaker_label"] == "示例"
    assert "示例" in format_transcript(result, "srt")
    result["speakers"][0].update(name="新名字", label_source="manual")
    renamed = merge_speakers(result)[0]
    assert all(
        s["speaker_label"] == "新名字" and "voiceprint_match" not in s for s in renamed["segments"]
    )


def test_partial_word_missing_offsets_and_hidden_alignment():
    state, blocks = fixture()
    assert not any(s["words"] for s in render(state, blocks, False))
    blocks[0]["text"] = "无法对齐"
    assert not any(s.get("voiceprint_match") for s in render(state, blocks, True))


def test_opt_in(monkeypatch):
    from audio_intel import model_registry as registry

    monkeypatch.delenv("AUDIO_INTEL_SPEAKER_PIPELINE", raising=False)
    assert not registry.meeting_enabled()
    monkeypatch.setenv("AUDIO_INTEL_SPEAKER_PIPELINE", "r11")
    monkeypatch.setattr(registry.sys, "platform", "linux")
    assert {m["name"] for m in registry.models_for("asr") if m.get("role") == "meeting_review"} == {
        "Nemotron-3-Diarization",
        "ERes2NetV2",
    }
    monkeypatch.setattr(registry.sys, "platform", "win32")
    assert not registry.meeting_enabled()


def test_r15_no_gallery_hidden_words_and_rollback(monkeypatch):
    import pytest

    pytest.importorskip("torch")
    from asr import meeting, meeting_r15

    state, chunks = fixture()
    state.update(
        mode="r15",
        needs_gallery=False,
        post=np.ones((400, 1)),
        previous=np.zeros(400, dtype=int),
        v={},
        out=np.full(400, ""),
    )
    original = deepcopy(chunks)
    lines, mode = meeting.render_review(state, chunks, False)
    assert mode == "r15"
    assert all(not s["words"] and "voiceprint_match" not in s for s in lines)
    assert chunks == original
    state["needs_gallery"] = True
    baseline = render(state, chunks, True)
    assert meeting.render_review(state, chunks, True) == (baseline, "r11")
    state["needs_gallery"] = False

    def fail(*args):
        raise ValueError("invalid activity")

    monkeypatch.setattr(meeting_r15, "refine", fail)
    assert meeting.render_review(state, chunks, True) == (baseline, "r11")

    def limit(*args):
        raise MemoryError()

    monkeypatch.setattr(meeting_r15, "refine", limit)
    with pytest.raises(MemoryError):
        meeting.render_review(state, chunks, False)
    state["mode"] = "r11"
    assert meeting.render_review(state, chunks, True) == (baseline, "r11")


def test_r15_maps_person_ids_to_segment_snapshots_and_exports():
    import pytest

    pytest.importorskip("scipy")
    from asr.meeting_r15 import refine

    state, chunks = fixture()
    name = "p"
    post = np.ones((400, 1))
    meta = np.array([[i * 100, i * 100 + 100, 0, 3, 0.99, 0] for i in range(4)])
    row = dict(
        k=0,
        s=name,
        score=np.full(2, 0.8),
        gap=np.full(2, 0.5),
        votes=4,
        hits=np.ones(4, dtype=bool),
        margin=np.full((4, 2), 0.4),
        local=np.full((4, 2), 0.8),
        ratio=1,
    )
    state["details"][name]["note"] = "测试"
    chunks.append(dict(start=4, end=4.5, text=""))
    base = render(state, chunks, True)
    out = refine(
        chunks,
        base,
        post,
        np.zeros(400, dtype=int),
        {0: name},
        state["details"],
        ([row], meta, np.ones((4, 2, 4))),
    )
    assert [s["id"] for s in out] == list(range(len(out)))
    assert all(SegmentResponse.model_validate(s).voiceprint_match.person_id == name for s in out)
    assert all(s["speaker_label"] == "示例（测试）" for s in out)
    assert "示例（测试）" in format_transcript({"segments": out}, "srt")
    assert "".join(s["text"] for s in out) == "甲乙丙丁"


def test_r15_evidence_error_restores_r11(monkeypatch):
    from concurrent.futures import Future

    import pytest

    pytest.importorskip("torch")
    from asr import meeting

    pending = Future()
    pending.set_result(None)
    state = dict(mode="r15", pending=pending)
    attempts = []

    def review(state, *args):
        attempts.append(state["mode"])
        if state["mode"] == "r15":
            raise ValueError("inconsistent diagnostic windows")
        state["turns"] = [[0, 2, 0]]

    monkeypatch.setattr(meeting, "_review", review)
    meeting.review(state, None, [], None, [], None, [], {})
    assert attempts == ["r15", "r11"]
    assert state["mode"] == "r11" and state["turns"]


def test_r15_raw_chunks_skip_silence_without_changing_words_or_ids(caplog):
    import pytest

    pytest.importorskip("torch")
    from asr.meeting import render_review

    state, chunks = fixture()
    state.update(
        mode="r15",
        job_id="raw-chunks",
        needs_gallery=False,
        post=np.ones((400, 1)),
        previous=np.zeros(400, dtype=int),
        out=np.full(400, ""),
        v={},
    )
    words = chunks[0]["words"]
    spoken = [dict(start=w["start"], end=w["end"], text=w["text"], words=[w]) for w in words]
    blank = dict(start=0.55, end=0.65, text="")
    mixed = [
        dict(blank, start=0, end=0),
        spoken[0],
        blank,
        dict(blank, start=0.7, end=0.8, words=[]),
        *spoken[1:],
        dict(blank, start=3.6, end=3.8, words=None),
    ]
    before = deepcopy(mixed)
    for expose in (True, False):
        expected, mode = render_review(state, spoken, expose)
        assert mode == "r15"
        assert render_review(state, mixed, expose) == (expected, "r15")
    assert mixed == before
    padded = [dict(c, text=" \n") if not c["text"] else c for c in mixed]
    lines, mode = render_review(state, padded, True)
    assert mode == "r15"
    assert "".join(s["text"] for s in lines) == "".join(c["text"] for c in padded)
    assert [w["text"] for s in lines for w in s["words"]] == list("甲乙丙丁")
    assert not any(s.get("voiceprint_match") for s in lines)
    assert render_review(state, [blank], True)[1] == "r11"
    bad = [spoken[0], dict(blank, text="不可丢失")]
    assert render_review(state, bad, True) == (render(state, bad, True), "r11")
    assert "raw-chunks" in caplog.text and "Incomplete alignment" in caplog.text
