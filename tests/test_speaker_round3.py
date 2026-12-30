import pytest

from scripts.speaker_round3.gates import reasons


def test_gates_reject_insufficient_evidence_and_false_accepts():
    v = dict(known=32, unknown=32, accepted=31, precision=1, recall=0.95, wrong_seconds=40, far=0)
    baseline = dict(der=0.2, mae=0.8, rare=40, recall=0.5, confusion=70, errors=100, names={"V2": v})
    new = dict(baseline, der=0.15, recall=0.65, confusion=50)
    pair = dict(A=baseline, D=new)
    sets = {k: dict(all=pair, large=pair, small=pair) for k in ("real", "english", "mandarin", "stress")}
    assert not reasons(sets, "D", 0.995, 0.1)
    new["rare"] = 29
    assert reasons(sets, "D", 0.995, 0.1)
    new["rare"] = 40
    new["names"] = {"V2": dict(v, far=0.03)}
    assert reasons(sets, "D", 0.995, 0.1)
    assert len(reasons(sets, "D", None, None)) >= 4


def test_rare_speaker_needs_pure_group_and_coverage():
    pytest.importorskip("scipy")
    from scripts.speaker_round3.measure import separation

    ref = [[0, 40, "a"], [40, 41, "b"], [41, 44, "c"]]
    s = separation(ref, [[0, 41, 0], [41, 42, 1]])
    assert s["rare"] == 2 and s["found"] == 0
    assert s["short"][1] == [100, 100, 0]
    assert s["short"][2] == [300, 0, 200]
    assert separation(ref, [[0, 40, 0], [40, 41, 1], [41, 44, 2]])["found"] == 2


def test_local_channels_keep_interjection_and_large_meeting():
    pytest.importorskip("scipy")
    import numpy as np

    from scripts.speaker_round3.refine import frames, neural

    base = dict(turns=[[i, i + 1, i] for i in range(9)], excluded=[])
    p = np.zeros((900, 8))
    for i in range(9):
        p[i * 100 : (i + 1) * 100, i % 8] = 1
    out = neural(base, p)
    assert len(set(frames(out["turns"], 900))) == 9
    base["turns"] = [[0, 9, 0]]
    p[:] = 0
    p[:, 0] = 1
    p[220:310, 0] = 0
    p[220:310, 1] = 1
    assert [x[2] for x in neural(base, p)["turns"]] == [0, 1, 0]
    assert neural(base, np.zeros_like(p)) == base


def test_stability_allows_label_permutation_but_not_missing_speech():
    pytest.importorskip("funasr")
    from scripts.repeat_speaker_round3 import stability

    a = [[0, 1, 0], [8, 9, 1]]
    b = [[0, 1, 1], [8, 9, 0]]
    assert stability([a, b]) == dict(counts=[2, 2], agreement=1)
    assert stability([a, b, b[:1]])["agreement"] == 0.5


def test_short_turn_miss_cannot_hide_in_confusion_reduction():
    pytest.importorskip("scipy")
    from scripts.speaker_round3.measure import aggregate, separation

    truth = [[0, 5, "a"], [5, 5.7, "b"], [5.7, 7.2, "a"]]
    confused = aggregate([separation(truth, [[0, 7.2, 0]])])
    missing = aggregate([separation(truth, [[0, 5, 0], [5.7, 7.2, 0]])])
    assert confused["confusion"] == 0.7
    assert missing["confusion"] == 0
    assert confused["errors"] == missing["errors"] == 0.7
    assert missing["accuracy"][:2] == [0, 1]
