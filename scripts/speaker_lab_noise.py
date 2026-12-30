"""Paired diagnostic on development voices only. Never used in model selection."""
import numpy as np

from asr.verification import encode
from scripts.speaker_lab.corpus import ROOT, effect, read, save
from scripts.speaker_lab.features import model
from scripts.speaker_lab.stage import check


def paired(probes, gallery, rooms):
    """Compare the same speakers in both noise conditions, with a fixed gallery."""
    rows = np.arange(len(rooms))
    matched, other = (probes[rows, rooms ^ flip] @ gallery.T for flip in (0, 1))
    same = rooms[:, None] == rooms[None, :]
    different_people = ~np.eye(len(rooms), dtype=bool)
    return dict(
        matched_correct=int((matched.argmax(1) == rows).sum()),
        changed_correct=int((other.argmax(1) == rows).sum()),
        trials=len(rows),
        target_delta=float(np.diag(matched-other).mean()),
        impostor_delta=float(np.where(same, matched-other, other-matched)[different_people].mean()),
        wrong_same_room=int((rooms[other.argmax(1)] != rooms).sum()),
    )


def experiment():
    dest = ROOT/'noise.json'
    if dest.exists():
        return
    rooms = np.random.default_rng(123).permutation(24) % 2
    results = []
    for snr in (20, 10, 0):
        check()
        gallery, probes = [], []
        for i, room in enumerate(rooms):
            ref = read(ROOT/f'v{i}_1.wav', 0, 5)
            query = np.concatenate([read(ROOT/f'v{i}_{j}.wav') for j in (2, 4, 5)])[:80000]
            if min(len(ref), len(query)) < 80000:
                raise ValueError('Need five seconds per clip')
            gallery.append(encode(model(), effect(ref, np.random.default_rng(800+i), 'fan', snr, room)))
            probes.append([encode(model(), effect(query, np.random.default_rng(900+i), 'fan', snr, r))
                           for r in (0, 1)])
        results.append(dict(snr=snr, **paired(np.array(probes), np.array(gallery), rooms)))
    save(dest, results)


if __name__ == '__main__':
    experiment()
