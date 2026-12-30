import pytest

from scripts.speaker_round4.decision import assess, choose


def baseline():
    return dict(
        precision=0.98,
        far=0.01,
        unknown=300,
        accepted=90,
        recall=0.5,
        wrong_seconds=10,
        large=0.2,
        rare=30,
        found_rate=0.85,
        mae=0.5,
        zh_words=200,
        word=0.2,
        stability=0.99,
        sets={"english": dict(miss=0.1, der=0.2, far=0.01, wrong_seconds=10)},
        cross_far=0.01,
        overhead=0.15,
        models=1,
        envs=1,
        memory=100,
    )


def test_all_gates_and_abstention():
    b = baseline()
    r = dict(b, large=0.17, word=0.16)
    assert not any(assess(r, b)[k] for k in ("safety", "quality"))
    result = assess(dict(r, accepted=0, recall=0, overhead=None, unknown=299, stability=0.98, rare=29), b)
    assert set(result["safety"]) == {"coverage", "recall"}
    assert set(result["quality"]) == {"time", "repeat", "rare"}
    assert "cross" in assess(dict(r, cross_far=0.02), b)["safety"]
    r["sets"] = {"english": dict(miss=0.112, der=0.211, far=0.011, wrong_seconds=9)}
    assert "english-naming" in assess(r, b)["safety"]
    assert set(assess(r, b)["quality"]) == {"english-miss", "english-der"}


def test_safety_before_loss_and_cost_tie():
    r = dict(baseline(), safety=[], quality=[], loss=0.1)
    assert choose(dict(base=r, risky=dict(r, loss=0.01, safety=["unknown"]))) == "base"
    assert choose(dict(base=r, complex=dict(r, loss=0.095, models=2))) == "base"
    assert choose(dict(base=r, better=dict(r, loss=0.08, models=2))) == "better"


def test_open_set_ambiguity_short_and_conflict():
    pytest.importorskip("funasr")
    import numpy as np

    from scripts.speaker_round4.names import identify

    def probe(x):
        return [], None, [np.array(x)] * 2

    entries = [({"id": "x"},), ({"id": "y"},)]
    gallery = {"x": [1, 0], "y": [0, 1]}
    clips = {0: probe([1, 0]), 1: probe([0.7, 0.7]), 2: ([], None, []), 3: probe([0.6, -0.8])}
    names, why = identify(clips, entries, gallery, "N3-55-16-2")
    assert names == {0: "x", 3: "x"} and why[1] == "close" and why[2] == "short"
    clips[0] = probe([0.8, 0.6])
    names, why = identify(clips, entries, gallery, "N3-55-16-2")
    assert not names and why[0] == why[3] == "conflict"


def test_summary_pairing_and_private_escaping():
    pytest.importorskip("scipy")
    from scripts.report_speaker_round4 import paired, private_report

    rows = [{"B": {"der": v}, "E": {"der": v - 0.1}} for v in (0.3, 0.4, 0.5)]
    assert paired(rows, "E") == pytest.approx([-0.1] * 3)
    page = private_report(
        {
            "<job>": [
                dict(mode="E", seed=706, selected=2, raw=1, display={"<name>": 5}, excluded=["<script>"])
            ]
        }
    )
    assert "<script>" not in page and "&lt;name&gt;" in page


def test_deterministic_unknown_count():
    pytest.importorskip("funasr")
    import numpy as np

    from scripts.speaker_round4.separate import spectral

    x = np.repeat(np.eye(3), 40, axis=0) + np.random.default_rng(42).normal(scale=0.01, size=(120, 3))
    y = spectral(x)
    assert np.array_equal(y, spectral(x))
    fixed = spectral(x, count=3)
    assert len(set(fixed)) == 3 and all(len(set(part)) == 1 for part in np.split(fixed, 3))


@pytest.mark.xfail(reason="Frozen NME can fragment low-dimensional groups", raises=AssertionError)
def test_local_graph_keeps_three_separated_groups():
    pytest.importorskip("funasr")
    import numpy as np

    from scripts.speaker_round4.separate import spectral

    x = np.repeat(np.eye(3), 40, axis=0) + np.random.default_rng(42).normal(scale=0.01, size=(120, 3))
    assert len(set(spectral(x))) == 3
