import pytest


def test_stable_branch_boundaries_and_random_state():
    np = pytest.importorskip("numpy")
    pytest.importorskip("funasr")
    from unittest.mock import patch

    from funasr.models.campplus.cluster_backend import ClusterBackend

    from scripts.speaker_round5.run import cluster

    for n in (19, 20, 2047, 2048):
        x = np.random.default_rng(92).normal(size=(n, 8)).astype("float32")
        backend = ClusterBackend(merge_thr=0.78)
        if n == 2048:
            with patch("umap.umap_.UMAP") as reducer, patch("sklearn.cluster.HDBSCAN") as fit:
                fit.return_value.fit_predict.return_value = np.full(n, -1)
                assert (cluster(x, None, backend) == -1).all()
                assert reducer.call_args.kwargs["random_state"] == 0
                assert reducer.call_args.kwargs["n_jobs"] == 1
        elif n >= 20:
            with patch.object(backend, "forward", return_value=np.zeros(n)):
                cluster(x, None, backend)
                with patch("numpy.random.seed", side_effect=AssertionError):
                    first = backend.spectral_cluster.cluster_embs(x, 3)
                    second = backend.spectral_cluster.cluster_embs(x, 3)
                assert np.array_equal(first, second)
        else:
            assert len(cluster(x, None, backend)) == n
        with patch("scripts.speaker_round5.run.ORIGINAL") as old:
            cluster(x, 3, backend)
            old.assert_called_once_with(x, 3, backend)


def test_controls_are_single_variable():
    np = pytest.importorskip("numpy")
    pytest.importorskip("funasr")
    from unittest.mock import patch

    from scripts.speaker_round5.run import narrower, no_veto, v

    one = np.array([1.0, 0.0])
    other = np.array([0.93, 0.36756])
    entries = [(dict(id=str(i), name=str(i)), x, np.array([x]), False) for i, x in enumerate([one, other])]
    with patch.object(v, "decide_saved", v.decide, create=True):
        assert v.decide([one] * 2, None, entries)[1] == "close"
        assert narrower([one] * 2, None, entries)[1] == "accepted"
        assert narrower([one] * 2, [other] * 2, entries)[0] is None
        assert no_veto([one] * 2, [other] * 2, entries)[1] == "close"
        assert no_veto([one] * 2, [-one] * 2, entries[:1])[1] == "accepted"
        assert v.decide([one] * 2, [-one] * 2, entries[:1])[1] == "conflict"


def test_real_model_modes():
    import os

    if os.getenv("AUDIO_INTEL_ROUND5_REAL") != "1":
        pytest.skip("Requires local models and public lab recording")
    from unittest.mock import patch

    from scripts.speaker_round5.run import ROOT, cluster, corpus, pipeline

    x = corpus.read(ROOT / "MTG_32060.wav", 0, 45)
    vad = pipeline.run_vad(x, 16000)
    with patch.object(pipeline, "_cluster_speakers", cluster):
        for count in (None, 2):
            turns = pipeline.diarize(x, vad, count, 16)
            assert turns
            if count:
                assert len({t["speaker"] for t in turns}) == 2
        groups, assigned, status = pipeline.diarize(x, vad, None, 16, [], True)
        assert groups and not assigned and status["status"] == "empty"


def test_regression_gate_does_not_accept_stable_underperformance():
    pytest.importorskip("funasr")
    from copy import deepcopy

    from scripts.speaker_round5.report import gates

    baseline = {
        "中文": dict(precision=0.99, far=0.005, recall=0.66, wrong_seconds=2400),
        "中文六人以上": dict(der=0.17),
        "实录": dict(found=17),
        **{key: dict(der=0.2, fa=1) for key in ["英文", "中文混合", "跨设备混合"]},
    }
    candidate = deepcopy(baseline)
    doc = dict(
        sets=dict(B=baseline, C=candidate),
        repeat=dict(C=dict(agreement=1, counts=[6] * 5)),
        same_names=True,
        word=dict(C=0.14),
        time={"test": dict(overhead=0.15)},
        parity=True,
    )
    assert all(gates(doc).values())
    candidate["实录"]["found"] -= 1
    candidate["中文"]["recall"] -= 0.016
    assert {k for k, v in gates(doc).items() if not v} == {"少发言者", "召回", "预设召回下限"}


def test_native_window_timestamps_keep_python_tie_rounding():
    np = pytest.importorskip("numpy")
    pytest.importorskip("funasr")
    from scripts.speaker_round5.run import native

    z = dict(bounds=np.array([[2.675, 3.005]]), vad=np.array([[2.675, 3.005]]), raw=np.zeros((1, 192)))
    cache = native(z)
    assert cache["raw"] is z["raw"]
    for key in ("bounds", "vad"):
        assert type(cache[key][0, 0]) is float
        assert round(cache[key][0, 0], 2) == 2.67
