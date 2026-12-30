"""Frozen trial boundaries. Only aggregate public statistics leave the work directory."""

from collections import Counter
from pathlib import Path
from statistics import mean

from scripts.repeat_speaker_round3 import stability
from scripts.report_speaker_round2 import STYLE, pct, table
from scripts.speaker_round4.textscore import measure
from scripts.speaker_round5.run import OUT, ROOT, digest, load, metrics, save

LABEL = {"A": "V1", "B": "V2", "C": "稳定版 V2"}


def aggregate(rows, policy):
    return dict(
        n=len(rows),
        der=mean(r["der"] for r in rows),
        rare=sum(r["rare"] for r in rows),
        found=sum(r["found"] for r in rows),
        merge_loss=sum(r["merge_loss"] for r in rows),
        **metrics.ratios([r["names"][policy] for r in rows]),
    )


def gates(d):
    b, c = d["sets"]["B"], d["sets"]["C"]
    zh = c["中文"]
    repeat = d["repeat"]["C"]
    checks = {
        "复跑": repeat["agreement"] >= 0.99 and len(set(repeat["counts"])) == 1 and d["same_names"],
        "中文大会议": c["中文六人以上"]["der"] <= 0.1742,
        "精确率": (zh["precision"] or 0) >= 0.98,
        "未知误认": zh["far"] <= 0.01,
        "召回": zh["recall"] >= b["中文"]["recall"] - 0.01,
        "预设召回下限": zh["recall"] >= 161 / 245 - 0.01,
        "错名时长": zh["wrong_seconds"] <= b["中文"]["wrong_seconds"],
        "字符归属": d["word"]["C"] <= 0.1428,
        "少发言者": c["实录"]["found"] >= b["实录"]["found"],
        "耗时": max(t["overhead"] for t in d["time"].values()) <= 0.15,
        "离线一致": d["parity"],
    }
    for key in ["英文", "跨设备混合", "中文混合"]:
        checks[key + "分人"] = c[key]["der"] <= b[key]["der"] + 0.01
        checks[key + "误认"] = c[key]["fa"] <= b[key]["fa"]
    return checks


def public():
    doc = load(ROOT / "split.json")
    g = doc["groups"]
    zh = g["chinese"] + g["large"] + g["small"]
    real = zh + g["english"]
    seal = digest()
    rows = {}
    for n in sum(g.values(), []):
        r = load(OUT / f"{n}.paired.json")
        assert r["seal"] == seal == r["C"]["seal"]
        rows[n] = r
    groups = {
        "中文": [*zh],
        "中文六人以上": [n for n in zh if rows[n]["B"]["speakers"] >= 6],
        "英文": g["english"],
        "实录": real,
        "跨设备混合": g["stress"],
        "中文混合": g["mix"],
    }
    assert len(rows) == 131 and len(zh) == 61 and len(groups["中文六人以上"]) == 38
    sets = {
        k: {
            label: aggregate([rows[n][k] for n in ns], "V1" if k == "A" else "N1")
            for label, ns in groups.items()
        }
        for k in LABEL
    }
    word = {}
    for k in LABEL:
        words = [measure(n, rows[n][k]["turns"], rows[n][k]["mapping"]) for n in doc["words"]]
        assert sum(w["count"] for w in words) == 28282
        word[k] = 1 - sum(w["correct"] for w in words) / sum(w["count"] for w in words)
    controls = {}
    for label, ns in [("中文", zh), ("实录", real)]:
        vals = [rows[n]["C"] for n in ns]
        controls[label] = dict(
            reasons=sum((Counter(r["reasons"]) for r in vals), Counter()),
            excluded=sum(r["excluded"] for r in vals),
            variants={k: aggregate(vals, k) for k in ["N1", "three", "gap", "enh"]},
        )
    save(OUT / "native-public.json", dict(sets=sets, word=word, controls=controls, seal=seal))


def private():
    docs = [load(OUT / f"native{i}.json") for i in range(706, 711)]
    repeat = {k: stability([r[k]["turns"] for r in docs]) for k in LABEL}
    names = [[j["names"] for j in r["C"]["jobs"]] for r in docs]
    parts = [
        STYLE.replace("第二轮", "第五轮"),
        "<h1>原录音离线对照</h1><p>同一音频，按两个任务各自的声纹范围建库。时长按原转写段累计，姓名均为预测。</p>",
    ]
    for i, label in enumerate(["HW", "HW + CGY"]):
        lines = []
        for k in LABEL:
            for seed, r in enumerate(docs, 706):
                job = r[k]["jobs"][i]
                lines.append(
                    [
                        LABEL[k],
                        seed,
                        job["selected"],
                        r[k]["raw"],
                        len(job["display"]),
                        "、".join(f"{s} {v:.1f}" for s, v in job["display"].items()),
                        "、".join(f"{s} {v['reason']}" for s, v in (job["decisions"] or {}).items()),
                        "、".join(e["person"] + " " + e["reason"] for e in job["coverage"]["excluded"]),
                    ]
                )
        parts.extend(
            [
                f"<h2>{label}</h2>",
                table(["方案", "种子", "选中", "原始组数", "显示人数", "显示秒数", "判定", "排除"], lines),
            ]
        )
    (OUT / "private.html").write_text("".join(parts) + "</main>", encoding="utf8")
    return dict(repeat=repeat, same_names=all(x == names[0] for x in names))


def report():
    d = load(OUT / "native-public.json")
    d.update(private())
    d["losses"] = load(OUT / "losses.json")
    d["time"] = {}
    for n in ["MTG_32100", "R8002_M8002"]:
        rows = [load(OUT / f"{n}.time{i}.json") for i in range(4)]
        assert [r["mode"] for r in rows] == list("BCCB")
        times = {k: mean(r["elapsed"] for r in rows if r["mode"] == k) for k in "BC"}
        d["time"][n] = dict(**times, overhead=times["C"] / times["B"] - 1)
    d["parity"] = (OUT / "parity.json").exists()
    d["checks"] = gates(d)
    failed = [k for k, v in d["checks"].items() if not v]
    print("未通过", failed)
    save(OUT / "report.json", d)
    parts = [
        STYLE.replace("第二轮", "第五轮"),
        "<h1>CAM++ 分人稳定性回归</h1>",
        "<article>" + ("未通过 · " + "、".join(failed) if failed else "量化验收通过") + "</article>",
        "<p>原计划按第四轮 161/245 扣一个百分点，召回下限 64.71%。同轮重测同时报告相对变化。固定初始化无法保证人数正确。</p>",
        "<p>复用第四轮 131 场会议，按生产时间戳类型重算三套方案。各行有重叠，不相加。此为回归，未新增独立盲测。</p>",
        table(
            [
                "集合",
                "方案",
                "场",
                "分人错误率",
                "精确率",
                "召回",
                "误认/未知",
                "错名秒数",
                "少发言找回",
                "混入其他人秒数",
            ],
            [
                [
                    label,
                    LABEL[k],
                    s["n"],
                    pct(s["der"]),
                    pct(s["precision"]),
                    pct(s["recall"]),
                    f"{s['fa']}/{s['unknown']}",
                    round(s["wrong_seconds"], 2),
                    f"{s['found']}/{s['rare']}",
                    round(s["merge_loss"], 2),
                ]
                for label in d["sets"]["A"]
                for k in LABEL
                for s in [d["sets"][k][label]]
            ],
        ),
        "<h2>原录音五次独立进程复跑与公开中文六场字符错误</h2>",
        table(
            ["方案", "分人数", "最低一致率", "公开集字符归属错误"],
            [
                [LABEL[k], v["counts"], pct(v["agreement"]), pct(d["word"][k])]
                for k, v in d["repeat"].items()
            ],
        ),
        "<h2>完整 ASR 耗时</h2>",
        table(
            ["录音", "V2 秒", "稳定版秒", "变化"],
            [[n, round(t["B"], 2), round(t["C"], 2), pct(t["overhead"])] for n, t in d["time"].items()],
        ),
    ]
    parts += [
        "<h2>中文正确命名减少的会议</h2><p>组内占比指该发言人在承载其最多发言的组中所占的单人时长比例。单组复核仅用于定位原因。</p>",
        table(
            [
                "会议",
                "单人发言秒数",
                "V2 组内占比",
                "稳定版组内占比",
                "拒识原因",
                "复核片段",
                "取消增强否决可找回",
            ],
            [
                [
                    x["meeting"],
                    x["before"]["seconds"],
                    pct(x["before"]["share"]),
                    pct(x["after"]["share"]),
                    x["reason"],
                    x["clips"],
                    "是" if x["without_veto"] else "否",
                ]
                for x in d["losses"]
            ],
        ),
    ]
    for label, q in d["controls"].items():
        parts += [
            f"<h2>{label} · 逐项替换命名策略</h2><p>未形成模板的人员及干扰项共 {q['excluded']} 人次。判定按分组记录，含接受。</p>",
            table(["结果", "组数"], q["reasons"].items()),
            table(
                ["实验", "正确命名", "错误命名", "未知误认", "错名秒数"],
                [
                    [
                        name,
                        s["correct"],
                        s["accepted"] - s["correct"],
                        s["fa"],
                        round(s["wrong_seconds"], 2),
                    ]
                    for name, s in zip(
                        ["原规则", "片段最多 3 秒", "分差降到 0.06", "取消增强音否决"],
                        q["variants"].values(),
                    )
                ],
            ),
        ]
    Path("logs").mkdir(exist_ok=True)
    Path("logs/speaker-round5.html").write_text("".join(parts) + "</main>", encoding="utf8")


if __name__ == "__main__":
    import sys

    (public if sys.argv[1] == "public" else report)()
