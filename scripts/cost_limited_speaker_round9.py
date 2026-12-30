"""Paired cost with all extra time scales, context and anonymous checks included."""
from contextlib import ExitStack
from unittest.mock import patch
import sys

from scripts.benchmark_round9 import measure
from scripts.benchmark_speaker9_hot import run
from scripts.speaker_recovery.followup import examples
from scripts.speaker_recovery.guard import trigger
from scripts.speaker_round8.data import samples
from scripts.speaker_round9 import OUT, idle, save, load


def review(n, folder, state, w):
    from scripts.limited_speaker_round9 import context, voice, multi, limited, lab
    if not lab.load(folder / (n + ".denseA")):
        return w
    from scripts.round9_compare import extend
    from scripts.bridge_speaker_round9 import supplement
    with ExitStack() as scope:
        for module in (context, voice, multi):
            scope.enter_context(patch.object(module,"OUT",folder))
        for module in (context,voice):
            scope.enter_context(patch.object(module,"names",lambda _:[n]))
        scope.enter_context(patch.object(voice,"D",folder))
        scope.enter_context(patch.object(voice,"attribution",lambda _:(state["turns"],state["bound"])))
        context.continuous.cache_clear()
        from scripts.round9_local import filtered
        from scripts.speaker_round8.decode import settings, resolve_asr_model, asr_aligner_model, gpu_lease
        items = [dict(name=n,start=q["start"],end=q["end"],mode="K")
                 for q in lab.load(folder/(n+".denseA"))]
        waves = [(filtered(n,q["start"],q["end"],"K"),lab.SR) for q in items]
        for op,m in [("transcribe",resolve_asr_model("qwen3-asr-1.7b")),("align",asr_aligner_model())]:
            with gpu_lease():
                items = state["request"](op,dict(model_path=str(settings.models_dir/m["name"]),
                                         chunks=items,batch_size=12),waves)["chunks"]
        save(folder/(n+".denseK"),items)
        context.run("live",["agc_22_hybrid"])
        seq=extend(n,supplement(n,lambda _:w),"agc_22_hybrid")
        scope.enter_context(patch.object(voice,"words",lambda _:seq))
        voice.vectorize("live")
        inputs=voice.matrices(n)
        state["final"]=limited(inputs,multi.assign(n,inputs))
        return seq


def main(kind):
    from scripts.limited_speaker_round9 import seal
    seal()
    example = next(examples())[:2] if kind=="short" else next(
        (n,src) for n,src,*_ in samples("dev",["mix0"]) if trigger(n))
    paths=[OUT/f"full-{kind}.{i}.cost" for i in range(4)]
    for dest,arm in zip(paths,"VNNV"):
        if not dest.exists():
            idle()
            r=measure("short","V",example) if arm=="V" else dict(run(True,example,review),arm="N")
            print(r)
            save(dest,r)
    rows=[load(f) for f in paths]
    assert len({r["sha"] for r in rows})==1
    assert rows[1]["supplement_hash"]==rows[2]["supplement_hash"]
    print(kind,[r["elapsed"] for r in rows])


if __name__=="__main__":
    main(sys.argv[1])
