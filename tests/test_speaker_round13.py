"""Offline R13 invariants. All voices and timings are synthetic."""

from copy import deepcopy

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
from scripts.speaker_round13 import review, verify, join_continuations  # noqa: E402


def chunks(text):
    words = [dict(text=c, start=i * 0.2, end=(i + 1) * 0.2) for i, c in enumerate(text)]
    return [dict(text=text, words=words)]


def row(k, name):
    return dict(
        k=k,
        s=name,
        score=np.array([0.7, 0.8]),
        gap=np.array([0.3, 0.33]),
        ref=np.array([0.5, 0.6]),
        votes=8,
        ratio=1.0,
        risk=0.3,
    )


def test_gallery_cannot_change_anonymous_interruption_or_word_timing():
    items = chunks("甲乙嗯丙丁")
    before = deepcopy(items)
    past = np.repeat([0, 0, 1, 0, 0], 20)
    post = np.eye(2)[past] * 0.99
    names = {0: "A", 1: "B"}
    full, _ = review(items, post, [row(k, v) for k, v in names.items()], past, names)
    empty, _ = review(items, post, [], past, {})
    assert [s["speaker_label"] for s in full] == ["A", "B", "A"]
    assert [s["text"] for s in full] == ["甲乙", "嗯", "丙丁"]
    assert [s["words"] for s in full] == [s["words"] for s in empty]
    assert [s["speaker_label"] for s in empty] == ["Speaker 0", "Speaker 1", "Speaker 0"]
    assert items == before


def test_partial_conflict_and_missing_audio_do_not_inherit_name():
    past = np.zeros(100, dtype=int)
    post = np.eye(2)[past]
    post[8] = [0.0, 1.0]
    out = [dict(speaker="Speaker_0", speaker_label="A", start=t, end=t + 0.25) for t in (0.0, 1.2)]
    verify(out, post, past, {0: "A"}, [row(0, "A")])
    assert all(s["speaker_label"] == "Speaker 0" for s in out)


def test_only_join_continuation_across_quiet_pause():
    out = [
        dict(
            speaker="Speaker_0",
            speaker_label="A",
            start=t,
            end=t + 0.2,
            text=c,
            words=[dict(text=c)],
        )
        for t, c in zip([0.0, 1.0], "甲乙")
    ]
    post = np.zeros((120, 2))
    assert join_continuations(out, post)[0]["text"] == "甲乙"
    post[30:50, 1] = 0.9
    assert join_continuations(out, post) == out


def test_invalid_evidence_fails_closed():
    with pytest.raises(ValueError):
        review(chunks("甲"), np.full((20, 2), np.nan), [], np.zeros(20), {})
    with pytest.raises(ValueError):
        review(chunks("甲"), np.zeros((20, 2)), [], np.zeros(18), {})
