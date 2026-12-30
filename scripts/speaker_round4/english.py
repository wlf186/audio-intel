import json
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from scripts.speaker_round3 import data, fetch
from scripts.speaker_round4.common import OLD, ROOT, load


def download(n):
    url = fetch.HF + "datasets/microsoft/NOTSOFAR/resolve/" + fetch.REV + "/" + fetch.BASE + n + "/"
    fetch.get(url + "gt_transcription.json", ROOT / (n + ".gt"), 2**21)
    fetch.get(url + "sc_meetup_0/ch0.wav", ROOT / (n + ".wav"), 2**25)
    print(n, flush=True)


if __name__ == "__main__":
    ids = sorted(p.stem for p in OLD.glob("MTG*.meta") if p.stem not in load(OLD / "notsofar.json"))
    names = [
        n
        for k in (3, 4, 5)
        for n in [s for s in ids if int(load(OLD / (s + ".meta"))["NumParticipants"]) == k][:16]
    ]
    assert len(names) == 48
    with patch.object(fetch, "ROOT", ROOT), patch.object(data, "ROOT", ROOT), ThreadPoolExecutor(5) as pool:
        list(pool.map(download, names))
        (ROOT / "notsofar.json").write_text(json.dumps(names))
        data.ns()
