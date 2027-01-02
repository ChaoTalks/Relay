"""Replay reviewed transition tables offline. Optional export reads private runs locally."""

import argparse
import json
from pathlib import Path

import common
import grade
import reference
import trial

from formal import policy
from local_mcp.store import Problem


def scenario(case, proposals):
    return {k: case[k] for k in ("events", "depth", "question", "options")} | {
        "proposals": proposals
    }


def export(directory, plan, pin):
    manifest = json.loads((directory / "manifest.json").read_text())
    if manifest.get("frozen", manifest) != pin:
        raise ValueError("Study revision mismatch")
    records = (directory / "pairs.jsonl").read_text().splitlines()
    out = {}
    for (case, stage, tasks), line in zip(plan, records, strict=True):
        row = json.loads(line)
        key = case["id"]
        if (row["id"], row["stage"], row["mac"], list(row["replies"])) != (
            key,
            stage,
            tasks[0],
            tasks,
        ):
            raise ValueError("Missing, reordered or duplicate pair")
        if stage == "cases":
            continue
        data = out.setdefault(key, {})
        data[stage + "_pair_ms"] = row["ms"]
        replies = {t: grade.read(row["replies"][t]) for t in case["sides"]}
        if stage == "decision":
            data["votes"] = grade.vote(replies)["choices"]
        else:
            try:
                policy.validate(scenario(case, replies))
            except Problem as err:
                data["invalid"] = err.details["error"]
            # A rejected pair may still have a valid side. Never restore an invalid proposal.
            data["rules"] = {}
            for task, proposal in replies.items():
                try:
                    policy.validate(scenario(case, dict.fromkeys(tasks, proposal)))
                except Problem:
                    continue
                data["rules"][task] = proposal | {"assumption": "Omitted for replay."}
    return out


def replay(tables, jar=None):
    items = {}
    briefs = json.loads((trial.HERE / "briefs.json").read_text())
    for case in briefs:
        key = case["id"]
        row = tables["primary"][key]
        truth = {
            t: tuple(reference.labels(key, s, t) for s in case["sides"])
            for t in reference.histories(case)
        }
        if "invalid" in row:
            remaining = {t: row["rules"].get(t) for t in case["sides"]}
            items[key] = {
                "status": "inspect",
                "reason": row["invalid"],
                **grade.fidelity(case, remaining, truth),
            }
            continue
        check = grade.formal(scenario(case, row["rules"]), jar)
        out = {"status": check["status"], **grade.fidelity(case, row["rules"], truth)}
        if check["status"] == "alert":
            witness = check["witness"]
            tr = tuple(witness["events"])
            predictions = [
                tuple(witness["predictions"][s][o] for o in ("A", "B")) for s in case["sides"]
            ]
            out.update(
                grade.check_evidence(truth, tr, predictions),
                predicted=predictions,
                expected=truth[tr],
            )
        items[key] = out
    shared = {}
    for case, stage, _ in common.plan():
        if stage != "policy":
            continue
        key = case["id"]
        row = tables["common"][key]
        edge, _, unsafe, safe, _ = common.PROBES[key]
        item = shared[key] = {"votes": row["votes"], "event": edge, "required": safe}
        if "invalid" in row:
            item.update(status="inspect", reason=row["invalid"])
            continue
        check = grade.formal(scenario(case, row["rules"]), jar)
        if check["status"] == "inspect" and check["reason"] not in (
            "advisor_uncertain",
            "indistinguishable_within_bound",
        ):
            item.update(status="inspect", reason=check["reason"])
            continue
        observed = {t: policy.observe(row["rules"][t]["A"], (0,)) for t in case["sides"]}
        item.update(
            status=check["status"],
            predicted_A=observed,
            shared_unsafe=set(observed.values()) == {unsafe},
        )
        if check["status"] == "alert":
            item["alert_on"] = check["witness"]["events"]
            item["different_options"] = [
                o
                for o in ("A", "B")
                if len({v[o] for v in check["witness"]["predictions"].values()}) > 1
            ]
    return {"primary": items, "common": shared}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jar", type=Path, help="Also run pinned TLC on the valid pairs")
    parser.add_argument("--export", type=Path, nargs=2, metavar=("PRIMARY", "COMMON"))
    parser.add_argument("--tables", type=Path, default=trial.HERE / "tables.json")
    args = parser.parse_args()
    if args.export:
        briefs = json.loads((trial.HERE / "briefs.json").read_text())
        result = {
            "common_sha256": common.freeze()["common.py"],
            "primary": export(args.export[0], trial.plan(briefs), trial.freeze()),
            "common": export(args.export[1], common.plan(), common.freeze()),
        }
    else:
        result = replay(json.loads(args.tables.read_text()), args.jar)
    print(json.dumps(result, indent=2))
