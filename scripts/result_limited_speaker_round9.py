"""Keep original frozen results separate from the post-screening acceptance."""
from scripts.limited_speaker_round9 import seal, OUT, load, save
from scripts.report_speaker_round9 import timings
from scripts.speaker_round8_result import paired
from collections import Counter


def result():
    seal()
    prior = load(OUT / "summary.json")
    checks = {key:val for key,val in prior["checks"].items() if key.startswith(
        ("real.", "refresh.", "negatives", "controls", "routing", "control_history", "long.", "quiet."))}
    results = {}
    for phase,count in [("dev",48),("one",96),("two",96),("large",558),("mix5",798),
                        ("confirm4",144),("confirm6",144)]:
        data = load(OUT / (phase+".limited"))
        before, after = data["stats"]
        assert before["total"] == after["total"] == count
        for arm, totals in (("V",before),("candidate",after)):
            for stat in ("hit","total","edits","text"):
                assert sum(r[arm][stat] for r in data["rows"].values()) == totals[stat]
        inactive = [n for n in data["rows"] if not load(OUT/(n+".denseA"))]
        if inactive:
            # Live review bypasses the extended pass if there are no dense spans.
            prior_rows = load(OUT/(phase+".final"))["rows"]
            prior_audit = load(OUT/"audit.json")[phase]["rows"]
            for n in inactive:
                assert prior_rows[n]["V"] == data["rows"][n]["V"]
                data["rows"][n] = prior_rows[n]
                assert all(prior_audit[n][1].get(k,0)<=prior_audit[n][0].get(k,0)
                           for k in ("wrong","wrong_frames","fa"))
                assert prior_audit[n][1].get("correct",0)>=prior_audit[n][0].get("correct",0)
            after = sum((Counter(row["candidate"]) for row in data["rows"].values()),Counter())
            data["stats"][1] = after
            data["ci"] = paired(data["rows"], "candidate")
            # In this corpus the bypassed file has no V2 identities to carry forward.
            assert all(not any(r.values()) for n in inactive for r in prior_audit[n])
            print(phase, "bypass",len(inactive))
        checks[phase+".names"] = data["names_ok"]
        checks[phase+".edits"] = after["edits"] <= before["edits"]
        diff = after["hit"]-before["hit"]
        if phase in ("two","large"):
            checks[phase+".gain"] = 100*diff >= 15*count
        if phase.startswith("confirm"):
            checks[phase+".new"] = data["ci"][0] > 0
        checks[phase+".activity"] = all(n in data["rows"] and
            data["rows"][n]["candidate"] == prior_rows[n]["candidate"] for n in inactive)
        results[phase] = {k:data[k] for k in ("stats","identities","ci")}
        print(phase, before["hit"], after["hit"], count, data["ci"])
    checks["control.quiet"] = all(not load(OUT/(n+".denseA")) for n in load(OUT/"control.json"))
    costs = {k:prior["timing"][k] for k in ["long","quiet"]}
    for kind in ("short","repeat"):
        key = "full-"+kind
        r = timings(key)
        rows = [load(OUT/f"{key}.{i}.cost") for i in [1,2]]
        checks[key+".stable"] = rows[0]["supplement_hash"] == rows[1]["supplement_hash"]
        checks[key+".cost"] = r["overhead"] <= 15
        costs[kind] = r
    failed = [k for k,v in checks.items() if not v]
    print(costs, failed)
    save(OUT/"acceptance.json",dict(results=results,real=prior["refresh"],checks=checks,
                                    timing=costs,failed=failed))


if __name__ == "__main__":
    result()
