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


def test_first_requires_independent_support_and_no_rival():
    check("""
from scripts.speaker_round11 import *
e = dict(k=0,s="alpha",score=np.full(2,.8),gap=np.full(2,.3),votes=10,ratio=1.,
         risk=.1,ref=np.ones(2),strength=.86,agreement=.9,reverse=.9,
         idx=np.arange(10),local=np.ones((10,2)),times=np.arange(10)/10,
         **{k:np.ones(10) for k in ("quality","length","clean","stable","energy")})
assert len(choose([e])[1])==5
assert choose([dict(e,votes=9)]) is None
assert choose([dict(e,reverse=.1)]) is None
assert choose([dict(e,times=np.zeros(10))]) is None
assert choose([e,dict(e,k=1,strength=.85)]) is None
assert choose([dict(e,score=np.full(2,.60),gap=np.full(2,.4),ratio=.9)]) is None
assert choose([dict(e,score=np.full(2,.60),gap=np.full(2,.4))]) is not None
""")


def test_local_names_never_extend_to_neighbors_or_overlaps():
    check("""
from scripts.speaker_round11 import *
meta = np.array([[i*400,i*400+300,0,3] for i in range(6)])
choice = ({"k":0,"s":"alpha"},np.arange(5))
group = np.zeros(2400,int)
group[100] = 1
confidence = np.ones(2400)
confidence[101] = .2
wi = np.array([0,100,101,102,103,500,900,1300,1700,2100])
anon = np.zeros(len(wi),int)
anon[3] = 1
size = np.full(len(wi),4)
name,mask,words = expose(choice,meta,group,confidence,wi,size,anon)
assert name=="alpha" and np.array_equal(np.where(words)[0],[4,5,6,7,8])
assert not mask[100:102].any() and not mask[2000:].any()
assert expose(choice,meta,group,confidence,wi,size-1,anon) is None
assert expose(choice,meta,group,confidence*.2,wi,size,anon) is None
assert group.sum()==1 and anon.sum()==1
""")


def test_gates_reject_partial_datasets_and_unknown_accepts():
    check("""
from scripts.accept_round11 import device_ok
from scripts.speaker_round11 import *
r = Counter(present=40,empty=40,newright=33,vright=32)
assert device_ok(r,40) and not device_ok(r,400)
for key in ["newfa","newwrong","vright"]:
    assert not device_ok(r+Counter({key:1}),40)
a = Counter(chars=100,cs=100,bad=1,bad_cs=1)
assert acceptable(a)
for k in ("wrong","bad","bad_cs"):
    assert not acceptable(a+Counter({k:1}))
r = {k:Counter(total=n) for k,n in zip(["full","only","empty","omit"],[50,71,50,212])}
r["full"]["hit"]=40
r["only"].update(hit=30,meetings=18)
assert real_ok(r)
r["only"]["meetings"]-=1
assert not real_ok(r)
""")


def test_no_gallery_order_shortcut_or_duplicate_identity():
    check("""
from scripts.first_round11 import first
import numpy as np
g = np.repeat(np.eye(12)[:,None,:],3,axis=1)
m = np.zeros((40,3),int)
m[:,2] = np.repeat(np.arange(8),5)
ids = np.arange(8)
p = np.repeat(g[:8],5,axis=0)
for order in (ids, ids[::-1]):
    hit = first(np.concatenate([g[order],p]),m,order,g[:8])
    assert hit and hit[1]==hit[2]
assert first(np.concatenate([np.repeat(g[:1],8,0),p]),m,ids,g[:8]) is None
""")


def test_held_names_skip_new_inference():
    check("""
from unittest.mock import patch
from scripts import private_round11 as replay
def fake(jobs):
    for _ in jobs:
        turns,names=replay.prior.protected([],[],{0:"x"},{},"conservative")
        assert names=={0:"x"}
with patch.object(replay,"verify"),patch.object(replay,"frozen_voice"),patch.object(replay.prior,"run",fake),patch.object(
        replay.prior,"protected",return_value=([],{0:"x"})),patch.object(replay,"predict") as predict:
    assert not replay.replay(["a","b"])
    predict.assert_not_called()
""")


def test_strong_local_evidence_is_required_when_old_turns_disagree():
    check("""
import numpy as np
from scripts.witness_round11 import choose
e = dict(k=0,s="x",score=np.full(2,.8),gap=np.full(2,.4),votes=10,ratio=1.,
         risk=.1,ref=np.ones(2),strength=.86,agreement=.9,reverse=.1,
         idx=np.arange(10),local=np.full((10,2),.75),times=np.arange(10)/10,
         quality=np.ones(10),stable=np.ones(10))
assert len(choose([e])[1])==5
assert choose([e,dict(e,k=1)]) is None
assert choose([dict(e,ratio=.9)]) is None
e["local"][4:,0]=.65
assert choose([e]) is None
""")


def test_split_needs_confirmation_on_the_new_timeline_and_clean_short_turns():
    check("""
import numpy as np
from scripts.split_round11 import confirmed
e = dict(k=0,s="x",score=np.full(2,.8),gap=np.full(2,.4),votes=10,ratio=1.,
         risk=.1,ref=np.ones(2),strength=.86,agreement=.9,reverse=.1,
         idx=np.arange(10),local=np.full((10,2),.5),times=np.arange(10)/10,
         quality=np.ones(10),stable=np.ones(10),length=np.zeros(10),clean=np.ones(10))
assert not confirmed([e],{})
assert not confirmed([e],{0:"y"})
assert confirmed([e],{0:"x"})[0]["s"]=="x"
assert not confirmed([dict(e,length=np.full(10,np.log(4)))],{0:"x"})
assert not confirmed([dict(e,clean=np.full(10,.2))],{0:"x"})
""")
