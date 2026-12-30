"""Local long-recording regression. Never write task contents or gallery analysis."""
from collections import Counter
from contextlib import closing, ExitStack
import filecmp
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from unittest.mock import patch

import numpy as np
import soundfile as sf
from scipy.ndimage import uniform_filter1d

from asr import pipeline, verification
from asr.enhancement import enhanced_speech_regions, merge_regions
from audio_intel.config import settings
from scripts import speaker_round9 as lab, score_round9 as score
from scripts.round9_policy import short
from scripts.speaker_lab import features
from scripts.speaker_round7.refine import runs
from scripts.speaker_round8.protect import protected


def read(job):
    uri = Path("data/audio_intel.sqlite3").resolve().as_uri()+"?mode=ro"
    with closing(sqlite3.connect(uri,uri=True)) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT request_json,result_json FROM jobs WHERE id=? AND state='succeeded'",(job,)).fetchone()
        if not row:
            raise ValueError("Missing successful recording")
        request, result = map(json.loads,row)
        people = []
        for person in request["voiceprint_person_ids"]:
            entry = db.execute("SELECT id,name FROM voiceprint_people WHERE id=?",(person,)).fetchone()
            if entry is None:
                raise ValueError("Person unavailable")
            samples = db.execute("SELECT * FROM voiceprint_samples WHERE person_id=? ORDER BY created_at DESC,id",(person,))
            people.append(dict(entry,samples=[dict(s) for s in samples]))
    return Path(request["input_path"]).parent.parent/"output", result, people


def run(jobs):
    from scripts.limited_speaker_round9 import seal
    seal()
    acceptance = lab.load(lab.OUT/"acceptance.json")
    if acceptance["failed"] or not all(acceptance["checks"].values()):
        raise RuntimeError("Public evaluation did not pass")
    assert settings.speaker_verification
    lab.idle()
    with tempfile.TemporaryDirectory(dir=lab.OUT) as temp, ExitStack() as stack:
        root = Path(temp)
        stack.enter_context(patch.object(verification,"save_analysis",lambda *_:None))
        for module in [lab,score]:
            stack.enter_context(patch.object(module,"OUT",root))
        stack.enter_context(patch.object(lab,"root",lambda _:root))
        previous = None
        for i,job in enumerate(jobs):
            directory, result, people = read(job)
            wav = directory/"playback.wav"
            wet = directory/"enhanced.wav"
            assert sf.info(wav).duration>=300
            name = f"recording{i}"
            dest = root/(name+".wav")
            dest.symlink_to(wav.resolve())
            env = dict(os.environ,PYTHONPATH=str(Path("tmp/splab3/extra").resolve())+os.pathsep+os.getcwd())
            code = """from scripts.speaker_round3 import neural
from audio_intel.gpu import gpu_lease
from pathlib import Path
import sys
neural.ROOT=Path(sys.argv[1])
neural.check=lambda:None
with gpu_lease():
    neural.run([sys.argv[2]])"""
            if not (root/"model").exists():
                (root/"model").symlink_to(Path("tmp/splab3/model").resolve())
            if previous and filecmp.cmp(wav,previous[0],shallow=False):
                (root/(name+".frames.npy")).symlink_to(previous[1])
            else:
                subprocess.run([sys.executable,"-Bu","-c",code,str(root),str(dest)],env=env,check=True)
                previous = wav, root/(name+".frames.npy")
            base = [[w["start"],w["end"],w["text"]] for s in result["segments"] for w in s["words"]]
            if not base:
                # The historical non-aligned request contains segment boundaries only.
                # Derive new word anchors without re-transcribing or updating any segment.
                from scripts.speaker_round8.decode import decode
                chunks = [dict(start=s["start"],end=s["end"],text=s["text"],language=result["language"],
                               file=str(wet if wet.exists() else wav)) for s in result["segments"]]
                aligned = decode(chunks,"align",8)
                assert [r["text"] for r in aligned] == [s["text"] for s in result["segments"]]
                base = [[w["start"],w["end"],w["text"]] for s in aligned for w in s["words"]]
            assert base
            with patch.object(lab,"original",lambda _:base):
                lab.decode([name],"AD","short")
            words = short(name,base)
            diff = Counter(map(tuple,words))-Counter(map(tuple,base))
            p = uniform_filter1d(np.load(root/(name+".frames.npy")).astype("f"),11,axis=0)
            new = [[a/100,b/100,k] for a,b,k in runs(np.where(p.max(1)>.35,p.argmax(1),-1))]
            with features.store(wav) as audio:
                vad = pipeline.run_vad(audio,16000)
                if wet.exists():
                    vad = merge_regions(vad,enhanced_speech_regions(wet))
                else:
                    wet = None
                native = verification.verify
                state = {}
                def review(model, people, source, turns, enhanced, excluded):
                    matches,status = native(model,people,source,turns,enhanced,excluded)
                    second, review_status = native(model,people,source,new,enhanced,excluded)
                    if not status["indexed_samples"]:
                        raise RuntimeError("No templates were actually indexed")
                    def reasons(detail):
                        return dict(Counter(row["reason"] for row in detail["decisions"].values()))
                    state.update(indexed=status["indexed_samples"],skipped=status["skipped_samples"],
                                 baseline_reasons=reasons(status),review_reasons=reasons(review_status))
                    def ids(items):
                        return {int(k.rsplit("_",1)[1]):v["person_id"] for k,v in items.items()}
                    guarded, accepted = protected(turns,new,ids(matches),ids(second),"conservative")
                    state.update(original=len({i for a,b,i in turns}),reviewed=len({i for a,b,i in guarded}),
                                 before=len(matches),after=len(accepted))
                    return matches,status
                with patch.object(verification,"verify",review):
                    pipeline.diarize(audio,vad,None,16,people,True,wet)
                assert state
            print(job,state,len(base),sum(len(lab.norm(t))*num for (_,_,t),num in diff.items()))



if __name__=="__main__":
    run(sys.argv[1:])
