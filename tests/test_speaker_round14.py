"""R14 offline attribution regressions."""

from copy import deepcopy
import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
from scripts.speaker_round14 import review, supported  # noqa: E402


def example():
    words = [dict(start=i * 0.2, end=(i + 1) * 0.2, text=c) for i, c in enumerate("甲乙嗯丙丁")]
    chunks = [dict(text="甲乙嗯丙丁", words=words)]
    past = np.repeat([0, 0, 1, 0, 0], 20)
    post = np.eye(2)[past] * 0.99
    rows = [
        dict(
            k=k,
            s=name,
            score=np.array([0.7, 0.8]),
            gap=np.array([0.3, 0.33]),
            ref=np.array([0.5, 0.6]),
            votes=8,
            ratio=1.0,
            risk=0.3,
        )
        for k, name in enumerate(("A", "B"))
    ]
    base = [dict(words=words, speaker="Speaker_9", speaker_label="Speaker 9")]
    return chunks, post, rows, past, base


def test_short_response_and_gallery_invariance():
    chunks, p, rows, past, base = example()
    saved = deepcopy(chunks)
    full, _ = review(chunks, p, rows, past, {0: "A", 1: "B"}, base)
    none, _ = review(chunks, p, [], past, {}, base)
    assert [s["speaker_label"] for s in full] == ["A", "B", "A"]
    assert [s["speaker_label"] for s in none] == ["Speaker 0", "Speaker 1", "Speaker 0"]
    assert [s["words"] for s in full] == [s["words"] for s in none]
    assert chunks == saved


def test_reject_misaligned_prior():
    chunks, p, rows, past, base = example()
    base[0]["words"] = base[0]["words"][1:]
    with pytest.raises(ValueError, match="alignment"):
        review(chunks, p, rows, past, {}, base)


def test_unstable_word_blocks_inheritance_even_with_consensus():
    s = dict(
        speaker="Speaker_0",
        speaker_label="A",
        text="甲乙丙",
        start=0,
        end=2,
        words=[dict(start=i, end=i + 0.2) for i in [0, 0.9, 1.8]],
    )
    post = np.zeros((200, 2))
    post[:, 0] = 0.99
    votes = dict(votes=16, ratio=1.0)

    def check(prior):
        return supported(s, post, 2 * post - post.sum(1)[:, None], votes, prior, True)

    assert check(["A"] * 3)
    assert not check(["A", "B", "A"])
    post[82:119] = [0.3, 0.8]
    assert not check(["A"] * 3)
