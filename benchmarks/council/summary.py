"""Recompute alert, grounded evidence, review and timing metrics without calling models."""

import argparse
import json
import random
from pathlib import Path
from statistics import mean, median

ARMS = {
    "vote": ("decision",),
    "examples": ("cases",),
    "formal": ("policy",),
    "ordinary": ("decision", "cases"),
    "vote+formal": ("decision", "policy"),
    "add-on": ("decision", "cases", "policy"),
}


def flags(item, arm):
    methods = [item[key] for key in ARMS[arm]]
    alert = any(x["status"] == "alert" for x in methods)
    inspect = any(x["status"] == "inspect" for x in methods)
    return {
        "alert": alert,
        "grounded": any(x.get("grounded", False) for x in methods),
        "deferred": inspect and not alert,
        "review": alert or inspect,
    }


def wall(item, arm):
    return sum(item[s]["pair_ms"] + item[s]["check_ms"] for s in ARMS[arm]) / 1000


def paired(values):
    rng = random.Random(104)
    samples = sorted(mean(rng.choices(values, k=len(values))) for _ in range(10000))
    return [round(v, 3) for v in (mean(values), samples[249], samples[9749])]


def score(items, arm):
    rows = [(x["positive"], flags(x, arm)) for x in items]
    seconds = [wall(x, arm) for x in items]
    return {
        "tp": sum(y and f["alert"] for y, f in rows),
        "grounded": sum(y and f["grounded"] for y, f in rows),
        "miss": sum(y and not f["alert"] for y, f in rows),
        "fp": sum(not y and f["alert"] for y, f in rows),
        "deferred": sum(f["deferred"] for _, f in rows),
        "deferred_negative": sum(not y and f["deferred"] for y, f in rows),
        "review": sum(f["review"] for _, f in rows),
        "seconds": round(sum(seconds), 3),
        "median_s": round(median(seconds), 3),
    }


def report(doc):
    items = list(doc["results"].values())
    same = [x for x in items if x["decision"]["status"] == "clear"]
    out = {
        "n": len(items),
        "positive": sum(x["positive"] for x in items),
        "same_vote": len(same),
        "same_vote_positive": sum(x["positive"] for x in same),
        "arms": {a: score(items, a) for a in ARMS},
        "same_vote_arms": {a: score(same, a) for a in ARMS} if same else {},
    }
    out["paired_delta_95"] = {
        "addon_recall": paired(
            [
                int(flags(x, "add-on")["alert"]) - int(flags(x, "ordinary")["alert"])
                for x in items
                if x["positive"]
            ]
        ),
        "addon_grounded": paired(
            [
                int(flags(x, "add-on")["grounded"]) - int(flags(x, "ordinary")["grounded"])
                for x in items
                if x["positive"]
            ]
        ),
        "addon_seconds": paired([wall(x, "formal") for x in items]),
        "solver_over_python_seconds": paired(
            [(x["policy"]["check_ms"] - x["policy"]["python_ms"]) / 1000 for x in items]
        ),
    }
    out["history_count"] = sum(x["histories"] for x in items)
    out["formal_model"] = {}
    for model in ("codex", "qwen"):

        def fidelity(row, model=model):
            return next(
                n
                for k, n in row["policy"]["exact_histories"].items()
                if (k == row["mac"]) == (model == "codex")
            )

        out["formal_model"][model] = {
            "valid": sum(fidelity(x) is not None for x in items),
            "exact_requirements": sum(fidelity(x) == x["histories"] for x in items),
            "exact_histories": sum(fidelity(x) or 0 for x in items),
        }
    out["shared_wrong_histories"] = sum(x["policy"]["shared_wrong_histories"] or 0 for x in items)
    out["python_disagreements"] = sum(
        x["policy"]["status"] != x["policy"]["python_status"] for x in items
    )
    out["tlc_checked"] = sum(bool(x["policy"].get("checks")) for x in items)
    out["addon_time_s"] = {
        name: round(sum(x["policy"][name] for x in items) / 1000, 3)
        for name in ("pair_ms", "check_ms", "python_ms")
    }
    out["mismatches"] = sum(
        f["positive"] and f["policy"]["status"] == "alert" and not f["policy"]["grounded"]
        for f in items
    )
    if "grammar" in doc:
        out["decoding"] = {}
        for group in ("results", "grammar"):
            rows = doc[group]

            def qwen(row, key, field, name):
                mac = doc["results"][key]["mac"]
                return next(v for k, v in row[field][name].items() if k != mac)

            out["decoding"][group] = {
                "repeated_inputs": sum(
                    qwen(x, k, "cases", "repeated_inputs") is True for k, x in rows.items()
                ),
                "qwen_exact": sum(
                    qwen(x, k, "policy", "exact_histories") == doc["results"][k]["histories"]
                    for k, x in rows.items()
                ),
            }
            for field in ("cases", "policy"):
                values = [(doc["results"][k]["positive"], x[field]) for k, x in rows.items()]
                out["decoding"][group][field] = {
                    "grounded": sum(bool(x.get("grounded")) for _, x in values),
                    "alerts_on_positive": sum(y and x["status"] == "alert" for y, x in values),
                    "false_alerts": sum(not y and x["status"] == "alert" for y, x in values),
                    "defer": sum(x["status"] == "inspect" for _, x in values),
                }
    if "matched" in doc:
        out["matched"] = {}
        for arm in ARMS:
            pairs = [
                (flags(doc["results"][k], arm), flags(twin, arm))
                for k, twin in doc["matched"].items()
            ]
            out["matched"][arm] = {
                "original_alert": sum(a["alert"] for a, _ in pairs),
                "twin_alert": sum(b["alert"] for _, b in pairs),
                "twin_defer": sum(b["deferred"] for _, b in pairs),
                "grounded_then_clear": sum(a["grounded"] and not b["review"] for a, b in pairs),
            }
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "measurements", nargs="?", type=Path, default=Path(__file__).with_name("measurements.json")
    )
    print(json.dumps(report(json.loads(parser.parse_args().measurements.read_text())), indent=2))
