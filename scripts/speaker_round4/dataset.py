"""Frozen evaluation cohorts. Each session is scored once per candidate."""

from scripts.speaker_round4.common import ROOT, ids, load, save
from scripts.speaker_round4.dev import cases


def plan():
    cn = ids("CN")
    assert cn and len(ids("stress")) == 16
    large = [n for n in cn if len({s for a, b, s in load(ROOT / (n + ".truth.json"))}) >= 6]
    langs = load(ROOT / "notsofar.json")
    assert len(langs) == 48
    docs = dict(
        chinese=cn,
        english=langs,
        stress=ids("stress"),
        mix=[n for n in ids("mix") if n not in cases()[0]],
        small=sorted(
            p.stem for p in (ROOT / "AliMeeting/Test_Ali_far").glob("*.rttm") if p.stem not in cases()[2]
        ),
        large=[n for n in ids("L_") + ids("S_") + ids("M_") if n not in cases()[-1]],
    )
    assert not set(sum(docs.values(), [])).intersection(sum(cases(), []))
    save(
        ROOT / "split.json",
        dict(groups=docs, words=large[:: max(1, len(large) // 6)][:6], development=cases()),
    )


if __name__ == "__main__":
    plan()
