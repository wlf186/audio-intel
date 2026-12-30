from collections import Counter
import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("rapidfuzz")
from scripts.evaluate_speaker_round15 import coverage, summarize  # noqa: E402
from scripts.speaker_round15 import paragraphs, restore  # noqa: E402


def test_equal_people_include_unmatched_and_exclude_overlap():
    words = [dict(text="说", start=i, end=i + 1) for i in range(5)]
    segments = [
        dict(speaker="Speaker_0", speaker_label="A", words=words[:3]),
        dict(speaker="Speaker_1", speaker_label="Speaker 1", words=words[3:]),
    ]
    ref = np.repeat(["A", "A", "A", "B", ""], 100)
    assert coverage(segments, ref, {"A", "B"}) == dict(coverage=50, eligible=2, missing=1)


def test_audit_distinguishes_one_large_win_from_robust_improvement():
    def records():
        for i in range(50):
            base = Counter(
                coverage=60,
                people=169 if i == 0 else 0,
                bad_chars=2471 if i == 0 else 0,
                bad_cs=50532 if i == 0 else 0,
                correct_chars=10000,
            )
            yield i, "r11", base
            yield i, "plus", base
            yield (
                i,
                "r15",
                dict(base, coverage=66, people=base["people"] + 1, bad_cs=49000 if i == 0 else 10),
            )

    result = summarize(records())
    assert result["failed"] == []
    assert not result["robust"]
    with pytest.raises(ValueError):
        summarize(list(records())[:-1])


def test_competing_names_and_gallery_removal():
    words = [dict(text=c, start=i, end=i + 1) for i, c in enumerate("早上好")]
    line = dict(
        text="早上好", words=words, start=0, end=3, speaker="Speaker_0", speaker_label="Speaker 0"
    )
    p = np.tile([0.98, 0.01], (300, 1))
    row = dict(
        k=0,
        s="A",
        score=np.array([0.8, 0.8]),
        votes=4,
        ratio=1,
        gap=np.array([0.4, 0.4]),
        margin=np.full((4, 2), 0.4),
        hits=np.ones(4, dtype=bool),
        local=np.full((4, 2), 0.8),
    )
    meta = np.array([[i * 300, (i + 1) * 300, 0, 3, 0.97, 0.02] for i in range(4)])

    def run(rows):
        return restore(
            [line], p, [line], rows, {}, meta, np.ones((4, 2, 4)), np.zeros(300, dtype=int)
        )[0]

    assert run([row])["speaker_label"] == "A"
    assert run([row, dict(row, k=1)]) == line
    assert run([]) == line


def test_paragraphs_keep_questions_turns_and_pauses():
    lines = [
        dict(start=t, end=t + 1, text=c, speaker="Speaker_0", speaker_label=name, words=[c])
        for t, c, name in [
            (0, "Hi", "A"),
            (1, "？", "A"),
            (2, "对", "A"),
            (3, "嗯", "B"),
            (5, "好", "B"),
        ]
    ]
    out = paragraphs(lines)
    assert [s["text"] for s in out] == ["Hi？", "对", "嗯", "好"]
    assert out[0]["words"] == ["Hi", "？"]
    assert lines[0]["text"] == "Hi"
