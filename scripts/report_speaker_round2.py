"""Standalone, local-only reports. Private results never enter the aggregate report."""

from html import escape
import json
from pathlib import Path
from statistics import mean

ROOT = Path("tmp/splab2")
OUT = Path("logs")
LABELS = ["A · V1", "B · V2", "C · 新分人", "D · 新命名", "E · 两项组合"]
STYLE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>说话人实验 · 第二轮</title>
<style>body{font:16px/1.65 system-ui,sans-serif;background:#f4f7fb;color:#182f44;margin:auto;max-width:1120px;padding:24px}
h1{letter-spacing:-.03em}h2{margin-top:2em}section{overflow:auto}table{border-collapse:collapse;background:white;width:100%}
th,td{white-space:nowrap;text-align:right;padding:9px 12px;border-bottom:1px solid #dce5ee}th{background:#16495d;color:white}
td:first-child,th:first-child{text-align:left}summary{cursor:pointer;padding:12px 0}b,a{color:#086a68}code{overflow-wrap:anywhere}
article{background:#e3f2ef;padding:12px 20px;border-left:4px solid #008071}</style><main>"""


def load(name):
    return json.loads((ROOT / name).read_text(encoding="utf8"))


def table(names, rows):
    def line(row, tag):
        return "<tr>" + "".join(f"<{tag}>{escape(str(x))}</{tag}>" for x in row) + "</tr>"

    return (
        "<section><table>" + line(names, "th") + "".join(line(r, "td") for r in rows) + "</table></section>"
    )


def pct(x):
    return f"{x:.2%}" if x is not None else "未定义"


def private():
    doc = load("private.json")
    parts = [
        STYLE,
        "<h1>原录音离线复核 · 仅供本地使用</h1>",
        f"<p>任务 {escape(doc['job'])} · 已选 {doc['selected']} 人 · 可用模板 {doc['usable']} 人。复用词级时间戳，所有姓名均为算法预测。人数包含匿名编号。</p>",
    ]
    parts.append(
        table(
            ["方案", "初始标签数¹", "复核后", "合并复核后", "平滑后", "关联词后", "合并同名后"],
            [[s, *doc["results"][k]["counts"]] for s, k in zip(LABELS, "ABCDE")],
        )
    )
    parts.append(
        "<p>¹ 初始标签数可能包含噪声标签。表中秒数按原有转写片段的边界累计，含停顿。下方各组复核点按发言长度排序，格式为分和秒。</p>"
    )
    if (ROOT / "first_local.json").is_file():
        prior = load("first_local.json")
        if prior["job"] == doc["job"]:
            parts.append("<h2>同一任务两次运行</h2><p>两次均使用当前可用的登记样本。下方详细结果来自最近一次。</p>")
            parts.append(
                table(
                    ["方案", "运行", "显示人数", "自动命名及累计秒数"],
                    [
                        [
                            label,
                            run,
                            data["counts"][-1],
                            " / ".join(
                                f"{name} {seconds:.1f}"
                                for name, seconds in data["duration"].items()
                                if not name.startswith("Speaker ")
                            ) or "全匿名",
                        ]
                        for label, key in zip(LABELS, "ABCDE")
                        for run, data in enumerate((prior["results"][key], doc["results"][key]), 1)
                    ],
                )
            )
    for person in doc.get("excluded", []):
        parts.append(
            f"<p>未进入复核模板库　{escape(person['name'])}　登记秒数 {escape(str(person['seconds']))}</p>"
        )
    parts.append(
        f"<p>D、E 复核下限为校准分 {doc.get('cutoff', '—')}，相似度 0.30，分差 0.055，片段支持率 50%，组内一致性 0.42。校准分不是概率。组间冲突另行拒识。</p>"
    )
    labels = dict(
        accepted="通过",
        low="相似度不足",
        mixed="组内意见不一致",
        conflict="音轨或组间冲突",
        short="可用片段不足",
        close="分差不足",
        inconsistent="样本不一致",
        weak_or_conflicting="未通过复核",
    )

    def clock(t):
        return f"{int(t) // 60:02}:{int(t) % 60:02}"

    for label, key in zip(LABELS, "ABCDE"):
        data = doc["results"][key]
        parts.append(f"<h2>{label}</h2>")
        parts.append(
            table(
                ["显示标签", "转写片段秒数"],
                [[n, round(t, 1)] for n, t in sorted(data["duration"].items(), key=lambda pair: -pair[1])],
            )
        )
        counts = [r["name"] for r in data["groups"] if r["name"]]
        parts.append(
            table(
                ["原分组", "预测", "判断依据", "分人时长", "重复名字", "复核区间"],
                [
                    [
                        r["label"],
                        r["name"] or "未命名",
                        labels.get(r["reason"], r["reason"]),
                        round(r["seconds"], 1),
                        "需复核" if counts.count(r["name"]) > 1 else "",
                        " / ".join(f"{clock(a)}–{clock(b)}" for a, b in r["intervals"]),
                    ]
                    for r in data["groups"]
                ],
            )
        )
        if any(r.get("detail") for r in data["groups"]):
            parts.append(
                table(
                    ["分组", "校准分", "相似度", "分差", "片段支持率", "组内一致性"],
                    [
                        [
                            r["label"],
                            *[
                                round(r["detail"][s], 3)
                                for s in ("score", "similarity", "margin", "support", "coherence")
                            ],
                        ]
                        for r in data["groups"]
                        if r.get("detail")
                    ],
                )
            )
    path = ROOT / "private.html"
    path.touch(mode=0o600, exist_ok=True)
    path.write_text("\n".join(parts) + "</main></html>", encoding="utf8")


def render():
    report = load("report.json")
    seal = load("freeze.json")
    parts = [
        STYLE,
        "<h1>说话人识别 · 第二轮</h1>",
        "<article>冻结命名分支 <b>"
        + escape(seal["policy"]["branch"])
        + "</b>。C 仅改分人，D 仅改命名，E 两项组合。三者均与 V2 配对比较。离线通过后仍需性能及部署验收。</article>",
    ]
    for key, failures in report["failed"].items():
        parts.append("<p><b>" + key + "</b>　" + ("，".join(failures) or "离线质量达标") + "</p>")
    for key, title in [
        ("all", "全部真人盲测"),
        ("mandarin", "中文同会跨通道"),
        ("cross", "英文跨会议"),
        ("large", "六人及以上"),
        ("small", "小于六人"),
        ("sim", "虚拟压力测试"),
        ("clean", "虚拟安静场景"),
    ]:
        group = report["groups"][key]
        parts.append(f"<h2>{title} · {group['A']['n']} 场</h2>")
        parts.append(
            table(
                [
                    "方案",
                    "分人错误率",
                    "人数误差",
                    "正确 / 命名",
                    "已登记",
                    "精确率",
                    "召回率",
                    "误收 / 未知",
                    "错名秒数",
                ],
                [
                    [
                        label,
                        pct(x["der"]),
                        round(x["count_error"], 2),
                        f"{x['correct']} / {x['accepted']}",
                        x["known"],
                        pct(x["precision"]),
                        pct(x["recall"]),
                        f"{x['fa']} / {x['unknown']}",
                        round(x["wrong_seconds"], 1),
                    ]
                    for label, x in zip(LABELS, group.values())
                ],
            )
        )
        parts.append(
            "<details><summary>时长和误合并</summary>"
            + table(
                [
                    "方案",
                    "含重叠错误率",
                    "同名合并后平均人数",
                    "平均混入秒数",
                    "平均拆分秒数",
                    "时长精确率",
                    "时长召回率",
                    "移除登记后平均错名秒数",
                ],
                [
                    [
                        label,
                        pct(x["full_der"]),
                        round(x["final_count"], 2),
                        round(x["merge_loss"], 1),
                        round(x["split_loss"], 1),
                        pct(x["time_precision"]),
                        pct(x["time_recall"]),
                        round(x["removed_seconds"], 1),
                    ]
                    for label, x in zip(LABELS, group.values())
                ],
            )
            + "</details>"
        )
    parts.append(
        "<p>分人主指标排除重叠并按会议等权平均。正确命名按该组单人语音中本人占比过半计算。未知试验包括原未登记者和依次移除的参会者，按其是否占任一命名组过半计误收。错名时长在完整库条件下另计。</p>"
    )
    parts.append(
        "<h2>相对 V2 的变化 · 95% 区间</h2><p>按会议配对重采样 500 次，单位为百分点。同一批人物在多场会议出现，区间不能反映所有人群的不确定性。</p>"
    )
    parts.append(
        table(
            ["方案", "分人错误率", "召回率", "误接受率"],
            [
                [k, *[f"{100 * a:+.2f} 至 {100 * b:+.2f}" for a, b in zip(*pair)]]
                for k, pair in report["intervals"].items()
            ],
        )
    )
    parts.append("<h2>五次重复分人</h2>")
    for name, group in zip(["虚拟八人长会议", "真人跨会议样本 Bed005"], report["repeats"]):
        parts.append(
            table(
                [name, "人数序列", "最低时间一致率"],
                [
                    [label, str(row["counts"]), pct(row["agreement"])]
                    for label, row in zip(LABELS, group.values())
                ],
            )
        )
    parts.append(
        "<h2>背景变化 · 72 次排序对照</h2>"
        + table(
            ["方案", "同背景错误", "换背景错误", "20 / 10 / 0 dB 分项"],
            [
                [k, sum(d["same"]), sum(d["changed"]), str(d["changed"])]
                for k, d in load("paired.json").items()
            ],
        )
    )
    if (ROOT / "controls.json").exists():
        ctrl = load("controls.json")
        parts.append(
            "<h2>直接使用人工标注的单人区间</h2><p>用标注替换自动分人，隔离命名误差。控制组只含达到片段长度条件的证据，仍按全部已登记人次计算召回。</p>"
        )
        parts.append(
            table(
                ["样本", "方案", "正确", "已登记", "误接受", "未知"],
                [
                    [
                        title,
                        label,
                        *[
                            sum(
                                v[i][field]
                                for n, v in ctrl.items()
                                if (n in ["Bed005", "M_R003S01C01"]) == blind
                            )
                            for field in ("correct", "known", "fa", "unknown")
                        ],
                    ]
                    for title, blind in [("开发集", False), ("盲测子集", True)]
                    for i, label in enumerate(["V2", "新命名"])
                ],
            )
        )
    if (ROOT / "short.json").exists():
        parts.append(
            "<h2>单条短样本诊断 · 开发集</h2><p>固定选择原始长度至少 5 秒的样本，截取前缀，实验性跳过登记长度检查。该项不参与选型。</p>"
        )
        parts.append(
            table(
                ["登记秒数", "正确 / 已登记", "召回", "误接受 / 未知", "错误时长"],
                [
                    [
                        s,
                        f"{v['correct']} / {v['known']}",
                        pct(v["recall"]),
                        f"{v['fa']} / {v['unknown']}",
                        round(v["wrong_seconds"], 1),
                    ]
                    for s, v in load("short.json").items()
                ],
            )
        )
    if (ROOT / "timing3.json").exists():
        timings = [load(f"timing{i}.json") for i in range(4)]
        b, d = [mean(t["elapsed"] for t in timings if t["mode"] == k) for k in "BD"]
        parts.append(
            f"<h2>完整 ASR 耗时</h2><p>开发集单场录音交替重复两轮，V2 均值 {b:.1f} 秒，新命名均值 {d:.1f} 秒，变化 {d / b - 1:+.1%}。同机可能有并行实验。</p>"
        )
    parts.append(
        '<p><a href="https://www.openslr.org/111/">AISHELL-4</a>，Fu 等，CC BY-SA 4.0。<a href="https://groups.inf.ed.ac.uk/ami/icsi/download/">ICSI</a>，CC BY 4.0。音频经通道选择及录音区间分离，仅展示汇总。冻结摘要 <code>'
        + escape(seal["hash"])
        + "</code></p>"
    )
    OUT.mkdir(exist_ok=True)
    (OUT / "speaker-round2.html").write_text("\n".join(parts) + "</main></html>", encoding="utf8")


if __name__ == "__main__":
    if (ROOT / "private.json").exists():
        private()
    if (ROOT / "report.json").exists():
        render()
