"""Batched offline stage replay. Reference intervals are only used in oracle mode."""
import sys
import time
import soundfile as sf
from audio_intel.config import settings
from audio_intel.gpu import gpu_lease
from audio_intel.model_registry import asr_aligner_model, resolve_asr_model
from asr import stage,pipeline
from .data import D,R,SR,load,c,np,samples,idle


def ranges(root,n):
    with np.load(root/(n+".npz")) as z:
        regions = [dict(start=float(a),end=float(b)) for a,b in z["vad"]]
        path = root/(n+(".enh.wav" if z["applied"] else ".wav"))
    return path,[(w["start"],w["end"]) for w in pipeline.combine_vad(regions,sf.info(path).duration)]


def decode(items,op,batch):
    model = resolve_asr_model("qwen3-asr-1.7b") if op=="transcribe" else asr_aligner_model()
    def read(rows):
        out = []
        for z in rows:
            with sf.SoundFile(z["file"]) as f:
                f.seek(int(z["start"]*SR))
                x = f.read(int(z["end"]*SR)-f.tell(),dtype="float32")
            if z.get("mode","").startswith("gapnoise"):
                from .filter import suppress
                x=suppress(z["name"])[int(z["start"]*SR):int(z["end"]*SR)]
            if z.get("hp"):
                from scipy.signal import butter,sosfilt
                x=sosfilt(butter(2,180,fs=SR,btype="highpass",output="sos"),x).astype("f")
                x=np.clip(x*min(16,.06/(x.std()+1e-7)),-.98,.98)
            if z.get("boost"):
                x = np.clip(x*min(25,.06/(x.std()+1e-7)),-.98,.98)
            out.append((x,SR))
        return out
    idle()
    with gpu_lease():
        return getattr(stage,op).__wrapped__(dict(chunks=items,batch_size=batch,
            model_path=str(settings.models_dir/model["name"])),read)["chunks"]


def run(phase,mode):
    real = mode=="real"
    names = load(D/"split.json")[phase]["real"] if real else [n for n,*_ in samples(phase)]
    pending = []
    root = R if real else D
    for n in names:
        if (root/(n+".words.json")).exists() and real or (D/(n+"."+mode)).exists():
            continue
        path,chunks = ranges(root,n)
        if mode=="oracle":
            if "-mix0-" not in n:
                continue
            path = root/(n+".wav")
            chunks = [(a-.12,b+.12) for a,b,*_ in load(root/(n+".ref"))]
        if mode.startswith("gap"):
            if mode.startswith("gapch") and "-mix0-" not in n:
                continue
            from .gaps import candidates
            chunks = candidates(n,mode)
            if mode not in ("gapwet","gapwide","gapwidehp","gapedgewet") and not mode.startswith("gapchw"):
                path=root/(n+".wav")
        if not chunks:
            c.save(D/(n+"."+mode),[])
        pending.extend(dict(file=str(path),start=a,end=b,name=n,hp=mode=="gapwidehp",boost=mode in ("oracle","gapgain","gapedge")) for a,b in chunks)
    if not pending:
        return
    print(mode,len(pending),flush=True)
    start = time.monotonic()
    results = decode(pending,"transcribe",12 if mode=="real" else 8)
    print("transcribed",len(results),time.monotonic()-start,flush=True)
    if mode!="oracle":
        results = decode(results,"align",8)
    for n in set(u["name"] for u in results):
        c.save(D/(n+"."+mode),[u for u in results if u["name"]==n])
    print("done",mode,time.monotonic()-start,flush=True)


if __name__=="__main__":
    run(*sys.argv[1:])
