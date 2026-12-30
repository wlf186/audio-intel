"""Generate only fictional characters. One prompt per speaker, independent enrollment."""
from pathlib import Path
import random
import time
import gc

import numpy as np
import soundfile as sf
import torch
from scipy.signal import resample_poly

from audio_intel.gpu import gpu_lease
from audio_intel.model_registry import resolve_tts_model
from tts import clone, pipeline

ROOT = Path('tmp/splab')
REF = '上周五傍晚，我和几个朋友沿着湖边走了一圈，后来在附近的小店里吃了晚饭。'
ENROLL = '清晨我打开窗户，看见山上的积雪还没有融化。远处的车站已经有不少乘客在排队。今天下午我们准备到图书馆还书，顺便去市场买一些苹果和蔬菜，回家给孩子们做点心。'
TOPICS = '报价 运输 仓库 装修 质量 设备 售后 系统 测试 设计 用户反馈 订单 合同 采购 计划 排期 演示 培训 审批 验收'.split()
LINES = ['关于{}的问题，我们上次开会已经讨论过了，这里还有两个细节需要确认。',
         '我觉得可以先看看{}那边的情况，等明天有消息了我再通知大家。',
         '刚才听到大家提到{}，我想补充一下，我们还得考虑其他部门的意见。',
         '现在{}进展怎么样，之前遇到的困难解决了吗？',
         '好的，那{}就按刚才说的来。', '等一下，我记得{}是下周才开始的吧？',
         '如果{}不能及时完成，我们得想想有没有其他办法可以替代。',
         '我这边看到的数字有点不一样，能不能把{}的表格再打开看一下？',
         '目前{}已经安排好了，具体时间稍后发在群里，大家有问题可以直接联系我。']


def generate(model, i, j, text, prompt=None):
    path = ROOT / f'v{i}_{j}.wav'
    if path.exists():
        return path
    mode = 'voice_design' if prompt is None else 'voiceprint'
    style = ('青年', '中年', '老年')[i // 2 % 3] + '男女'[i % 2] + '性，'
    style += ('低沉浑厚', '清亮明快', '沙哑缓慢', '温和细腻')[i // 6 % 4]
    style += ('，标准普通话', '，略带南方口音')[i // 24]
    torch.manual_seed(8650 + 1000*i + j)
    waves, rate = pipeline._generate_tts_batch(model, dict(voice_mode=mode, instruct=style,
                                                         language='Chinese'), [text], prompt)
    x = resample_poly(waves[0], 16000, rate)
    assert np.isfinite(x).all() and len(x) >= 3200
    tmp = path.with_suffix('.part.wav')
    sf.write(tmp, x, 16000)
    tmp.replace(path)
    print(path.name, round(len(x)/16000, 1), flush=True)
    return path


def main():
    ROOT.mkdir(exist_ok=True, parents=True)
    order = [i + offset for i in range(24) for offset in (0, 24)]
    with gpu_lease():
        if not all((ROOT / f'v{i}_0.wav').exists() for i in order):
            model = pipeline.load_model(resolve_tts_model('qwen3-tts-1.7b'), 'voice_design', 'gpu')
            for i in order:
                generate(model, i, 0, REF)
            del model
            gc.collect()
            torch.cuda.empty_cache()
        model = pipeline.load_model(resolve_tts_model('qwen3-tts-0.6b'), 'voiceprint', 'gpu')
        prompts = {}
        for j in range(1, 100):
            for base in range(0, len(order) if j <= 6 else 16, 8):
                ids = order[base:base+8]
                if all((ROOT/f'v{i}_{j}.wav').exists() for i in ids):
                    continue
                if time.time() - float((ROOT/'start').read_text()) > 6100:
                    raise TimeoutError('voice budget reached')
                texts = []
                for i in ids:
                    if i not in prompts:
                        prompts[i] = clone.create_prompt(model, dict(reference_audio_path=str(ROOT/f'v{i}_0.wav'),
                                                                     reference_text=REF))[0]
                    rng = random.Random(1000*i+j)
                    text = ENROLL if j == 1 else rng.choice(LINES).format(rng.choice(TOPICS))
                    texts.append('嗯，对。' if j == 3 else text)
                torch.manual_seed(2731+j*100+base)
                waves, rate = pipeline._generate_tts_batch(model, dict(voice_mode='voiceprint', language='Chinese'),
                                                           texts, [prompts[i] for i in ids])
                for i, wave, text in zip(ids, waves, texts, strict=True):
                    path = ROOT/f'v{i}_{j}.wav'
                    if path.exists():
                        continue
                    x = resample_poly(wave, 16000, rate)
                    if not np.isfinite(x).all() or len(x) < 3200 or len(x) > 16000*(32 if j == 1 else 16):
                        generate(model, i, j, text, [prompts[i]])
                        continue
                    tmp = path.with_suffix('.part.wav')
                    sf.write(tmp, x, 16000)
                    tmp.replace(path)
                    print(path.name, round(len(x)/16000, 1), flush=True)


if __name__ == '__main__':
    main()
