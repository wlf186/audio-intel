"""Read only sealed evaluation outputs. Keep identifying data out of the shared report."""

from collections import defaultdict
from html import escape
from pathlib import Path
from statistics import mean

import numpy as np

from scripts.report_speaker_round2 import STYLE, pct, table
from scripts.speaker_lab.metrics import ratios
from scripts.speaker_round3.measure import aggregate
from scripts.speaker_round4 import decision
from scripts.speaker_round4.common import ROOT, load, save

GROUPS = dict(
    chinese="新增中文大房间",
    english="新增英文会议",
    small="中文小会 · 修订标注",
    large="既有中文实录",
    stress="跨设备混合",
    mix="既有混合",
)
LABEL = dict(A="V1", B="V2", E="3D-Speaker 复现", nme="CAM++ 自适应谱聚类", D35="Nemotron 观察组")


def paired(rows, key, metric="der"):
    delta = np.array([r[key][metric] - r["B"][metric] for r in rows])
    sample = np.random.default_rng(706).choice(delta, (2000, len(rows)))
    return [float(delta.mean()), *np.quantile(sample.mean(1), [0.025, 0.975]).tolist()]


def summary(rows, k, policy):
    a = aggregate([r[k] for r in rows])
    short = a["short"][:2]
    return dict(
        **{x: a[x] for x in ("der", "mae", "n", "rare", "found")},
        full=mean(r[k]["full_der"] for r in rows),
        miss=sum(x[2] for x in short) / max(1, sum(x[0] for x in short)),
        interval=paired(rows, k),
        **(ratios([r[k]["names"][policy] for r in rows]) if policy else {}),
    )


def word_scores(n, row, policies, seal):
    from scripts.speaker_round4.textscore import measure

    f = ROOT / f"{n}.attribution.json"
    if not f.exists():
        values = {}
        for k, policy in policies.items():
            t = row[k]["turns"]
            mapping = row[k]["predictions"][policy]
            values[k] = dict(before=measure(n, t), after=measure(n, t, mapping))
        save(f, dict(seal=seal, values=values))
    rec = load(f)
    assert rec["seal"] == seal
    return rec["values"]


def combine(values, k):
    out = {}
    for phase in ("before", "after"):
        rows = [v[k][phase] for v in values]
        count = sum(x["count"] for x in rows)
        length = sum(x["cp_length"] for x in rows)
        out[phase] = dict(
            count=count,
            total=sum(x["total"] for x in rows),
            error=1 - sum(x["correct"] for x in rows) / max(count, 1),
            cp=sum(x["cp_errors"] for x in rows) / max(length, 1),
        )
    return out


def timing():
    times = {}
    for n in ["MTG_32100", "R8002_M8002"]:
        rows = [load(ROOT / f"{n}.time{i}.json") for i in range(6)]
        vals = defaultdict(list)
        for row in rows:
            vals[row["mode"]].append(row["elapsed"])
        assert set(vals) == {"B", "nme", "E"} and all(len(v) == 2 for v in vals.values())
        times[n] = dict(rows=rows, overhead={k: mean(v) / mean(vals["B"]) - 1 for k, v in vals.items()})
    return times


def collect():
    from scripts.speaker_round4.dev import reference, score
    from scripts.speaker_round4.separate import infer
    from scripts.speaker_round4.trial import digest
    from scripts.speaker_round4.validate import audit

    doc = load(ROOT / "freeze.json")
    assert digest() == doc["hash"]
    split = load(ROOT / "split.json")
    policies = dict(A="V1", B="N1", **doc["winners"])
    all_rows = {}
    for n in sum(split["groups"].values(), []):
        row = load(ROOT / f"{n}.blind.json")
        assert row["seal"] == doc["hash"] and n not in all_rows
        p = np.load(ROOT / f"{n}.frames.npy")
        row["D35"] = score(reference(n), infer("D35", None, None, None, p)["turns"])
        all_rows[n] = row
    groups = {g: [all_rows[n] for n in ns] for g, ns in split["groups"].items()}
    real = sum([groups[g] for g in ["english", "chinese", "large", "small"]], [])
    large = [r for r in groups["large"] + groups["chinese"] if r["B"]["speakers"] >= 6]
    words = [word_scores(n, all_rows[n], policies, doc["hash"]) for n in split["words"]]
    repeat = load(ROOT / "repeat.json")
    cross = load(ROOT / "cross.json")
    times = timing()
    results = {}
    for k, policy in policies.items():
        s = summary(real, k, policy)
        w = combine(words, k)
        s.update(
            sets={g: summary(rows, k, policy) for g, rows in groups.items()},
            large=summary(large, k, policy)["der"],
            large_interval=paired(large, k),
            found_rate=s["found"] / max(s["rare"], 1),
            word=w["after"]["error"],
            zh_words=w["after"]["count"],
            words=w,
            baseline_names=summary(real, k, "N1") if k in doc["winners"] else None,
        )
        if k != "A":
            s.update(
                cross_far=max(r[policy]["fa"] / r[policy]["unknown"] for r in cross.values()),
                stability=min(r[k]["agreement"] for r in repeat.values()),
                overhead=max(t["overhead"][k] for t in times.values()),
                models=1 + int(k == "E" or policy.startswith("N3")),
                envs=1,
                memory=max(r["peak_kib"] for t in times.values() for r in t["rows"] if r["mode"] == k),
            )
        results[k] = s
    candidates = {k: results[k] for k in doc["winners"]}
    for s in candidates.values():
        s.update(decision.assess(s, results["B"]))
    best = decision.choose(candidates)
    tests = {}
    for g in ["english", "chinese"]:
        n = split["groups"][g][0]
        tests[n] = {k: audit(n, all_rows[n][k]["turns"]) for k in ["B", best]}
    observed = {g: summary(rows, "D35", None) for g, rows in groups.items()}
    dev = sum(split["development"], [])
    noise = load(ROOT / "noise.json")
    return dict(
        negatives=load(ROOT / "negatives.json"),
        length={
            k: [
                sum(x[k][0] for x in noise.values() if k in x),
                sum(x[k][2]["errors"] for x in noise.values() if k in x),
            ]
            for k in ("1", "3", "5", "10")
        },
        activity=aggregate(list(load(ROOT / "oracle.json").values())),
        freeze=doc,
        results=results,
        best=best,
        large_n=len(large),
        audit=tests,
        observed=observed,
        repeat=repeat,
        cross=cross,
        times=times,
        screen=load(ROOT / "screen.json")["der"],
        oracle=ratios([load(ROOT / f"{n}.cal.json")["oracle"] for n in dev if not n.startswith("mix")]),
        noise={
            k: [sum(x[k][i]["errors"] for x in noise.values() if k in x) for i in (1, 2)]
            for k in ["raw", "hp", "dn", "eres"]
        },
    )


def render(doc):
    page = STYLE.replace("第二轮", "第四轮")
    best = doc["best"]
    rows = doc["results"]
    win = rows[best]
    verdict = (
        "保留现网 V1，试用未通过" if win["quality"] or win["safety"] else "通过量化门槛，仍需核查原录音"
    )
    parts = [
        page,
        "<h1>离线说话人选型 · 第四轮</h1>",
        f"<article><b>{verdict}</b>。入围组合相对优选为 {LABEL[best]} + {doc['freeze']['winners'][best]}。所有比较均以 V2 为基准。</article>",
        f"<p>按预设顺序先比较安全未过项，再比较其他指标。入围者采用 ERes2NetV2 核验。{LABEL[best]} 在中文六人以上的 DER 为 {pct(win['large'])}，V2 为 {pct(rows['B']['large'])}。未知人误认率为 {pct(win['far'])}，上限为 1%。</p>",
        "<h2>真实会议汇总</h2><p>按场平均 DER，主指标排除重叠，容差为 0。未知人测试包括逐人撤销注册。真名和匿名分开评估，拒识不算命中。各场可能共享说话人或房间。</p>",
        table(
            [
                "方案",
                "场次",
                "DER",
                "含重叠",
                "人数绝对误差",
                "少发言找回",
                "命名精确率",
                "命名召回",
                "未知误认",
                "错名秒数",
            ],
            [
                [
                    LABEL[k],
                    s["n"],
                    pct(s["der"]),
                    pct(s["full"]),
                    round(s["mae"], 2),
                    f"{s['found']}/{s['rare']}",
                    pct(s["precision"]),
                    pct(s["recall"]),
                    f"{s['fa']}/{s['unknown']}",
                    round(s["wrong_seconds"]),
                ]
                for k, s in rows.items()
            ],
        ),
        "<h2>各组 DER</h2><p>最后一列仅观察，已在开发集淘汰。英文为新增 3–5 人会议。新增中文来自 AISHELL-4 训练集，Nemotron 的成绩只供参考。既有数据为回归。两组混合录音不计入实录汇总。</p>",
        table(
            ["数据", "场次", *LABEL.values()],
            [
                [
                    title,
                    rows["B"]["sets"][g]["n"],
                    *[pct(s["sets"][g]["der"]) for s in rows.values()],
                    pct(doc["observed"][g]["der"]),
                ]
                for g, title in GROUPS.items()
            ],
        ),
        f"<h2>中文至少六人 · {doc['large_n']} 场</h2><p>区间为按场配对重采样 2000 次的 95% 区间，负值表示改善。字符归属仅计六场新增会议中时间中点有唯一参考人的识别字符。cpCER 同时包含转写错误。</p>",
        table(
            [
                "方案",
                "DER",
                "相对 V2 差值区间（百分点）",
                "归属错误（命名前）",
                "命名后",
                "cpCER",
                "有效字符",
            ],
            [
                [
                    LABEL[k],
                    pct(s["large"]),
                    " ～ ".join(f"{x * 100:+.2f}" for x in s["large_interval"][1:]),
                    pct(s["words"]["before"]["error"]),
                    pct(s["word"]),
                    pct(s["words"]["after"]["cp"]),
                    s["zh_words"],
                ]
                for k, s in rows.items()
            ],
        ),
        "<h2>验收</h2>",
        table(
            ["方案", "最低复跑一致率", "跨设备最差误认", "最慢相对开销", "安全未过项", "质量未过项"],
            [
                [
                    LABEL[k],
                    pct(s["stability"]),
                    pct(s["cross_far"]),
                    pct(s["overhead"]),
                    ", ".join(s.get("safety", [])),
                    ", ".join(s.get("quality", [])),
                ]
                for k, s in rows.items()
                if k != "A"
            ],
        ),
        "<h2>只替换分人，保留 V2 命名</h2>",
        table(
            ["方案", "精确率", "召回", "未知误认", "错名秒数"],
            [
                [LABEL[k], pct(r["precision"]), pct(r["recall"]), pct(r["far"]), round(r["wrong_seconds"])]
                for k in ("B", "nme", "E")
                for r in [rows[k]["baseline_names"] or rows[k]]
            ],
        ),
        "<h2>跨设备单人核验</h2><p>同一批人按不同库大小重复测试，不能把四档样本量相加。</p>",
        table(
            ["库人数", "策略", "正确接受", "已注册", "误认", "库外", "未知误认率"],
            [
                [size, k, r["correct"], r["known"], r["fa"], r["unknown"], pct(r["fa"] / r["unknown"])]
                for size, d in doc["cross"].items()
                for k, r in sorted(d.items())
            ],
        ),
        "<h2>完整 ASR 计时</h2><p>同一音频各跑两轮，反向复跑。耗时包含模型加载，未包含排队。内存为进程累计高水位。</p>",
        table(
            ["公开会议", "方案", "耗时（秒）", "词数", "峰值内存 MiB"],
            [
                [n, LABEL[r["mode"]], round(r["elapsed"], 1), r["words"], round(r["peak_kib"] / 1024)]
                for n, t in doc["times"].items()
                for r in t["rows"]
            ],
        ),
        "<h2>独立评分器抽查</h2>",
        table(
            ["会议", "方案", "口径", "dscore DER", "本地 DER", "dscore JER"],
            [
                [n, LABEL[k], kind, pct(a / 100), pct(c / 100), pct(b / 100)]
                for n, data in doc["audit"].items()
                for k, res in data.items()
                for kind, (a, b, c) in res.items()
            ],
        ),
        "<h2>逐组检查</h2>",
        table(
            ["数据", "方案", "≤1.5 秒漏检", "精确率", "召回", "未知误认", "错名秒数"],
            [
                [
                    GROUPS[g],
                    LABEL[k],
                    pct(v["miss"]),
                    pct(v["precision"]),
                    pct(v["recall"]),
                    pct(v["far"]),
                    round(v["wrong_seconds"]),
                ]
                for k, s in rows.items()
                for g, v in s["sets"].items()
            ],
        ),
        "<h2>开发集与受控实验</h2><p>开发集按四组等权汇总。count 使用真实人数，boundary 使用单人区间，两者仅用于诊断。</p>",
        table(
            ["方案", "均值", "混合", "英文", "中文小会", "中文大房间"],
            [[k, *map(pct, v)] for k, v in sorted(doc["screen"].items(), key=lambda kv: kv[1][0])],
        ),
        "<p>12 个虚拟声音 × 16 种条件，封闭集首选错误次数。此项无法验证拒识能力。</p>",
        table(["处理", "同环境", "换环境"], [[k, *v] for k, v in doc["noise"].items()]),
        table(["注册秒数", "换环境测试次数", "错误次数"], [[k, *v] for k, v in doc["length"].items()]),
        f"<p>纯噪声 {doc['negatives']['trials']} 段，触发语音检测 {doc['negatives']['vad_positive']} 段。强制提取整段复核时各策略命名次数如下。</p>",
        table(["策略", "次数"], [[k, v] for k, v in doc["negatives"].items() if k.startswith("N")]),
        f"<p>开发实录给定单人边界和身份分组，V2 核验精确率 {pct(doc['oracle']['precision'])}，召回 {pct(doc['oracle']['recall'])}。开发集给定语音活动区间时，自适应谱聚类平均 DER 为 {pct(doc['activity']['der'])}。</p>",
        f"<p>冻结摘要 <code>{doc['freeze']['hash']}</code></p></main>",
    ]
    return "".join(parts)


def private_report(records):
    parts = [
        STYLE.replace("第二轮", "第四轮"),
        "<h1>原录音 · 私有离线回放</h1><p>每种方案使用五个种子。显示时长按段落累计，仅为预测。无逐句身份标注。</p>",
    ]
    for job, rows in records.items():
        parts.extend(
            [
                f"<h2>{escape(job)}</h2>",
                table(
                    ["方案", "种子", "已选", "分组", "显示", "预测及秒数", "排除"],
                    [
                        [
                            LABEL[r["mode"]],
                            r["seed"],
                            r["selected"],
                            r["raw"],
                            len(r["display"]),
                            "、".join(f"{k} {v:.1f}" for k, v in r["display"].items()),
                            "、".join(r["excluded"]),
                        ]
                        for r in rows
                    ],
                ),
            ]
        )
    return "".join(parts) + "</main>"


if __name__ == "__main__":
    doc = collect()
    save(ROOT / "report.json", doc)
    Path("logs").mkdir(exist_ok=True)
    Path("logs/speaker-round4.html").write_text(render(doc), encoding="utf-8")
    (ROOT / "private.html").write_text(private_report(load(ROOT / "private.json")), encoding="utf-8")
    print(doc["best"], doc["results"][doc["best"]]["safety"], doc["results"][doc["best"]]["quality"])
