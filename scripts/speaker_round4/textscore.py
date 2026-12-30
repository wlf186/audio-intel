"""Compute character- or word-level attribution and cp error with shared ASR outputs."""

import re
import tarfile
from collections import defaultdict
from pathlib import Path

import numpy as np

from asr.speaker_index import SpeakerIndex
from scripts.speaker_lab import metrics
from scripts.speaker_round4.common import ROOT, load, save
from scripts.speaker_round4.dev import reference


def grids():
    for path, prefix in [(ROOT.parent / "splab2/test.tar.gz", ""), (ROOT / "ali.tgz", "CN")]:
        with tarfile.open(path, "r|gz") as t:
            for m in t:
                if m.name.endswith(".flac"):
                    break
                if not m.name.endswith(".TextGrid"):
                    continue
                n = prefix + Path(m.name).stem
                text = t.extractfile(m).read().decode("utf-8-sig")
                rows = []
                for tier in re.split(r"item\s*\[\d+\]:", text)[1:]:
                    s = re.search('name *= *"([^"]+)"', tier)[1]
                    for a, b, line in re.findall(
                        r'xmin\s*=\s*([\d.e+-]+)\s*xmax\s*=\s*([\d.e+-]+)\s*text\s*=\s*"([^"]*)"', tier
                    ):
                        if float(b) > 361 and line.strip():
                            rows.append([max(0, float(a) - 361), float(b) - 361, s, line])
                save(ROOT / (n + ".trans.json"), sorted(rows))


def measure(n, turns, mapping=None):
    from meeteval.wer.wer.cp import cp_word_error_rate

    words = load(ROOT / (n + ".words.json"))
    index = SpeakerIndex([dict(start=a, end=b, speaker=str(s)) for a, b, s in turns])
    labels = [index.speaker_at(a, b) for a, b, w in words]
    if mapping:
        labels = [mapping.get(k, "grp-" + k) for k in labels]
    ref = reference(n)
    tab = metrics.table(ref, [[a, b, s] for (a, b, w), s in zip(words, labels)])
    _, assignment = metrics.align(tab[2][1:, 1:])
    count = correct = total = 0

    def norm(w):
        return (
            re.findall(r"[a-z0-9']+", w.lower())
            if n.startswith("MTG")
            else re.findall(r"[\u3400-\u9fffA-Za-z0-9]", w.lower())
        )

    pred = defaultdict(list)
    for (a, b, w), s in zip(words, labels):
        tok = norm(w)
        total += len(tok)
        pred[s].extend(tok)
        i = round(50 * (a + b))
        truth = np.flatnonzero(tab[4][:, i])
        if len(truth) == 1:
            count += len(tok)
            correct += len(tok) * int(assignment.get(tab[1].index(s)) == int(truth[0]))
    d = dict(count=count, correct=correct, total=total, error=1 - correct / max(1, count))
    truth = defaultdict(list)
    if n.startswith("MTG"):
        for v in load(ROOT / (n + ".gt")):
            if not v["speaker_id"].startswith("<"):
                truth[v["speaker_id"]].extend(norm(v["text"]))
    elif (ROOT / (n + ".trans.json")).exists():
        for a, b, s, w in load(ROOT / (n + ".trans.json")):
            truth[s].extend(norm(w))
    if truth:
        streams = lambda d: {str(s): " ".join(t) for s, t in d.items()}
        q = cp_word_error_rate(streams(truth), streams(pred))
        d.update(cp_errors=q.errors, cp_length=q.length)
    return d


if __name__ == "__main__":
    grids()
