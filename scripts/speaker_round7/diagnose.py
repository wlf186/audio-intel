"""Post-selection sensitivity check only. Never feed its results to selection."""
from unittest.mock import patch

import numpy as np

from .evaluate import GROUPS, lab, proposals, attributes
from .prepare import R, D, idle


def backend(vectors, speakers, cluster):
    if len(vectors)<2048:
        labels = cluster.umap_hdbscan_cluster(vectors)
    else:
        labels = cluster.spectral_cluster(vectors, None)
    return cluster.merge_by_cos(labels,vectors,.78)


def measure(n):
    idle()
    dest = D/(n+".diagnostic")
    if dest.exists():
        return
    x = lab.c.read(R/(n+".wav"))
    z = dict(np.load(R/(n+".npz")))
    p = np.load(R/(n+".frames.npy"))
    truth = lab.reference(n)
    words = lab.json.loads((R/(n+".words.json")).read_text())
    rows = proposals(x,z,p,["V","A","B","AB"])
    with patch.object(lab.pipeline,"_cluster_speakers",backend):
        rows["other"] = proposals(x,z,p,["V"])["V"]
    results = {}
    for name,row in rows.items():
        stats = lab.score(truth,row["turns"])
        stats["chars"] = attributes(words,truth,row["turns"],{},x,None)
        stats["windows"] = len(z["raw"])
        results[name] = stats
    lab.c.save(dest,results)
    print(n,[r["predicted"] for r in results.values()],flush=True)


if __name__=="__main__":
    for n in GROUPS["words"]:
        measure(n)
