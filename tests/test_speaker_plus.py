"""Offline speaker restoration on anonymous examples."""

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
from scripts.speaker_plus import compact, preserve, trusted_portions  # noqa: E402


def line(text, name="Speaker 0", offset=0):
    words = [dict(text=c, start=i / 10, end=(i + 1) / 10) for i, c in enumerate(text, offset)]
    return dict(
        text=text,
        speaker="Speaker_0",
        speaker_label=name,
        words=words,
        start=words[0]["start"],
        end=words[-1]["end"],
    )


def test_prior_ownership_and_competing_votes():
    post = np.tile([0.98, 0.01], (40, 1))
    base = [line("今天开会", "A")]
    rows = [dict(k=k, s="B", votes=14, ratio=1.0) for k in range(2)]
    proposed = [line("今天开会", "B")]
    assert preserve(proposed, post, base, rows, {1: "A"}) == base
    unknown = [line("今天开会")]
    assert preserve(proposed, post, unknown, rows, {1: "A"}) == unknown
    rows[0].update(votes=10, ratio=0.8)
    assert preserve(proposed, post, base, rows, {1: "A"}) == unknown


def test_name_boundary_keeps_words():
    s = line("先开会再讨论")
    parts = list(trusted_portions(s, [("A", True)] * 3 + [("B", True)] * 3))
    assert [x["speaker_label"] for x in parts] == ["A", "B"]
    assert "".join(x["text"] for x in parts) == s["text"]
    assert [w for x in parts for w in x["words"]] == s["words"]


def test_continuation_respects_interruption_and_name():
    post = np.tile([0.99, 0.01], (60, 1))
    lines = [line("发", "A"), line("群里", "A", 3)]
    assert compact(lines, post)[0]["text"] == "发群里"
    assert len(compact([lines[0], line("群里", "B", 3)], post)) == 2
    post[15] = [0.01, 0.99]
    assert compact(lines, post) == lines


def test_no_fragment_from_short_name_prefix():
    s = line("再说一次")
    assert list(trusted_portions(s, [("A", True)] + [("", False)] * 3)) == [s]


def test_no_new_name_without_independent_support():
    post = np.tile([0.98, 0.01], (40, 1))
    base = [line("今天开会")]
    suggested = [line("今天开会", "B")]
    rows = [dict(k=0, s="B", votes=16, ratio=1.0)]
    assert preserve(suggested, post, base, rows, {}) == base
