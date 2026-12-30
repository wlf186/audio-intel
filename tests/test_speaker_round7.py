"""Offline only. No deployment configuration or private recordings."""
import pytest
np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
from scripts.speaker_round7.refine import cross, runs, split


def sample():
    p = np.zeros((1200,8))
    for i in range(4):
        p[300*i:300*i+240,i%2] = .96
    t = np.arange(.4,12,.6)
    z = dict(bounds=np.stack([t-.3,t+.3],1),raw=np.eye(2)[(t//3).astype(int)%2])
    return dict(turns=[[0.,12.,0]],excluded=[2]),z,p


def test_split_requires_independent_acoustic_support():
    row,z,p = sample()
    out = cross(row,z,p)
    assert {k for a,b,k in out["turns"]} == {0,1}
    assert sum(round((b-a)*100) for a,b,k in out["turns"]) == 1200
    assert out["excluded"] == [2] and row["turns"] == [[0.,12.,0]]
    assert cross(row,dict(z,raw=np.ones_like(z["raw"])),p)==row
    assert cross(row,z,p[:600])==row
    assert cross(row,z,np.maximum(p,.5))==row
    assert cross(row,z,p*np.nan)==row


def test_silence_and_extra_speakers_preserved():
    row,z,p = sample()
    assert runs(np.array([-1,0,0,-1,2]))==[(1,3,0),(4,5,2)]
    row["turns"] = [[0.,12.,8]]
    assert cross(row,z,p)==row


@pytest.mark.parametrize("n",[119,120,2047,2048,2049])
def test_one_voice_cannot_trigger_split(n):
    labels,noise = split(np.ones((n,3)),np.zeros(n,int),[])
    assert not labels.any() and not noise.any()


def test_safety_independent_gates():
    pytest.importorskip("soundfile")
    from scripts.speaker_round7.report import safe
    v = dict(correct=10,wrong=1,fa=0,seconds=52)
    assert safe(v,v)
    for k in v:
        assert not safe(v,dict(v,**{k:v[k]+(-1 if k=="correct" else 1)}))
