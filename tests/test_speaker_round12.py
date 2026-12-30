"""Anonymous fixtures for the offline meeting comparison."""
from copy import deepcopy

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
from scripts.speaker_round12 import confirm, segment


def vote(k, name):
    return dict(k=k, s=name, score=np.array([.70, .75]), gap=np.array([.24, .32]),
                ref=np.array([.52, .62]), votes=8, ratio=.9, risk=.3)


def speech(text):
    return [dict(text=text, words=[dict(text=t, start=i/2, end=(i+1)/2)
                                   for i,t in enumerate(text)])]


def test_missing_evidence_does_not_break_phrase_or_edit_original():
    chunks = speech("甲乙丙")
    original = deepcopy(chunks)
    post = np.zeros((150, 3))
    post[:, 0] = .99
    post[56:88] = 0
    for roster, label in [([], "Speaker 0"), ([vote(0, "A")], "A"),
                          ([vote(1, "B"), vote(0, "A")], "A")]:
        out, _ = segment(chunks, post, roster)
        assert [(s["text"], s["speaker"], s["speaker_label"]) for s in out] == [
            ("甲乙丙", "Speaker_0", label)]
        assert [w["start"] for w in out[0]["words"]] == [0, .5, 1]
    assert chunks == original


def test_short_real_interruption_stays_separate():
    post = np.zeros((350, 3))
    post[:, 0] = .99
    post[150:200] = [0, .99, 0]
    chunks = speech("甲乙丙对丁戊己")
    out, _ = segment(chunks, post, [vote(0, "A")], protect=.3)
    assert [s["speaker_label"] for s in out] == ["A", "Speaker 1", "A"]
    assert out[1]["text"] == "对"
    before = deepcopy(out)
    confirm(out, post, np.zeros(len(post), dtype=int), {0:"B"})
    assert out[0]["speaker_label"] == "Speaker 0"
    assert [s["words"] for s in out] == [s["words"] for s in before]


def test_competing_channels_do_not_share_identity_and_silence_cannot_vote():
    post = np.zeros((150, 2))
    with pytest.raises(ValueError):
        segment(speech("甲乙丙"), post, [])
    post[:, 0] = 1
    out, _ = segment(speech("甲乙丙"), post, [vote(0,"A"), vote(1,"A")])
    assert out[0]["speaker_label"] == "Speaker 0"


def test_unaligned_text_abstains():
    chunks = speech("甲乙")
    chunks[0]["text"] = "其他"
    out, _ = segment(chunks, np.array([[1.,0.]]*100), [vote(0,"A")])
    assert out[0]["speaker_label"] == "Speaker 0"
    assert out[0]["text"] == "其他"
