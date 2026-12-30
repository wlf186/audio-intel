"""Score decoder steps without retaining vocabulary-sized tensors."""
from contextlib import contextmanager
from unittest.mock import patch


@contextmanager
def confidence():
    import torch
    from qwen_asr import Qwen3ASRModel
    load=Qwen3ASRModel.from_pretrained
    values=[]

    def wrapper(*args,**kwargs):
        obj=load(*args,**kwargs)
        generate=obj.model.generate

        def score(*args,**kwargs):
            scores=[]

            def track(input_ids, logits):
                scores.append(logits.float().log_softmax(-1).amax(-1))
                return logits

            output=generate(*args,**kwargs,logits_processor=[track])
            lengths=output.sequences[:, -len(scores):]
            keep=(lengths!=151645)&(lengths!=151643)
            keep[:,:3]=False
            logp=torch.stack(scores,dim=1)
            mean=(logp.masked_fill(~keep,0).sum(1)/keep.sum(1).clamp_min(1))
            values.extend(mean.exp().masked_fill(~keep.any(1),0).tolist())
            return output
        obj.model.generate=score
        return obj

    with patch.object(Qwen3ASRModel,"from_pretrained",side_effect=wrapper):
        yield values
