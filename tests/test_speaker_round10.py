"""Local lab checks use generated vectors, never the service or its database."""
import os
from pathlib import Path
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".runtime/asr/bin/python"
pytestmark = pytest.mark.skipif(not PYTHON.is_file(), reason="Requires local ASR environment")


def check(code: str) -> None:
    env = dict(os.environ, AUDIO_INTEL_LOAD_ENV="0", OPENBLAS_NUM_THREADS="1",
               PYTHONPATH=os.pathsep.join([str(ROOT/"tmp/splab4/metrics"),str(ROOT)]))
    subprocess.run([PYTHON,"-B","-c",code],cwd=ROOT,env=env,check=True)


def test_disjoint_votes_and_gallery_removal():
    check("""
import numpy as np
from scripts.speaker_round10 import evidence, tiles_for
from scripts.identity_round10 import select
refs = np.array(["a","b","c"])
gallery = np.repeat(np.eye(3)[:,None,:],2,axis=1)
v = np.concatenate([gallery,np.repeat(gallery[:1],4,axis=0)])
meta = np.array([[0,1200,0,3,1,0],[0,400,0,0,1,0],[400,800,0,0,1,0],[800,1200,0,0,1,0]])
assert not evidence(refs,v,meta)
meta[0,1]=300
meta[2,3]=3
rows = evidence(refs,v,meta,method="center")
assert rows[0]["votes"]==2
assert select(rows)[0]["s"]=="a"
assert not select(rows+[dict(rows[0],k=1)])
assert not select([dict(rows[0],gap=np.array([.6,-.01]))])
assert not select([dict(rows[0],risk=.85)])
assert not select(evidence(refs,v,meta,omit="a",method="center"))
edges=list(tiles_for(1,18))
assert edges[0][0]==1 and edges[-1][1]==18
assert all(h-l>=3 for l,h in edges)
assert all(b==c for (_,b),(c,_) in zip(edges,edges[1:]))
""")


def test_sparse_aliases_do_not_mutate_groups_or_override_names():
    check("""
import numpy as np
from scripts.identity_round10 import predict
meta = np.array([[i*300,(i+1)*300,i//4,3,1,0,.01] for i in range(8)])
group = np.repeat([0,1],1200)
post = np.eye(2)[group]
post[1800:1900] = .5
alias = np.where(group==0,"a","")
rows = [dict(k=k,s=s,score=np.ones(2),gap=np.ones(2),votes=4,ratio=1.,risk=0.,
             ref=np.ones(2),local=np.ones((8,2)),margin=np.ones((8,2))) for k,s in enumerate("ab")]
out = predict(meta,rows,post,group,alias,{0:"a"},group)
assert (out[:1200]=="a").all() and out[1507]=="b" and out[1850]==""
assert np.array_equal(group,np.repeat([0,1],1200))
assert (alias[1200:]=="").all()
assert np.array_equal(predict(meta,rows[1:],post,group,alias,{0:"a"},group),alias)
assert np.array_equal(predict(meta,rows,post,group,alias,{0:"a",1:"c"},group),alias)
""")


def test_reject_regressions_even_with_positive_global_totals():
    check("""
from scripts.accept_round10 import gates, passed, interval
from collections import Counter
assert interval([0,0])==[0,0]
controls=dict(vok=4,trialok=5,vfa=1,trialfa=1)
assert not passed(dict(controls,trialfa=2))
r=Counter(weak=22775,correct=151,normal=125372,weakErr=477,normalErr=3495,
          time=115541,wrong=1,loo=2,omitted=212)
report=dict(total=r,ci=[1,20],without_best=1)
assert all(gates(report,[controls,controls]).values())
for k in ("regress","weakErr","normalErr","time","wrong","loo","fa"):
    r[k]+=1
    assert not all(gates(report,[controls,controls]).values())
    r[k]-=1
""")
