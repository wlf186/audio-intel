"""Offline aggregate-only report. Kept separate from the frozen experiment."""
import json
from pathlib import Path
from html import escape
from statistics import mean

ROOT = Path('tmp/splab')
SPLITS = {'validation': '虚拟人物留出验证', 'mandarin': 'AliMeeting 中文远场', 'cross_session': 'ICSI 跨会议'}
LABELS = ['V1', 'V2', '候选']
SCENES = ['安静', '连续噪音', '敲击', '混响', '远场', '带宽限制']


def load(name):
    return json.loads((ROOT/name).read_text(encoding='utf8'))


def pct(value):
    return '未定义' if value is None else f'{value:.1%}'


def interval(row, metric):
    limits = row.get(metric+'_interval')
    return pct(row[metric]) + (f'<small>{pct(limits[0])} – {pct(limits[1])}</small>' if limits else '')


def gates(report):
    failed = []
    for key, title in SPLITS.items():
        first, second, candidate = report[key]
        checks = {'分人错误率相对下降不足 15%': candidate['der'] > .85*min(first['der'], second['der']),
                  '平均人数误差超过 1': candidate['count_error'] > 1,
                  '命名精确率不足 98% 或未定义': (candidate['precision'] or 0) < .98,
                  '未知人员误接受率超过 1% 或未定义': candidate['far'] is None or candidate['far'] > .01,
                  '召回率未超过 V2': (candidate['recall'] or 0) <= (second['recall'] or 0)}
        if key == 'validation':
            checks['安静召回率下降超过 5 个百分点'] = (candidate['clean_recall'] or 0) < first['clean_recall']-.05
        failed.extend(f'{title} · {msg}' for msg, bad in checks.items() if bad)
    if report['stability'][2]['agreement'] < .99:
        failed.append('重复一致率低于 99%')
    return failed


def table(headers, rows):
    return ('<div><table><thead><tr>'+''.join(f'<th>{x}</th>' for x in headers)+'</tr></thead><tbody>'+
            ''.join('<tr>'+''.join(f'<td>{x}</td>' for x in row)+'</tr>' for row in rows)+'</tbody></table></div>')


def render():
    report = load('report.json')
    freeze = load('frozen.json')
    failures = gates(report)
    body = ['''<!doctype html><html lang="zh-CN"><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>说话人识别实验</title><style>
body{font:16px/1.65 system-ui,sans-serif;color:#163644;background:#f6fafb;margin:3vw auto;padding:16px;max-width:1080px}
h1{font-size:2rem}h2{margin-top:2em}div{overflow:auto}table{border-collapse:collapse;background:white;width:100%}
th,td{white-space:nowrap;text-align:right;border-bottom:1px solid #dae7eb;padding:10px}
th:first-child,td:first-child{text-align:left}th{color:#fff;background:#164763}small{display:block;color:#566a78}
b{color:#0d6b69}code{overflow-wrap:anywhere}a{color:#165777}meter{accent-color:teal;width:70px;margin-right:8px}
</style><main><h1>说话人识别实验</h1>''']
    if (ROOT/'noise.json').exists():
        body.append('<h2>同一人换背景后还能排第一吗</h2>')
        body.append('<p>24 位开发人物，每人两条相同内容的探测音频，仅改变噪声频谱。每种背景各登记 12 人，取 5 秒原声，直接按 CAM++ 余弦相似度排序，不做拒识。分差为同背景减异背景的平均余弦值。</p>')
        body.append(table(['信噪比','同背景排对','换背景排对','换背景后错选同环境者','本人分差','他人分差'],
                          [[f"{v['snr']} dB", v['matched_correct'], v['changed_correct'],
                            v['wrong_same_room'], f"{v['target_delta']:+.3f}", f"{v['impostor_delta']:+.3f}"]
                           for v in load('noise.json')]))
    body.append('<h2>冻结方案与对照结果</h2>')
    body.append('<b>'+('未通过试用门槛' if failures else '离线指标达标，仍需完整性能验证')+'</b>')
    body.append('<p>聚类方案与参数　'+escape(str(freeze['method']))+'<br>匹配阈值、分差、支持率、最少片段、音轨和聚合方式　'+
                escape(str(freeze['config']))+'</p><code>'+freeze['digest']+'</code>')
    body.append('<p>DER 越低越好。小字为按会议重采样 500 次的 95% 区间。重复使用相同人物与对话会降低有效样本量，区间只反映本次会议集合的波动。</p>')
    for key, title in SPLITS.items():
        group = report[key]
        body.append(f'<h2>{title} · {len(group[0]["meetings"])} 场</h2>')
        body.append(table(['版本','分人 DER','含重叠 DER','人数绝对误差','命名精确率','召回率','误接受率'],
                          [[label, interval(s,'der'),pct(s['full_der']),round(s['count_error'],2),
                            interval(s,'precision'),interval(s,'recall'),interval(s,'far')] for label,s in zip(LABELS,group)]))
        body.append(table(['版本','正确 / 已命名','已登记','误接受 / 未登记','按时长精确率','误命名秒数','聚类秒/场'],
                          [[label, f"{s['correct']} / {s['accepted']}",s['known'],f"{s['fa']} / {s['unknown']}",
                            pct(s['time_precision']),round(s['wrong_seconds'],1),round(s['elapsed'],2)]
                           for label,s in zip(LABELS,group)]))
        body.append('<details><summary>各场人数变化 · 初始聚类 → 复核 → 平滑 → 命名合并</summary>')
        body.append(table(['会议', '标注人数']+LABELS,[[items[0]['name'],items[0]['speakers']]+
                       [f"{m['initial']} → {m['refined']} → {m['predicted']} → {m['scores'][0]['final_count']}" for m in items]
                       for items in zip(*(s['meetings'] for s in group))])+'</details>')
        body.append(table(['版本','混入其他人的秒数/场','同一人被拆散的秒数/场','按时长召回率'],
                          [[label,round(s['merge_loss'],1),round(s['split_loss'],1),pct(s['time_recall'])]
                           for label,s in zip(LABELS,group)]))
    if (ROOT/'audit.json').exists():
        audit = load('audit.json')
        fields = ['empty', 'short', 'score', 'gap', 'support', 'coherence', 'passed_local']
        body.append('<h2>真人分组在哪一步被拒绝</h2>')
        body.append('<p>仅统计有可用窗口的分组，每组只记录首个未通过条件。最后一列为同名冲突检查前的数量。</p>')
        body.append(table(['数据集','无模板','片段不足','相似度不足','分差不足','投票不足','组内不一致','通过初判'],
                          [[SPLITS[key]]+[counts.get(field, 0) for field in fields]
                           for key, counts in audit.items()]))
    body.append('<h2>八人会议中，人数在哪一步减少</h2>')
    rows = []
    for label, group in zip(LABELS, report['validation']):
        meetings = [m for m in group['meetings'] if m['speakers'] == 8]
        counts = [m['scores'][0]['final_count'] for m in meetings]
        rows.append([label, len(meetings), round(mean(m['predicted'] for m in meetings), 2),
                     round(mean(counts), 2), sum(c <= 3 for c in counts),
                     sum(c < m['predicted'] for c, m in zip(counts, meetings))])
    body.append(table(['版本','场数','平均分出人数','同名合并后均值','仅剩三人或更少','同名合并减员场次'], rows))
    body.append('<p>人数含未命名的 Speaker 编号。多组同名可能来自同一个人被拆开，也可能来自不同人被叫成同一个名字。</p>')
    body.append('<h2>不同环境下的分人错误率</h2>')
    rows = []
    for i, scene in enumerate(SCENES):
        cells = [scene]
        for group in report['validation']:
            val = mean(row['der'] for row in group['meetings'] if int(row['name'][-2:])%6 == i and row['name']!='val60')
            cells.append(f'<meter value="{val}" min="0" max="1"></meter>'+pct(val))
        rows.append(cells)
    body.append(table(['环境']+LABELS, rows))
    body.append('<h2>同一长会议重复五次</h2>'+table(['版本','人数序列','最低时间一致率'],
                [[label,str(row['counts']),pct(row['agreement'])] for label,row in zip(LABELS,report['stability'])]))
    body.append('<h2>未满足的条件</h2><ul>'+''.join(f'<li>{s}</li>' for s in failures)+'</ul>')
    body.append('''<p>分人使用 10 毫秒帧和最优编号映射，主指标排除重叠发言。身份按实际编号计分，同名合并后归属时间过半算一次正确。误接受按未登记人物在每场会议中是否占据一个命名组过半时间计算，真人另含逐人移除登记的试验。时间精确率和错名秒数单独揭示组内误认。聚类耗时不含特征提取和身份判定。</p>
<p>Yu et al., <a href="https://www.openslr.org/119/">AliMeeting Eval</a>, CC BY-SA 4.0，提取单通道、分离时段。<a href="https://groups.inf.ed.ac.uk/ami/icsi/download/">ICSI Meeting Corpus</a>, CC BY 4.0，按跨场次标注选取语音。仅报告统计结果。</p></main></html>''')
    output = Path('logs/speaker-lab.html')
    output.parent.mkdir(exist_ok=True)
    output.write_text('\n'.join(body), encoding='utf8')
    print(output, failures)


if __name__ == '__main__':
    render()
