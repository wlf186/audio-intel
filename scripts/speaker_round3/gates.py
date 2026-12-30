"""Frozen promotion rules. Paired counts across meetings, no scoring by identity."""


def reasons(groups, winner, agreement, overhead):
    errors = []
    for key in ["english", "mandarin", "stress"]:
        r = groups[key]["all"]
        b, x = r["A"], r[winner]
        if key == "stress":
            if x["der"] > b["der"] + 0.01:
                errors.append("中文压力测试退步")
            continue
        if x["mae"] > 1:
            errors.append(key + " 人数误差超过 1")
        a, v = b["names"]["V2"], x["names"]["V2"]
        if not v["known"] or not v["unknown"] or not v["accepted"]:
            errors.append(key + " 命名证据不足")
        elif (
            v["precision"] < max(0.98, a["precision"] or 0)
            or v["far"] > min(0.01, a["far"])
            or v["recall"] < a["recall"]
            or v["wrong_seconds"] > a["wrong_seconds"]
        ):
            errors.append(key + " 命名未达标")
        if "small" in groups[key]:
            small = groups[key]["small"]
            if small[winner]["der"] > small["A"]["der"] + 0.01:
                errors.append(key + " 小会议退步")
    large = groups["english"].get("large")
    if not large or large[winner]["der"] > 0.85 * large["A"]["der"]:
        errors.append("六人以上改善不足 15%")
    b, x = [groups["real"]["all"][k] for k in ("A", winner)]
    if x["rare"] < 30:
        errors.append("少发言者不到 30 人次")
    elif x["recall"] < b["recall"] + 0.1:
        errors.append("少发言者改善不足 10 个百分点")
    if x["confusion"] > 0.75 * b["confusion"] or x["errors"] > b["errors"]:
        errors.append("短发言改善不足")
    if agreement is None or agreement < 0.99:
        errors.append("稳定性不足或未实测")
    if overhead is None or overhead > 0.15:
        errors.append("完整耗时超限或未实测")
    return errors
