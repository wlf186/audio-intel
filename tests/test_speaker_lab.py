import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
from scripts.speaker_lab import metrics


def test_no_identity_remapping_and_open_set():
    ref = [(0, 3, "A"), (3, 9, "B")]
    t = metrics.table(ref, [(0, 3, 2), (3, 9, 0)])
    assert metrics.separation(t)['der'] == 0
    stats = metrics.identity(t, ['A'], {0: 'A', 2: 'A'})
    assert stats['fa'] == 1 and stats['correct'] == 0 and stats['final_count'] == 1
    assert metrics.ratios([stats])['wrong_seconds'] == 6
    assert metrics.ratios([metrics.identity(t, ['A'], {})])['precision'] is None


def test_der_counts_overlap_missed_false_and_confusion():
    t = metrics.table([(0, 3, 'a'), (2, 5, 'b')], [(1, 6, 9)])
    s = metrics.separation(t)
    assert s['missed'] == 1 and s['false_alarm'] == 1 and s['confusion'] == 1
    assert s['der'] == .75 and s['excess_overlap'] == 1
    assert s['full_der'] == pytest.approx(4/6)


def test_no_mixed_registration():
    pytest.importorskip('soundfile')
    from scripts.speaker_lab.corpus import isolated
    segments = [(0, 10, 'x'), (5, 7, 'y'), (11, 30, 'x')]
    assert isolated(segments, 'x', 15) == [(.1, 4.9), (7.1, 9.9)]


def test_cluster_seed_and_conflicting_tracks():
    pytest.importorskip('sklearn')
    from scripts.speaker_lab.candidates import local, classify
    a, b = np.eye(2)
    x = np.stack([a, b]*50)
    assert np.array_equal(local(x, .4), local(x, .4))
    entries = [({'id': i}, v, np.stack([v]), False) for i, v in enumerate([a, b])]
    args = [.5, .1, .6, 3, 'both', 'mean']
    assert classify({0: (x[::2], x[1::2])}, entries, args) == {}
    assert classify({0: (x[::2], x[::2])}, entries, args) == {0: 0}


def test_cohort_refuses_conflicting_tracks_and_single_reference():
    pytest.importorskip('sklearn')
    from scripts.speaker_lab.candidates import classify
    a, b = np.eye(2)
    x, y = np.stack([a]*5), np.stack([b]*5)
    entries = [({'id': i}, v, np.stack([v]), False) for i, v in enumerate([a, b])]
    config = ['cohort', .5, .12, .7, 2, 'both']
    assert classify({1: (x, x)}, entries, config) == {1: 0}
    assert classify({1: (x, x)}, entries[:1], config) == {}
    assert classify({1: (x, y)}, entries, config) == {}


def test_public_gallery_uses_person_id_and_excludes_unenrolled_participant(tmp_path, monkeypatch):
    pytest.importorskip('funasr')
    from scripts.speaker_lab import evaluate
    monkeypatch.setattr(evaluate, 'ROOT', tmp_path)
    monkeypatch.setattr(evaluate, 'reference', lambda *_: (np.ones(2), None, None))
    for clip in ['R1_M1_31_0', 'R1_M1_32_0', 'R2_M2_33_0', 'R2_M2_34_0']:
        (tmp_path/f'{clip}.wav').touch()
    gallery, _ = evaluate.enrollment('R1_M1', [(0, 2, '31'), (3, 7, '33')])
    assert [p['id'] for p, _ in gallery] == ['31', '32', '34']


def test_paired_background_changes_only_probe_condition():
    pytest.importorskip('funasr')
    from scripts.speaker_lab_noise import paired
    gallery = np.eye(2)
    probes = np.stack([gallery, gallery])
    result = paired(probes, gallery, np.arange(2))
    assert result['matched_correct'] == 2
    assert result['changed_correct'] == 0
    assert result['wrong_same_room'] == 2
    assert result['target_delta'] == result['impostor_delta'] == 1


def test_frozen_rejection_audit():
    pytest.importorskip('funasr')
    from scripts.audit_speaker_lab import reason
    a, b = np.eye(2)
    x = np.stack([a]*5)
    entries = [({'id': 0}, a, np.stack([a]), False)]
    config = [.7, .03, .9, 3, 'raw', 'robust']
    assert reason([x], entries, config) == 'passed_local'
    assert reason([x[:2]], entries, config) == 'short'
    assert reason([np.stack([b]*4)], entries, config) == 'score'
    assert reason([np.stack([a]*4+[b])], entries, config) == 'support'
