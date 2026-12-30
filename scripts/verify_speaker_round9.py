"""ABBA repeat for a second triggered clip. Full digest includes supplemental words."""
from scripts.benchmark_speaker9_hot import run
from scripts.benchmark_round9 import measure
from scripts.speaker_round9 import OUT,save,load,idle
from scripts.speaker_round8.data import samples
from scripts.speaker_recovery.guard import trigger


def repeat():
    example=next((n,src) for n,src,*_ in samples("dev",["mix0"]) if trigger(n))
    for i,k in enumerate("VNNVR"):
        dest=OUT/f"repeat.{i}.cost"
        if dest.exists():
            continue
        idle()
        if k=="N":
            row=dict(run(True,example),arm="N")
        else:
            row=measure("short","V" if k=="V" else "N",example)
        print(i,k,row)
        save(dest,row)
    rows=[load(OUT/f"repeat.{i}.cost") for i in range(5)]
    assert len({r["sha"] for r in rows})==1
    assert len({rows[i]["supplement_hash"] for i in [1,2,4]})==1


if __name__=="__main__":
    repeat()
