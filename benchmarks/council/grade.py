"""Regrade private records locally. Publish only reviewed, non-text measurements."""

import argparse
import json
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import grammar
import matched
import reference
import trial

from formal import policy
from local_mcp import server, team_cases, team_decide
from local_mcp.store import Problem
from scripts import check_council, check_tla


def read(raw):
    try:
        text = raw["text"]
        if isinstance(text, str) and len(text.encode()) <= 4096:
            obj = server.strict_json(text)
            if isinstance(obj, dict):
                return obj
    except (KeyError, ValueError, RecursionError):
        pass
    return {}


def vote(replies):
    choices = {}
    for task, raw in replies.items():
        with patch.object(team_decide, "_call", return_value=raw):
            choices[task] = team_decide._advice(
                task,
                "peer",
                {"question": "", "options": {}, "services": {task: {"consult": [], "concern": ""}}},
            )["choice"]
    values = set(choices.values())
    status = "inspect" if "inspect" in values else "alert" if len(values) > 1 else "clear"
    return {"status": status, "choices": choices}


def cases(replies):
    result = team_cases.combine(replies)
    if result.get("reason") == "conflicting_cases":
        return {"status": "alert"}
    if result["action"] == "drafted":
        return {"status": "clear"}
    return {"status": "inspect", "reason": result["reason"]}


def formal(data, jar=None):
    try:
        if jar is None:
            result = policy.draft(data)
        else:
            with check_tla.verified_jar(jar) as checked:
                result = policy.draft(data, verify=lambda *a: check_council.verify(checked, *a))
    except Problem as exc:
        return {"status": "inspect", "reason": exc.details["error"]}
    failed = result.get("reason")
    status = (
        "alert" if failed == "conflicting_interpretations" else "inspect" if failed else "clear"
    )
    return {
        "status": status,
        "reason": failed,
        "checks": result.get("tlc"),
        "witness": result.get("witness"),
    }


def check_evidence(truth, trace, values):
    if trace not in truth:
        return {"grounded": False, "outside_domain": True}
    left, right = truth[trace]
    ok = any(
        left[i] != right[i] and (left[i], right[i]) == (values[0][i], values[1][i]) for i in (0, 1)
    )
    return {"grounded": ok, "trace": list(trace)}


def case_evidence(truth, replies):
    # Same order and first conflicting shared input as team_cases.combine.
    left, right = (r["cases"] for r in replies.values())
    index = {row["input"]: row for row in left}
    for b in right:
        a = index.get(b["input"])
        if a and (a["A"], a["B"]) != (b["A"], b["B"]):
            return check_evidence(
                truth, tuple(b["input"].split("\n")), [(row["A"], row["B"]) for row in (a, b)]
            )
    raise ValueError("Conflict not reproducible")


def fidelity(case, proposals, truth):
    scores = {}
    predictions = {}
    for idx, task in enumerate(case["sides"]):
        proposal = proposals[task]
        # Check each side even if the other advisor failed to return a table.
        try:
            policy.validate(
                {k: case[k] for k in ("events", "depth", "question", "options")}
                | {"proposals": dict.fromkeys(case["sides"], proposal)}
            )
        except Problem:
            scores[task] = None
            continue
        labels = {}
        for trace in truth:
            seq = tuple(case["events"].index(e) for e in trace)
            labels[trace] = tuple(policy.observe(proposal[o], seq) for o in ("A", "B"))
        predictions[task] = labels
        scores[task] = sum(labels[t] == truth[t][idx] for t in truth)
    wrong = 0
    if len(predictions) == 2:
        x, y = predictions.values()
        wrong = sum(
            any(x[t][i] == y[t][i] and x[t][i] != a[i] and x[t][i] != b[i] for i in (0, 1))
            for t, (a, b) in truth.items()
        )
    return {
        "exact_histories": scores,
        "shared_wrong_histories": wrong if len(predictions) == 2 else None,
    }


def timed(fn, *args):
    start = perf_counter()
    result = fn(*args)
    return result, round((perf_counter() - start) * 1000, 3)


def repeated_inputs(reply):
    rows = reply.get("cases")
    if not isinstance(rows, list) or not all(
        isinstance(r, dict) and isinstance(r.get("input"), str) for r in rows
    ):
        return None
    return len({r["input"] for r in rows}) < len(rows)


def stage(case, row, truth, jar):
    name = row["stage"]
    start = perf_counter()
    replies = {t: read(row["replies"][t]) for t in case["sides"]}
    parsed = (perf_counter() - start) * 1000
    if name == "decision":
        stat, ms = timed(vote, replies)
    elif name == "cases":
        stat, ms = timed(cases, replies)
        stat["repeated_inputs"] = {t: repeated_inputs(r) for t, r in replies.items()}
        if stat["status"] == "alert":
            stat.update(case_evidence(truth, replies))
    else:
        data = {k: case[k] for k in ("events", "depth", "question", "options")} | {
            "proposals": replies
        }
        direct, fast = timed(formal, data)
        stat, ms = timed(formal, data, jar)
        stat.update(python_ms=round(fast + parsed, 3), python_status=direct["status"])
        witness = stat.pop("witness", None)
        if stat["status"] == "alert":
            values = [
                tuple(witness["predictions"][task][o] for o in ("A", "B")) for task in case["sides"]
            ]
            stat.update(check_evidence(truth, tuple(witness["events"]), values))
        stat.update(fidelity(case, replies, truth))
    stat.update(pair_ms=row["ms"], check_ms=round(ms + parsed, 3))
    for task, result in row["replies"].items():
        stat["codex" if task == row["mac"] else "qwen"] = {
            key: result.get(key)
            for key in ("ms", "input_tokens", "output_tokens", "cached_input_tokens", "error")
        }
    return stat


def grade(directory, jar, extra=None, diagnostic=None):
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest["frozen"] != trial.freeze():
        raise ValueError("Wrong study revision")
    rows = [json.loads(line) for line in (directory / "pairs.jsonl").read_text().splitlines()]
    cases = json.loads((trial.HERE / "briefs.json").read_text())
    results = {}
    for (case, stage_name, tasks), row in zip(trial.plan(cases), rows, strict=True):
        key = case["id"]
        if (row["id"], row["stage"], row["mac"], list(row["replies"])) != (
            key,
            stage_name,
            tasks[0],
            tasks,
        ):
            raise ValueError("Missing, reordered or duplicate pair")
        truth = {
            tr: tuple(reference.labels(key, t, tr) for t in case["sides"])
            for tr in reference.histories(case)
        }
        positive = any(a != b for a, b in truth.values())
        if positive != (key in reference.HISTORICAL | reference.MUTATIONS):
            raise ValueError("Label disagrees with reference")
        origin = (
            "historical" if key in reference.HISTORICAL else "mutation" if positive else "control"
        )
        result = results.setdefault(
            key, {"kind": origin, "positive": positive, "mac": row["mac"], "histories": len(truth)}
        )
        result[stage_name] = stage(case, row, truth, jar)
    manifest["worker"] = json.loads((directory / "worker.json").read_text())
    document = {"manifest": manifest, "results": results}
    if extra:
        pin = json.loads((extra / "manifest.json").read_text())
        if pin != matched.freeze():
            raise ValueError("Wrong matched revision")
        document["matched_sha256"] = pin["matched.py"]
        original = {(r["id"], r["stage"]): r for r in rows}
        changes = [json.loads(line) for line in (extra / "changes.jsonl").read_text().splitlines()]
        twins = {}
        for (case, name, task, mac), item in zip(matched.plan(), changes, strict=True):
            key = case["id"]
            if (key, name, task) != (item["id"], item["stage"], item["task"]):
                raise ValueError("Unmatched control")
            base = original[key, name]
            fixed = next(t for t in case["sides"] if t != task)
            # The amended requirement explicitly adopts the unchanged peer's rule.
            truth = {
                tr: (reference.labels(key, fixed, tr),) * 2 for tr in reference.histories(case)
            }
            row = base | {"replies": base["replies"] | {task: item["reply"]}}
            decision = stage(case, row, truth, jar)
            for field in ("pair_ms", "check_ms", "python_ms", "qwen", "codex"):
                decision.pop(field, None)
            decision["new_call_ms"] = item["reply"]["ms"]
            twin = twins.setdefault(key, {"changed": task, "model": "codex" if mac else "qwen"})
            twin[name] = decision
        document["matched"] = twins
    if diagnostic:
        pin = json.loads((diagnostic / "manifest.json").read_text())
        if pin != grammar.freeze():
            raise ValueError("Wrong diagnostic revision")
        document["grammar_sha256"] = pin["grammar.py"]
        changes = [
            json.loads(line) for line in (diagnostic / "changes.jsonl").read_text().splitlines()
        ]
        original = {(r["id"], r["stage"]): r for r in rows}
        altered = {}
        for (case, name, task), item in zip(grammar.plan(), changes, strict=True):
            key = case["id"]
            if (key, name, task) != (item["id"], item["stage"], item["task"]):
                raise ValueError("Unmatched grammar control")
            base = original[key, name]
            row = base | {"replies": base["replies"] | {task: item["reply"]}}
            truth = {
                tr: tuple(reference.labels(key, t, tr) for t in case["sides"])
                for tr in reference.histories(case)
            }
            decision = stage(case, row, truth, jar)
            for field in ("pair_ms", "check_ms", "python_ms", "qwen", "codex"):
                decision.pop(field, None)
            decision["new_call_ms"] = item["reply"]["ms"]
            altered.setdefault(key, {})[name] = decision
        document["grammar"] = altered
    return document


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("directory", type=Path)
    ap.add_argument("--jar", type=Path, required=True)
    ap.add_argument("--matched", type=Path)
    ap.add_argument("--diagnostic", type=Path)
    opts = ap.parse_args()
    print(json.dumps(grade(opts.directory, opts.jar, opts.matched, opts.diagnostic), indent=2))
