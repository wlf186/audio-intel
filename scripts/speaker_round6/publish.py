"""Render aggregate results without exporting enrollment or private job details."""
import json
from pathlib import Path
import sys

from .report import D

LABELS = {'V':'生产 V2','A':'A 质量选片','B':'B 双轨分人','C':'C 第二模型','D':'D 二次检测',
          'E':'E 轻度降噪','hp':'高通与增益','gain':'仅增益','ACE':'A + C + E','oracle':'已知人物边界'}
SCENES = {'clean':'清晰参照','quiet':'整体调低 24 dB','mixed':'远近混合','mixed_aac':'远近混合 · AAC',
          'mixed5':'远处 +5 dB','mixed0':'远处 0 dB','all5':'全员 +5 dB','all0':'全员 0 dB',
          'allQuiet':'全员 0 dB 再降 12 dB','allNeg5':'全员 −5 dB'}
STYLE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>弱人声与会议噪声 · 配对实验</title><style>
body{background:#f4f5f2;font:16px/1.65 system-ui;color:#183133;max-width:1024px;margin:4vh auto;padding:0 15px 10vh}
h1{font-size:clamp(25px,4vw,40px);line-height:1.3}h2{margin-top:38px;font-size:22px}small{font-weight:bold;letter-spacing:.1em;color:#3a6964}
p{max-width:850px}section{overflow:auto;border-radius:10px}table{border-collapse:collapse;width:100%;background:white;font-variant-numeric:tabular-nums;white-space:nowrap}
td,th{text-align:right;border-bottom:1px solid #e6ecea;padding:8px 11px}th{background:#1d4848;color:#fff;font-weight:500}td:first-child,th:first-child{text-align:left}tr:hover{background:#e1f2ed}
b{color:#a34519}i{height:9px;display:inline-block;background:#ad5024;border-radius:3px}
@media print{section{overflow:visible}table{font-size:11px}td,th{padding:4px}}
</style><small>ASR　/　06　　离线配对回归</small>"""


def table(headers,rows):
    return '<section><table><thead><tr>'+''.join('<th>'+h+'</th>' for h in headers.split())+'</tr></thead><tbody>'+''.join(
        '<tr>'+''.join('<td>'+str(v)+'</td>' for v in row)+'</tr>' for row in rows)+'</tbody></table></section>'


def read(name):
    return json.loads((D/name).read_text())


def scores(data):
    rows = []
    for k,desc in LABELS.items():
        if k not in data:
            continue
        n,der,miss,false,rare,ok,known,err,fa,unknown,wrong = data[k]
        rows.append([desc,der,miss,false,rare,f'{ok}/{known}',err,f'{fa}/{unknown}',wrong])
    return table('方案 DER% 漏检秒 误报秒 少发言找回 正确/登记 错名 未知误认 错名秒',rows)


def final(dest):
    sim = read('simulation.json')
    pub = read('public.json')
    rooms = read('rooms.json')
    private = read('private-summary.json')
    pairs = read('pairs.json')
    bands = read('bands.json')
    local = [read(f'{i}.local') for i in range(6)]
    ablation = {}
    for mode in ['mixed0','mixed5','all0','noise']:
        ablation[mode] = {k:[round(sum(t)/100,2) for t in zip(*(x[mode][k] for x in local))]
                          for k in ['V','gain','hp']}
    texts = [STYLE,'<h1>近处有人说话时，远处的人更容易漏掉</h1>',
             '<p>保留生产 CAM++ V2。额外增益只用于分人分支的语音检测，不改变文字识别的输入。二次检测改善部分弱声片段的覆盖，但没有可靠提升实名识别。所有结果均为离线实验。</p>',
             '<h2>01　同一句话，不同收音条件</h2>',
             '<p>48 位虚拟人物组成 6 场八人对话，每场重混 10 次。每组 7 位已登记，1 位未登记。远近混合仅统计较远的 4 人，其他场景统计全员。漏检率按单人发言时长计算，分对率按每场最优一对一分组映射计算，二者分母相同。姓名按人次计。</p>']
    rows = []
    for k,name in SCENES.items():
        v,d = (sim['all']['curve'][k][arm] for arm in ['V','D'])
        rows.append([name,f"<i style='width:{v['missed']*2}px'></i> {v['missed']}",d['missed'],v['accuracy'],d['accuracy'],
                     f"{v['correct']}/{v['known']}",f"{d['correct']}/{d['known']}"])
    texts.append(table('条件 V2漏检% D漏检% V2分对% D分对% V2命名 D命名',rows))
    texts.append('<p>“清晰”仍包含房间反射。弱声 0 dB 指该说话人的有效发言与全场底噪的目标能量相等，实际每句话的信噪比有波动。调低整段音量同时调低噪声，信噪比保持不变。短句标注按语句首尾计算，含句内停顿。</p>')
    texts.append('<h2>02　只换底噪的频谱</h2><p>用 AISHELL-4 公开会议中人工标注与检测均无讲话的间隙估计频谱，再合成底噪和碰撞声。对同一段人声固定时间、总噪声电平和随机种子，仅替换噪声滤波器。以下每个条件覆盖全部 6 组人物，每个任务的实名库保持不变。</p>')
    rows = []
    for mode in ['mixed5','mixed0','all0']:
        for label,t in sorted(rooms.items()):
            b,d = t[mode]['V'],t[mode]['D']
            rows.append([SCENES[mode],label,b['miss'],d['miss'],b['right_time'],b['false_s'],f"{b['named']}/{b['known']}"])
    texts.append(table('条件 频谱 V2漏检% D漏检% V2分对% V2全场误报秒 V2命名',rows))
    texts.append('<p>两种底噪均为 −44 dBFS。实测 250–4000 Hz 内的噪声，R001S 为 '
                 +str(bands[0][2])+' dBFS，R002S 为 '+str(bands[1][2])+' dBFS。房间代号仅标识所用频谱，不能用于判断真实房间的录音质量。</p>')
    texts.append('<p>共 18 次额外互换，只用于诊断。漏检很少也可能是噪声被当作讲话，需要结合误报和分对率。四段各 60 秒的无语音对照中，V2 与 D 检出的语音时长分别为 '+str([round(sum(x[i] for x in read('negative.json').values()),2) for i in range(2)])+' 秒。</p>')
    texts.append('<h3>只测语音检测，增加局部增益和高通</h3><p>每场所有人合计，分母包括重叠时段且每个时刻只算一次。数据为漏检秒数 / 非讲话误报秒数，不能直接与上表的远处人群百分比相减。纯噪声行覆盖 6 分钟。</p>')
    texts.append(table('条件 基线 局部增益 100Hz高通与局部增益',[[SCENES.get(m,'纯噪声')]+[f'{a[0]} / {a[1]}' for a in data.values()] for m,data in ablation.items()]))
    texts.append('<h2>03　模拟会议与真人回归</h2><p>DER 为分人错误率，包含漏检、误报和人物混淆。整场等权，不计重叠。未知误认涵盖原先未登记和逐人移除模板。错名秒数包含被分到他人姓名下的部分发言。重复脚本不具备独立性。</p>')
    texts.append('<p>A 从最多 36 个片段分时段挑选 12 个。B 用增强音复查最多 10% 的模糊窗口。C 对低分且多片段投票一致的组使用 ERes2NetV2。D 将原声放大 8 倍后补充语音检测，保留原有区间。E 以 25% 混入音量对齐的增强轨。已知人物边界只作诊断，切片变短后仍可能无法通过核验。</p>')
    texts.append('<h3>60 个模拟条件</h3>'+scores(sim['all']['stats']))
    for k,label in [('zh','中文实录 · 61 场'),('big','其中六人以上 · 38 场'),('en','英文实录 · 48 场'),('stress','既有混合录音 · 22 场')]:
        texts.append('<h3>'+label+'</h3>'+scores({a:r['stats'] for a,r in pub[k].items()}))
        d = pub[k]['D']
        texts.append(f"<p>D 相对 V2 的差值，按会议配对重采样 2,000 次。DER 95% 区间为 {d['delta_der']} 个百分点，命名召回为 {d['delta_recall']} 个百分点。既有数据用于回归，人员及房间可能复用。</p>")
    texts.append('<h2>04　跨设备身份核验</h2><p>32 位公开真人，登记、查询分设备且不重复语句。模拟相对于原始录音能量为 0 dB 的附加噪声。只检验候选排序及直接拒识，不经过分人，未使用增强音投票。</p>')
    texts.append(table('环境 首选正确 正确接受 错误接受 撤销本人后误认',[[label,pairs[k]['top1'],pairs[k]['correct'],pairs[k]['wrong'],pairs[k]['unknown']] for k,label in [('clean','原始'),('clean_noisy','仅查询加噪'),('noisy_clean','仅登记加噪'),('same','同背景'),('changed','不同背景')]]))
    texts.append('<h2>05　原录音与端到端成本</h2><p>两项历史任务来自同一录音。按原候选范围和现有声纹库回放五次，统计原始分组及自动命名组数。没有时间标注，不能据此认定姓名正确。</p>')
    texts.append(table('方案 分组数 最低时间一致率% HW命名 HW+CGY命名',[[LABELS[k],r['groups'],r['agreement'],*r['matches']] for k,r in private.items()]))
    timings = {}
    rows = []
    for mode in ['mixed','all0']:
        records = [read(f'{mode}.{j}.timing') for j in range(4)]
        timings[mode] = records
        for arm in 'VD':
            runs = [r for r in records if r['arm']==arm]
            rows.append([SCENES[mode],LABELS[arm],*[round(r['elapsed'],2) for r in runs],
                         round(sum(r['bytes_written'] for r in runs)/2**21,2),
                         max(r['child_kib'] for r in runs)//1024,
                         '一致' if len({r['sha'] for r in records})==1 else '有差异'])
    texts.append(table('场景 方案 第一次秒 第二次秒 均写入MiB 子进程峰值MiB 文字',rows))
    if (D/'mixed.warm.json').exists():
        warm = read('mixed.warm.json')
        timings['warm_repeat'] = warm
        assert warm['sha']==timings['mixed'][0]['sha']
        texts.append(f"<p>近远混合首轮明显较慢，保留原始记录并额外复测一次 V2，耗时 {warm['elapsed']:.2f} 秒。比较常规耗时请结合后续轮次，避免误判冷启动差异。</p>")
    texts.append('<p>Qwen3-ASR 1.7B，GPU，V2 → D → D → V2。Linux 进程写入计数含已回收子进程，不等同于 SSD 闪存实写或寿命消耗。内存是子进程峰值高水位，不是进程树并发总和。短片段文字一致仅说明输出相同，不能证明文字正确。</p>')
    texts.append('<p>数据来源：AISHELL-4、AliMeeting、NOTSOFAR、3D-Speaker 以及本地合成语音。仅导出聚合统计。用户录音和声纹未用于声音合成或参数选择。</p></html>')
    (dest/'report.html').write_text(''.join(texts),encoding='utf8')
    (dest/'results.json').write_text(json.dumps(dict(stats_columns=['meetings','DER_pct','miss_s','false_s','rare_found','correct','known','wrong_names','unknown_accepted','unknown_trials','wrong_seconds'],
                 target_columns=['single_frames','miss_frames','correct_frames','known','named_correctly'],
                 band_columns=['below_250_pct','band_250_4000_pct','band_250_4000_dbfs'],
                 simulation=sim,public=pub,rooms=rooms,bands=bands,local_vad_seconds=ablation,private_summary=private,pairs=pairs,timing=timings),
                                               ensure_ascii=False,indent=2),encoding='utf8')


if __name__=='__main__':
    final(Path(sys.argv[1]))
