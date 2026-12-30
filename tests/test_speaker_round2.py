from scripts.speaker_round2.accept import reasons


def test_modules_independently_reject_abstention_and_regression():
    v2 = dict(
        der=0.2,
        accepted=17,
        known=20,
        unknown=20,
        precision=1,
        recall=0.85,
        wrong_seconds=10,
        count_error=0.8,
        far=0,
    )
    trial = dict(v2, der=0.15, wrong_seconds=5)
    group = {"A": v2, "B": v2, "C": trial, "D": dict(v2, recall=0.95), "E": dict(trial, recall=0.95)}
    groups = {key: group.copy() for key in ("mandarin", "cross", "small", "large", "clean", "all")}
    repeat = [{"new": {"agreement": 0.99}}]
    assert not any(reasons(groups, repeat).values())
    groups["cross"]["E"] = dict(trial, accepted=0, precision=None)
    groups["mandarin"]["D"] = dict(v2, far=0.05)
    errors = reasons(groups, repeat)
    assert not errors["C"] and errors["D"] and errors["E"]
    groups["small"]["C"] = dict(trial, der=0.22)
    assert reasons(groups, repeat)["C"]


def test_solo_control_removes_overlap():
    import pytest

    pytest.importorskip("funasr")
    from scripts.speaker_round2.controls import solo

    assert solo([(0, 5, "a"), (1, 3, "b"), (2, 6, "a"), (7, 9, "b")]) == [[0, 1, 0], [3, 6, 0], [7, 9, 1]]


def test_conflicting_clips_abstain():
    import pytest

    pytest.importorskip("funasr")
    import numpy as np
    from scripts.speaker_round2.match import predict

    a, b = np.eye(2)
    refs = [({"id": i}, x, np.stack([x]), False) for i, x in enumerate((a, b))]
    extra = dict(enumerate((a, b)))
    rule = dict(branch="fusion", weights=[1] * 9, bias=5, cutoff=0)
    assert predict({0: ([a] * 3, [a] * 3, [b] * 3)}, refs, extra, rule)[0] == {}
    assert predict({0: ([b] * 3, None, [b] * 3)}, refs, extra, rule)[0] == {0: 1}
    assert predict({0: ([b], None, [b])}, refs, extra, rule)[0] == {}


def test_unique_secondary_loader_and_score_dimensions():
    import pytest

    pytest.importorskip("funasr")
    import numpy as np
    from scripts.speaker_round2.match import evidence

    a, b = np.eye(2)
    refs = [({"id": i}, x, np.stack([x]), False) for i, x in enumerate((a, b))]
    extra = {1: a, 0: b}
    tracks = ([a] * 3, None, [a] * 3)
    assert evidence(tracks, refs, extra, "cam")[0] == 0
    assert evidence(tracks, refs, extra, "eres")[0] == 1
    assert len(evidence(tracks, refs, extra, "fusion")[1]) == 9


def test_private_comparison_stays_local_and_scoped_to_job(tmp_path, monkeypatch):
    import json
    from scripts import report_speaker_round2 as report

    monkeypatch.setattr(report, "ROOT", tmp_path)
    monkeypatch.setattr(report, "OUT", tmp_path / "public")
    item = dict(counts=[1] * 6, duration={"<name>": 2}, groups=[])
    doc = dict(job="one", selected=1, usable=1, results=dict.fromkeys("ABCDE", item))
    (tmp_path / "private.json").write_text(json.dumps(doc), encoding="utf8")
    for job in ["one", "two"]:
        first = dict(doc, job=job)
        (tmp_path / "first_local.json").write_text(json.dumps(first), encoding="utf8")
        report.private()
        html = (tmp_path / "private.html").read_text(encoding="utf8")
        assert ("同一任务两次运行" in html) == (job == "one")
        assert "&lt;name&gt;" in html and "<name>" not in html
        assert not report.OUT.exists()
