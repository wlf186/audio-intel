"""Anonymous synthetic controls. The tests need no recording, GPU or service."""

import pytest
np = pytest.importorskip("numpy")


def test_levels_and_time_are_independent(monkeypatch):
    pytest.importorskip('soundfile')
    pytest.importorskip('scipy')
    from scripts.speaker_round6 import scenes as s
    monkeypatch.setattr(s, 'background', lambda i: (np.ones(513), 1, 'mock'))
    monkeypatch.setattr(s.c, 'read', lambda path: np.sin(np.arange(12000) * .072))
    a, clean = s.scene(0, 'clean')
    b, quiet = s.scene(0, 'quiet')
    _, mixed = s.scene(0, 'mixed')
    assert clean['turns'] == quiet['turns'] == mixed['turns']
    np.testing.assert_allclose(b, a*10**(-24/20), atol=1e-7)
    assert {r[0] for r in mixed['active_dbfs_snr']} == {-24, -34, -39, -44, -49}
    assert len(mixed['turns']) == 24
    assert {s for l,h,s in mixed['turns']} == set(map(str, range(8)))
    assert np.isfinite(a).all() and np.max(abs(a)) < 1


def test_chunk_limit_and_source_preservation(monkeypatch):
    pytest.importorskip('funasr')
    from scripts.speaker_round6 import gain

    class Store:
        def __len__(self):
            return 16000*79

        def __getitem__(self, key):
            assert key.stop - key.start <= 960000
            return np.full(key.stop-key.start, .03, dtype='f')

    monkeypatch.setattr(gain.pipeline, 'run_vad', lambda x, rate: x)
    result = gain.extra_regions(Store())
    assert len(result) == len(Store())
    assert np.allclose(result, .24)


def test_probe_exclusions_and_unknowns():
    pytest.importorskip('funasr')
    from scripts.speaker_round6 import run
    row = dict(turns=[[0., 6., 0], [7., 8., 1]], excluded=[0])
    assert run.ranges(row) == {0: [(48000,96000)], 1: []}
    assert run.predict({0: ([], None, [], None)}, [], {}, 'C')[0] == {}


def test_quality_does_not_prefer_loudness():
    pytest.importorskip('funasr')
    from scripts.speaker_round6.run import quality
    x = np.repeat([.01,.001,.001,.01],16000)
    assert quality(x) == pytest.approx(quality(x/10),rel=1e-5)
    assert quality(x) > quality(np.ones(len(x))*.1)


def test_gain_without_enhanced_file(monkeypatch):
    pytest.importorskip("funasr")
    from scripts.speaker_round6 import run

    source = np.sin(np.arange(96000)*.07).astype('f')*.01
    monkeypatch.setattr(run.v, 'encode', lambda model, x: x.std())
    row = dict(turns=[[0., 6., 1]], excluded=[])
    for mode in ('gain', 'hp', 'E'):
        raw, wet, _, _ = run.probes(row, source, None, mode, {}, None)[1]
        assert len(raw) == 2 and wet is None and min(raw) > 0
