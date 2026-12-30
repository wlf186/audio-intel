"""Predeclared promotion rules. Require complete paired measurements."""


def reasons(groups, stability):
    failures = {key: [] for key in "CDE"}
    for name in ["mandarin", "cross"]:
        s = groups[name]
        b = s["B"]
        for k in failures:
            x = s[k]
            errors = failures[k]
            if not x["known"] or not x["unknown"] or not x["accepted"]:
                errors.append(name + " 样本不足或全部拒识")
                continue
            if x["wrong_seconds"] > b["wrong_seconds"] + 0.001:
                errors.append(name + " 误命名时长增加")
            if k == "C":
                if (
                    x["precision"] < (b["precision"] or 0)
                    or x["recall"] < (b["recall"] or 0)
                    or x["far"] > b["far"]
                ):
                    errors.append(name + " 命名退步")
            else:
                if x["precision"] < 0.98:
                    errors.append(name + " 命名精确率不足 98%")
                if x["far"] > 0.01:
                    errors.append(name + " 未登记误接受率超过 1%")
                if x["recall"] < (b["recall"] or 0):
                    errors.append(name + " 召回下降")
    for k in "CE":
        if min(s["new"]["agreement"] for s in stability) < 0.99:
            failures[k].append("重复一致率不足 99%")
        if groups["large"][k]["der"] > 0.85 * groups["large"]["B"]["der"]:
            failures[k].append("六人以上分人错误率相对降幅不足 15%")
        if groups["small"][k]["der"] > groups["small"]["B"]["der"] + 0.01:
            failures[k].append("小会议分人错误率上升超过 1 个百分点")
        if groups["all"][k]["count_error"] > 1:
            failures[k].append("平均人数误差超过 1")
    for k in "DE":
        if (groups["all"][k]["recall"] or 0) < (groups["all"]["B"]["recall"] or 0) + 0.05:
            failures[k].append("总体召回增幅不足 5 个百分点")
        if (groups["clean"][k]["recall"] or 0) < (groups["clean"]["A"]["recall"] or 0) - 0.05:
            failures[k].append("安静召回下降超过 5 个百分点")
    return failures
