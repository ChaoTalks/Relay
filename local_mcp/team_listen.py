"""Foreground polling and one locally authorized correction of a verified delivery."""

import json
import re
import time

from local_mcp import memory_sync, server, team, team_agree, team_graph, team_source
from local_mcp.store import Problem, content_id

REPORT = "Relay integration report v1"


def poll(opts, sync, step):
    """Never repeat an action after an uncertain failure. Only idle sync can be retried."""
    if not 0 <= opts.watch <= 86400 or not 1 <= opts.timeout <= 300:
        raise Problem("invalid_wake_timeout")
    start = time.monotonic()
    deadline = float("inf") if opts.listen and not opts.watch else start + opts.watch
    last = None
    while True:
        try:
            sync()
        except Problem as exc:
            if exc.details["error"] not in memory_sync.TRANSIENT or time.monotonic() >= deadline:
                raise
            event, done = {"status": "offline", "reason": exc.details["error"]}, False
        else:
            event, done = step(start)
        if done and getattr(opts, "action", None) == "wake":
            # Never carry a human confirmation over to a later revision.
            return event
        if not opts.listen and (done or time.monotonic() >= deadline):
            return event
        if opts.listen:
            state = {key: val for key, val in event.items() if key != "wait_ms"}
            if done or state != last:
                print(
                    json.dumps(event | {"at_ms": time.time_ns() // 1000000}, ensure_ascii=False),
                    flush=True,
                )
            last = state
            if done:
                start = time.monotonic()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            if opts.listen:
                raise SystemExit(0)
            return event
        delay = 5 if getattr(opts, "git", None) else 1 if opts.ssh else 0.5
        time.sleep(min(delay, remaining))


def location(output, checkout, owners):
    """Accept one pytest --tb=line site in a changed file. Never forward raw errors."""
    if len(output.encode()) >= 131072:
        return None
    sites = set()
    for line in output.splitlines():
        match = re.fullmatch(r"(.+?):([1-9][0-9]{0,6}): [\w.]+(?:Error|Exception)(?::.*)?", line)
        if not match:
            continue
        path = (
            match[1].removeprefix(str(checkout) + "/").removeprefix(str(checkout.resolve()) + "/")
        )
        if path not in owners:
            return None
        sites.add((path, int(match[2])))
    if len(sites) == 1:
        path, number = sites.pop()
        return owners[path], number
    return None


def failure(task, gate, heads, status):
    """Peer data can only describe the failed check, never the tool, edits or command."""
    if status.get(gate, {}).get("phase") != "ready" or status[task]["phase"] != "reported_done":
        return None
    row = heads[gate][0]
    if row["goal"] != REPORT or row["needs"].get(task) != status[task]["revision"]:
        return None
    try:
        data = server.strict_json(row["context"])
    except (ValueError, RecursionError):
        return None
    if (
        not isinstance(data, dict)
        or data.get("result") != "repair"
        or data.get("target") != task
        or not server.valid(data.get("test"), server.KEY["task"])
        or not server.valid(data.get("hint"), server.string(300, "check expectation"))
    ):
        return None
    if "method" in data:
        if "line" in data or len(row["needs"]) != 2:
            return None
        if data["method"] == "agreement":
            if data.get("reason") != "interaction_only" or not team_agree.brief(data.get("plan")):
                return None
            return {k: data[k] for k in ("test", "method", "hint", "plan")}
        if data["method"] != "comparison" or data.get("reason") != "one_regression":
            return None
        return {k: data[k] for k in ("test", "method", "hint")}
    if type(data.get("line")) is not int or not 1 <= data["line"] <= 9999999:
        return None
    return {k: data[k] for k in ("test", "line", "hint")}


def plan_repair(assignment, gate, summary):
    with team._open(assignment.root, assignment.name) as (board, key):
        heads = team._load(board.db, key)
        status = team_graph.describe(heads)
        task = assignment.task
        issue = failure(task, gate, heads, status)
        row = heads[task][0]
        if not issue or row["context"] != summary or (row["check"] or {}).get("status") != "passed":
            return None
        return {
            "action": "repair",
            "revision": row["revision"],
            "gate": heads[gate][0]["revision"],
            "integration_failure": issue,
            "compatibility": status[task].get("compatibility", {}),
            "inputs": {k: status[k]["revision"] for k in row["needs"]},
            "untrusted_inputs": {
                k: {
                    "context": heads[k][0]["context"],
                    "provides": heads[k][0].get("interface", {}).get("provides"),
                }
                for k in row["needs"]
            },
        }


def claim_repair(assignment, gate, plan):
    """Recheck all pins under the same write lock as the local, durable repair budget."""
    task = assignment.task
    with team._open(assignment.root, assignment.name) as (board, key), board.db:
        board.session = assignment.session
        db = board.db
        db.execute("BEGIN IMMEDIATE")
        heads = team._load(db, key)
        team._refresh(board, key, heads)
        status = team_graph.describe(heads)
        if (
            status[task]["revision"] != plan["revision"]
            or status.get(gate, {}).get("revision") != plan["gate"]
            or failure(task, gate, heads, status) != plan["integration_failure"]
        ):
            raise Problem("team_revision_changed")
        inputs = plan["inputs"]
        if any(status[k]["revision"] != rev for k, rev in inputs.items()):
            raise Problem("team_dependency_changed")
        db.execute("""CREATE TABLE IF NOT EXISTS team_repairs(
            room TEXT, task TEXT, inputs TEXT, PRIMARY KEY(room,task,inputs))""")
        if not db.execute(
            "INSERT OR IGNORE INTO team_repairs VALUES(?,?,?)", (key, task, content_id(inputs))
        ).rowcount:
            raise Problem("team_repair_limit")
        version = board._get(task)["version"]
        if not db.execute(
            "UPDATE team_tracks SET needs=?,base_version=?,base_run=? WHERE room=? AND task=? AND revision=? AND stopped=0",
            (
                json.dumps(inputs),
                version,
                team_source.run_id(board, task),
                key,
                task,
                plan["revision"],
            ),
        ).rowcount:
            raise Problem("team_revision_changed")
        result = board._change(
            "work_claim", {"task": task, "version": version}, int(board.clock()), team_rebase=True
        )
        team._refresh(board, key, heads)
        assignment.claim = (result["version"], inputs)
        # The report goes stale as soon as we revise our own task. Other services
        # must nevertheless remain on the exact deliveries tested by this report.
        assignment.siblings = {k: v for k, v in heads[gate][0]["needs"].items() if k != task}
        assignment.gate = (gate, plan["gate"])
