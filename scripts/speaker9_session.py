"""Private Linux benchmark. A local one-job child retains Qwen until correction ends."""
from contextlib import ExitStack,contextmanager
from unittest.mock import patch
import multiprocessing


def _child(conn):
    import torch
    from asr import stage
    from qwen_asr import Qwen3ASRModel,Qwen3ForcedAligner
    def once(load):
        obj=None
        spec=None
        def reuse(path,**kw):
            nonlocal obj,spec
            key=(path,{k:v for k,v in kw.items() if k!="max_inference_batch_size"})
            if obj is None:
                obj=load(path,**kw)
                spec=key
            if spec!=key:
                raise ValueError("Unexpected model or precision change")
            if "max_inference_batch_size" in kw:
                obj.max_inference_batch_size=kw["max_inference_batch_size"]
            return obj
        return reuse
    with ExitStack() as stack:
        for cls in (Qwen3ASRModel,Qwen3ForcedAligner):
            loader=once(cls.from_pretrained)
            stack.enter_context(patch.object(cls,"from_pretrained",side_effect=loader))
        while True:
            task=conn.recv()
            if task is None:
                break
            op,payload,waveforms=task
            method={"transcribe":stage.transcribe,"align":stage.align}[op]
            if waveforms is None:
                data=method(payload)
            else:
                lookup={id(z):i for i,z in enumerate(payload["chunks"])}
                data=method.__wrapped__(payload,lambda items:[waveforms[lookup[id(z)]] for z in items])
            conn.send((data,torch.cuda.max_memory_allocated()))


@contextmanager
def session(state):
    from asr import stage
    ctx=multiprocessing.get_context("spawn")
    parent,child=ctx.Pipe()
    proc=ctx.Process(target=_child,args=(child,))
    proc.start()
    child.close()

    def request(op,payload,waves=None):
        parent.send((op,payload,waves))
        if not parent.poll(180):
            raise TimeoutError("ASR lab session timeout")
        data,peak=parent.recv()
        state["peak"]=max(peak,state.get("peak",0))
        return data

    def callback(op):
        def invoke(payload,reader):
            return request(op,payload,reader(payload["chunks"]))
        return invoke

    try:
        with patch.object(stage.transcribe,"__wrapped__",callback("transcribe")),patch.object(
            stage.align,"__wrapped__",callback("align")):
            yield request
    finally:
        try:
            if proc.is_alive():
                parent.send(None)
        finally:
            parent.close()
            proc.join(15)
            if proc.is_alive():
                proc.kill()
                proc.join()
