"""Offline checks for frozen word sequences and independent quality constraints."""
import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("soundfile")
pytest.importorskip("scipy")

from scripts.speaker_round8 import data, gates, gaps, iterate, protect, score


def test_literal_identity_and_transcript():
    assert data.norm("开<sil>会。")=="开会"
    assert score.edit("我先说", "我说")==1
    assert score.edit("你好", "您好")==1


def test_name_projection_does_not_assign_new_speech():
    old=[[1,6,0],[7,9,1]]
    fresh=[[1,5,2],[5,9,3]]
    result,names=protect.protected(old,fresh,{0:"P"},{2:"P"},"conservative")
    assert list(names.values())==["P"]
    assert all(1<=a<b<=5 for a,b,k in result if k in names)
    assert all(k not in names for a,b,k in result if b>6)


def test_existing_words_survive(tmp_path,monkeypatch):
    words=[[.1,.5,"开"],[4.,4.4,"会"]]
    monkeypatch.setattr(iterate,"D",tmp_path)
    monkeypatch.setattr(iterate,"original",lambda n:words)
    data.c.save(tmp_path/"test.gapwet",[dict(start=1,end=2,words=[
        dict(text="始",start=1,end=1.4),dict(text="开",start=1.4,end=2)])])
    combined=iterate.combine("test","gapwet")
    assert combined[::3]==words and len(combined)==4


def test_missing_speech_fails_joint_score(monkeypatch):
    monkeypatch.setattr(score,"load",lambda _: [[0,2,"x","第一句",-44],[3,4,"y","第二句",-44]])
    stats=score.simulated("test",[[0,2,1]],[[.1,1.6,"第一句"]])
    assert stats["total"]==2 and stats["hit"]==1
    assert score.simulated("test",[[0,2,1]],[[.1,1.6,"第一句"]],{1:"y"})["hit"]==0


def test_safety_cannot_be_offset_by_gains():
    rows={n:dict(V=dict(low=100,error=10),A=dict(low=100,error=5,fa=1)) for n in ("r1","r2")}
    result=gates.compare(rows,"A")
    assert "real.unknown" in result["failures"]
    assert "real.weak" not in result["failures"]


def test_joint_thresholds_are_inclusive_and_independent():
    rows = {n: {"V": {"low": 100, "error": 10}, "A": {"low": 100, "error": 8}}
            for n in ("r1", "r2")}
    for group in ("mix0", "mix5", "all0", "clean"):
        rows[f"c-{group}-1"] = {"V": {"total": 20, "hit": 2}, "A": {"total": 20, "hit": 5}}
    assert gates.compare(rows, "A")["failures"] == []
    rows["c-mix0-1"]["A"]["hit"] = 4
    rows["c-clean-1"]["A"]["wrong"] = 1
    assert set(gates.compare(rows, "A")["failures"]) == {"mix0.retrieval", "clean.false_names"}
    del rows["c-clean-1"]
    assert "missing clean" in gates.compare(rows, "A")["failures"]


def test_broad_dynamic_range_alone_does_not_trigger(monkeypatch):
    from scripts.speaker_recovery import guard
    monkeypatch.setattr(guard, "profile", lambda n: (22, .3))
    monkeypatch.setattr(guard, "level", lambda n: (np.ones(400), np.ones(400)*.01, 1))
    monkeypatch.setattr(guard, "original", lambda n: [[0, 3.4, "保留"]])
    assert not guard.trigger("test")
    monkeypatch.setattr(guard, "original", lambda n: [[0, 2.4, "保留"]])
    assert guard.trigger("test")


def test_edit_lower_bound_respects_immutable_characters():
    from scripts.speaker_recovery.limit import bound
    assert bound("我们开会", "我会") == 0
    assert bound("我们开会", "我走") == 1
    assert bound("我们开会", "开我") == 1


def test_wrong_name_blocks_joint_success_even_with_correct_transcript(monkeypatch):
    ref = [[0, 2, "A", "会议开始", -44]]
    monkeypatch.setattr(score, "load", lambda _: ref)
    turns = [[0, 2, 1]]
    words = [[0, 2, "会议开始"]]
    assert score.simulated("x", turns, words, {1: "B"})["hit"] == 0
    assert score.simulated("x", turns, words, {})["hit"] == 1


def test_exact_time_filter_avoids_frame_rounding_collision():
    from scripts.speaker_round8_result import strict_merge
    old = [[0, .402, "开"], [.8, 1, "会"]]
    collision = [.401, .55, "始"]
    valid = [.56, .7, "个"]
    assert strict_merge(old, [old[0], collision, valid, old[1]]) == [old[0], valid, old[1]]
    with pytest.raises(ValueError):
        strict_merge(old, [old[0], [.8, 1.01, "会"]])


def test_name_display_requires_same_identity_on_same_interval():
    from scripts.check_speaker_identity import intersect

    before = [[0, 1, 1], [1, 2, 2], [3, 5, 1]]
    after = [[.5, 4, 3], [4, 6, 4]]
    accepted = intersect(before, after, {1: "p", 2: "q"}, {3: "p", 4: "q"})
    assert accepted == [[.5, 1, 3], [3, 4, 3]]
    assert intersect(before, after, {}, {3: "p"}) == []


def test_both_rooms_stay_together_in_resampling():
    from scripts.speaker_round8_result import paired

    rows = {
        f"x-{i}-mix0-{j}": {"V": {"total": 10, "hit": 4}, "A": {"total": 10, "hit": 2+6*j}}
        for i in range(3) for j in (0, 1)
    }
    assert paired(rows, "A") == [10., 10.]
    rows["x-0-mix0-1"]["A"]["total"] = 9
    with pytest.raises(ValueError):
        paired(rows, "A")
