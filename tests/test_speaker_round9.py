"""Offline additions must not disturb the original timeline."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".runtime/asr/bin/python"


@pytest.mark.skipif(not PYTHON.is_file(),reason="Requires local offline ASR runtime")
def test_round9_invariants():
    env = dict(os.environ, AUDIO_INTEL_LOAD_ENV="0", PYTHONPATH=os.pathsep.join(
        [str(ROOT / "tmp/splab4/metrics"), str(ROOT)]))
    subprocess.run([PYTHON, "-B", "-c", """
from scripts.score_round9 import merge
from scripts.round9_anchor import anchored
from scripts.round9_policy import short
from scripts.round9_review import bootstrap
from unittest.mock import patch
base=[[.5,.5,"甲"],[1.,1.2,"乙"]]
extra=[[.1,.2,"丙"],[.4,.6,"丁"],[.5,.5,"戊"],[.7,.8,"己"],[.8,1.1,"庚"]]
out=merge(base,extra)
assert out==[extra[0],base[0],extra[3],base[1]]
assert merge(out,extra)==out
assert anchored(base,base)==[]
assert anchored(base,out)==[extra[0],extra[3]]
assert bootstrap([0,0])==[0,0]
item={"start":0,"end":1,"prob":.93,"ratio":.01,"text":"嗯",
      "words":[{"start":.15,"end":.5,"text":"嗯"}]}
with patch("scripts.round9_policy.rows",return_value=[item]):
    assert short("test",[])==[[.15,.5,"嗯"]]
    assert short("test",base)==base
with patch("scripts.round9_policy.rows",side_effect=[[item],[dict(item,text="行")]]):
    assert short("test",[])==[]
"""],cwd=ROOT,env=env,check=True)


@pytest.mark.skipif(not PYTHON.is_file(), reason="Requires local offline ASR runtime")
def test_routing_and_frozen_aliases():
    env = dict(os.environ, AUDIO_INTEL_LOAD_ENV="0", PYTHONPATH=os.pathsep.join(
        [str(ROOT / "tmp/splab4/metrics"), str(ROOT)]))
    subprocess.run([PYTHON, "-B", "-c", """
from scripts.route_speaker_round9 import branch
from scripts.round9_group import coherent
from scripts.check_speaker_identity import intersect
from scripts.round9_policy import short
from unittest.mock import patch
import numpy as np
assert branch(np.zeros(16000))=="unchanged"
assert branch(np.repeat([.01,.1],16000))=="recover"
assert branch(np.repeat([.0001,.1],16000))=="unchanged"
assert branch(np.zeros(300*16000,dtype='f'))=="short-replies"
turns=[[0,1,0],[1,1.2,1],[1.2,1.9,0]]
words=[[0,.9,"开"],[1.1,1.9,"会"]]
# The last 10 ms bin covers point timestamps. Display names end
# at the previous exact boundary, even when the group spans that bin.
grouped=coherent(turns,words,.4)
assert grouped==[[0,1.91,0]]
assert intersect(turns,grouped,{0:"a",1:"b"},{0:"a"})==[[0,1,0],[1.2,1.9,0]]
d={"start":1,"end":2,"prob":.9,"ratio":.03,"text":"好",
   "words":[{"start":1.2,"end":1.6,"text":"好"}]}
for other in [dict(d,words=[{"start":1.6,"end":1.9,"text":"好"}]),dict(d,text="行")]:
    with patch("scripts.round9_policy.rows",side_effect=[[d],[other]]):
        assert short("n",[])==[]
"""],cwd=ROOT,env=env,check=True)


@pytest.mark.skipif(not PYTHON.is_file(), reason="Requires local offline ASR runtime")
def test_weak_utterance_guards_and_duplicate_votes():
    env = dict(os.environ, AUDIO_INTEL_LOAD_ENV="0", HF_HUB_OFFLINE="1",
               PYTHONPATH=os.pathsep.join([str(ROOT / "tmp/splab4/metrics"), str(ROOT)]))
    subprocess.run([PYTHON, "-B", "-c", """
import numpy as np
from unittest.mock import patch
from scripts.bridge_speaker_round9 import supplement
from scripts.limited_speaker_round9 import limited
from scripts.multiscale_speaker_round9 import stabilize
from scripts.speaker_round3.refine import frames

seed=[[0.,.2,"开"],[.6,.8,"会"]]
row=dict(start=0,end=.8,words=[dict(start=a,end=b,text=t)
    for a,b,t in [seed[0],[.3,.55,"个"],seed[1]]])
with patch("scripts.bridge_speaker_round9.rows",side_effect=[[row,row],[],[]]):
    assert supplement("demo",lambda n:seed)==seed
with patch("scripts.bridge_speaker_round9.rows",side_effect=[[row],[row],[]]):
    assert supplement("demo",lambda n:seed)==[seed[0],[.3,.55,"个"],seed[1]]

orig=[[0,12,0]]
new=[[0,4,2],[4,8,3],[8,12,0]]
track=frames(orig,1200)
inputs=([],orig,{},track,[(0,400),(400,800),(800,1200)],{})
assert limited(inputs,new)==new
assert limited(inputs,new,7)==orig
inputs=([],orig,{},track,[(0,150),(400,800),(800,1200)],{})
out=frames(stabilize(inputs,new),1200)
assert (out[:150]==0).all() and (out[400:800]==3).all()
repeated=[[0,8,2],[8,12,0]]
assert np.all(frames(stabilize(inputs,repeated),1200)[:800]==2)
"""], cwd=ROOT, env=env, check=True)
