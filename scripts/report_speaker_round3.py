"""Render anonymized paired results separately from optional private replay."""

from html import escape
from pathlib import Path
from statistics import mean

import numpy as np

from scripts.report_speaker_round2 import STYLE as BASE_STYLE
from scripts.report_speaker_round2 import pct, table
from scripts.speaker_lab import corpus as c
from scripts.speaker_round3.gates import reasons
from scripts.speaker_round3.trial import ROOT, load, report, validate

STYLE = BASE_STYLE.replace("第二轮", "第三轮")
DECISIONS = {
    "accepted": "预测通过",
    "conflict": "证据冲突",
    "low": "匹配分偏低",
    "mixed": "疑似混入其他人",
    "close": "候选分数接近",
    "short": "可用片段不足",
    "inconsistent": "片段间不一致",
    "weak_or_conflicting": "证据弱或冲突",
}
LABELS = dict(A="A · V2", B="B · 固定聚类", C="C · 轻量边界", D="D · Nemotron")
SETS = dict(
    real="全部实录", english="英文实录", mandarin="中文实录", stress="中文混合压力测试"
)


def private():
    doc = load(ROOT / "private.json")
    blocks = [
        STYLE,
        "<h1>原录音五次复测 · 仅限本地</h1>",
        f"<p>{escape(doc['job'])} · 已选 {doc['selected']} 人 · 可用 {doc['usable']} 人。姓名未经人工确认，累计转写片段时长含停顿。V2 是本轮验收的命名方案，ERes 仅供对照。</p>",
    ]
    for k, x in doc["stability"].items():
        blocks.append(f"<h2>{LABELS[k]} · 最低时间一致率 {pct(x['agreement'])}</h2>")
        rows = []
        for i, r in enumerate(doc["runs"], 1):
            for name in ["V2", "ERes"]:
                d = r[k][name]["duration"]
                rows.append(
                    [
                        i,
                        x["counts"][i - 1],
                        name,
                        len(d),
                        " / ".join(
                            f"{s} {t:.1f}"
                            for s, t in d.items()
                            if not s.startswith("Speaker ")
                        )
                        or "全匿名",
                    ]
                )
        blocks.append(
            table(["运行", "原分组", "命名策略", "显示人数", "预测姓名与秒数"], rows)
        )
        for i, r in enumerate(doc["runs"], 1):

            def clock(t):
                return f"{int(t) // 60:02}:{int(t) % 60:02}"

            blocks.append(
                f"<details><summary>第 {i} 次发言复核</summary>"
                + table(
                    ["策略", "组号", "预测", "原因", "试听位置"],
                    [
                        [
                            name,
                            j,
                            s or "匿名",
                            DECISIONS.get(why, why),
                            " / ".join(clock(a) + "–" + clock(b) for a, b in pts),
                        ]
                        for name in ["V2", "ERes"]
                        for j, s, why, pts in r[k][name]["points"]
                    ],
                )
                + "</details>"
            )
    (ROOT / "private.html").write_text(
        "".join(blocks) + "</main></html>", encoding="utf8"
    )


def intervals(names, winner):
    rows = [load(ROOT / f"{n}.scores.json") for n in names]
    matrix = np.array(
        [
            [
                r[winner]["der"] - r["A"]["der"],
                r[winner]["found"] - r["A"]["found"],
                r["A"]["rare"],
                sum(e for _, e, _ in r[winner]["short"][:2]),
                sum(e for _, e, _ in r["A"]["short"][:2]),
            ]
            for r in rows
        ]
    )
    rng = np.random.default_rng(307)
    der, found, rare, short, base = (
        matrix[rng.integers(len(rows), size=(2000, len(rows)))].sum(1).T
    )
    return [
        np.percentile(x, [2.5, 97.5]).tolist() if len(x) else None
        for x in (
            der / len(rows),
            found[rare > 0] / rare[rare > 0],
            1 - short[base > 0] / base[base > 0],
        )
    ]


def run():
    seal = validate()
    win = seal["winner"]
    sets = {
        "english": load(ROOT / "notsofar.json"),
        "mandarin": sorted(p.stem.split(".")[0] for p in ROOT.glob("R*.truth.json")),
        "stress": [f"mix{i:02}" for i in range(12)],
    }
    if len(sets["mandarin"]) != 20 or len(sets["english"]) != 37:
        raise ValueError("Incomplete sets")
    sets["real"] = sets["english"] + sets["mandarin"]
    for n in sets["real"] + sets["stress"]:
        if load(ROOT / f"{n}.scores.json")["hash"] != seal["hash"]:
            raise ValueError(n)
    groups = {k: report(v, win) for k, v in sets.items()}
    for key, ids in sets.items():
        rows = [load(ROOT / f"{n}.scores.json") for n in ids]
        for label, values in groups[key]["all"].items():
            values["full_der"] = mean(r[label]["full_der"] for r in rows)
            for field in (
                "missed",
                "false_alarm",
                "confusion",
                "merge_loss",
                "split_loss",
            ):
                values["total_" + field] = round(sum(r[label][field] for r in rows), 2)
    repeats = {n: load(ROOT / f"{n}.stability.json") for n in ("val60", "L_R003S01C02")}
    stable = min(r[win]["agreement"] for r in repeats.values())
    if (ROOT / "private.json").exists():
        private()
        stable = min(stable, load(ROOT / "private.json")["stability"][win]["agreement"])
    timings = {
        n: [load(ROOT / f"{n}.timing{i}.json") for i in range(4)]
        for n in ["MTG_32100", "R8002_M8002"]
    }

    def times(rows, k):
        return mean(t["elapsed"] for t in rows if t["variant"] == k)

    for rows in timings.values():
        if [t["variant"] for t in rows] != ["A", win, win, "A"] or any(
            t["elapsed"] <= 0 or t["aligned_seconds"] <= 0 for t in rows
        ):
            raise ValueError("Incomplete ASR timing")

    overhead = max(times(rows, win) / times(rows, "A") - 1 for rows in timings.values())
    errors = reasons(groups, win, stable, overhead)
    ci = {k: intervals(v, win) for k, v in sets.items() if k != "stress"}
    c.save(
        ROOT / "report.json",
        dict(
            groups=groups,
            repeats=repeats,
            timings=timings,
            intervals=ci,
            overhead=overhead,
            failed=errors,
            seal=seal,
        ),
    )
    out = [
        STYLE,
        "<h1>第三轮 · 多人会议分人</h1>",
        f"<article>冻结方案 {win}，活动阈值 {seal['threshold']}。"
        + (
            "，".join(
                e.replace("english ", "英文").replace("mandarin ", "中文")
                for e in errors
            )
            or "已通过离线验收"
        )
        + "</article>",
        "<p>少发言者按累计单人发言不超过 30 秒，独立组内本人占比过半且覆盖本人至少一半发言计。短发言按连续单人区间计。分人错误率按场等权，主指标排除重叠，无边界容差。</p>",
    ]
    for k in SETS:
        out.append("<h2>" + SETS[k] + "</h2>")
        for bucket, r in groups[k].items():
            out.append(
                "<h3>"
                + dict(all="全部", large="至少六人", small="少于六人")[bucket]
                + f" · {r['A']['n']} 场</h3>"
            )
            out.append(
                table(
                    [
                        "方案",
                        "分人错误率",
                        "人数误差",
                        "少发言者找回",
                        "≤1.5 秒混淆秒数",
                        "≤1.5 秒漏检秒数",
                        "≤0.7 秒准确率",
                        "0.7–1.5 秒",
                        "1.5–3 秒",
                    ],
                    [
                        [
                            LABELS[label],
                            pct(x["der"]),
                            round(x["mae"], 2),
                            f"{x['found']}/{x['rare']}",
                            x["confusion"],
                            round(x["errors"] - x["confusion"], 2),
                            *map(pct, x["accuracy"]),
                        ]
                        for label, x in r.items()
                    ],
                )
            )
            if bucket == "all":
                out.append(
                    table(
                        [
                            "方案",
                            "含重叠错误率",
                            "漏检秒数",
                            "误报秒数",
                            "混淆秒数",
                            "组内混入秒数",
                            "组外分散秒数",
                        ],
                        [
                            [
                                label,
                                pct(x["full_der"]),
                                x["total_missed"],
                                x["total_false_alarm"],
                                x["total_confusion"],
                                x["total_merge_loss"],
                                x["total_split_loss"],
                            ]
                            for label, x in r.items()
                        ],
                    )
                )
                out.append(
                    "<p>含重叠错误率另计。其余列只计非重叠时间，组内混入与组外分散可能重复。</p>"
                )
                out.append(
                    table(
                        [
                            "分人",
                            "命名",
                            "正确/接受",
                            "精确率",
                            "已登记",
                            "召回",
                            "误收/未知",
                            "误收率",
                            "错名秒数",
                        ],
                        [
                            [
                                label,
                                name,
                                f"{v['correct']}/{v['accepted']}",
                                pct(v["precision"]),
                                v["known"],
                                pct(v["recall"]),
                                f"{v['fa']}/{v['unknown']}",
                                pct(v["far"]),
                                v["wrong_seconds"],
                            ]
                            for label in ("A", win)
                            for name, v in r[label]["names"].items()
                        ],
                    )
                )
        if k in ci:
            out.append(
                "<p>按会议配对重采样 2,000 次的 95% 区间。分人错误率差、少发言者找回率差、短发言混淆相对降幅依次为 "
                + "，".join(
                    (" 至 ".join(map(pct, pair)) if pair else "未定义")
                    for pair in ci[k]
                )
                + "。</p>"
            )
    out.append(
        f"<h2>重复与耗时</h2><p>两场分别按方案求平均耗时。增幅较大的一场为 {overhead:+.2%}。</p>"
        + table(
            ["录音", "分人", "人数序列", "最低一致率"],
            [
                [n, k, r["counts"], pct(r["agreement"])]
                for n, v in repeats.items()
                for k, r in v.items()
            ],
        )
    )
    out.append(
        table(
            [
                "录音",
                "方案",
                "完整秒数",
                "词或字符数",
                "单人发言与词对齐秒数",
                "归属正确比例",
            ],
            [
                [
                    n,
                    r["variant"],
                    round(r["elapsed"], 2),
                    r["words"],
                    r["aligned_seconds"],
                    pct(r["correct_seconds"] / r["aligned_seconds"]),
                ]
                for n, v in timings.items()
                for r in v
            ],
        )
    )
    out.append(
        "<p>命名评分剔除登记时段，未知试验含逐人移除。完整转写抽查按词覆盖的单人语音时长做最优编号对应，含同名合并。中英文会议的标注粒度不同。混合测试复用中文材料，单独列示。</p><p>来源：Microsoft NOTSOFAR（CC BY 4.0），AliMeeting，Yu 等（CC BY-SA 4.0）。仅展示统计。冻结摘要 <code>"
        + seal["hash"]
        + "</code></p>"
    )
    Path("logs").mkdir(exist_ok=True)
    Path("logs/speaker-round3.html").write_text(
        "".join(out) + "</main></html>", encoding="utf8"
    )
    print(errors)


if __name__ == "__main__":
    run()
