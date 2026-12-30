"""Locked quality gates and deterministic selection. Rates are fractions."""


def assess(s, b):
    safety = []
    quality = []
    if s["precision"] < 0.98:
        safety.append("precision")
    if s["far"] > 0.01:
        safety.append("unknown")
    if s["unknown"] < 300 or not s["accepted"]:
        safety.append("coverage")
    if s["recall"] < b["recall"]:
        safety.append("recall")
    if s["wrong_seconds"] > b["wrong_seconds"]:
        safety.append("wrong_time")
    if s["large"] > 0.85 * b["large"]:
        quality.append("large")
    if s["rare"] < 30 or s["found_rate"] < max(0.85, b["found_rate"]):
        quality.append("rare")
    if s["mae"] > 0.5:
        quality.append("count")
    if not s["zh_words"] or s["word"] > 0.8 * b["word"]:
        quality.append("word")
    if s["stability"] < 0.99:
        quality.append("repeat")
    for k, group in s["sets"].items():
        base = b["sets"][k]
        if group["miss"] > base["miss"] + 0.01:
            quality.append(k + "-miss")
        if k in ["small", "english", "stress", "mix"] and group["der"] > base["der"] + 0.01:
            quality.append(k + "-der")
        if group["wrong_seconds"] > base["wrong_seconds"] or group["far"] > max(0.01, base["far"]):
            safety.append(k + "-naming")
    if s["cross_far"] > 0.01:
        safety.append("cross")
    if s["overhead"] is None or s["overhead"] > 0.15:
        quality.append("time")
    loss = (
        0.35 * s["word"]
        + 0.20 * (1 - s["found_rate"])
        + 0.20 * s["large"]
        + 0.15 * (1 - s["recall"])
        + 0.10 * s["sets"]["english"]["der"]
    )
    return dict(safety=safety, quality=quality, loss=loss)


def choose(rows):
    def key(k):
        x = rows[k]
        return (len(x["safety"]), max(0, x["far"] - 0.01), max(0, 0.98 - x["precision"]), len(x["quality"]))

    group = min(map(key, rows))
    pool = [k for k in rows if key(k) == group]
    best = min(rows[k]["loss"] for k in pool)
    return min(
        (k for k in pool if rows[k]["loss"] <= best + (0.01 if group == (0, 0, 0, 0) else 0)),
        key=lambda k: (rows[k]["models"], rows[k]["envs"], rows[k]["overhead"], rows[k]["memory"], k),
    )
