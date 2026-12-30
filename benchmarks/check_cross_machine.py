"""Offline acceptance checks for the cross-machine handoff tasks.

Run python3 -IB benchmarks/check_cross_machine.py . in a trusted Relay checkout.
No model, SSH connection or background service is needed.
"""

import io
import json
import sqlite3
import sys
import tempfile
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(sys.argv[1]).resolve(strict=True)))
from local_mcp import (
    devices,
    dispatch,
    exchange,
    memory_pair,
    memory_service,
    pair,
    remote,
)
from local_mcp.server import invoke
from local_mcp.store import SPACE, Board, Problem


def call(project, *args):
    out = io.StringIO()
    err = io.StringIO()
    with (
        patch.object(sys, "argv", ["relay", "--project", str(project), *map(str, args)]),
        redirect_stdout(out),
        redirect_stderr(err),
    ):
        try:
            pair.main()
        except SystemExit as exc:
            if exc.code not in (0, 1):
                return {}
    return json.loads(out.getvalue()) if out.getvalue() else {}


def new(root, name):
    with closing(Board(root, "owner")) as board:
        invoke(
            board,
            "work_create",
            {"task": name, "goal": "Check receipts", "context": name, "next_step": "Review"},
        )


def conflict(root, check):
    a, b, room = (root / k for k in ["left", "right", "messages"])
    a.mkdir()
    b.mkdir()

    def mem(site, cmd, *args):
        return call(site, "memory", cmd, "notes", *args)

    empty = {"name": "notes", "token": None, "tips": []}
    check("empty-default", mem(a, "conflicts") == empty)
    check("empty-compact", mem(a, "conflicts", "--compact") == empty)
    mem(a, "pair", "--folder", room, "--init")
    mem(b, "pair", "--folder", room)
    versions = {}
    for site, text in [(a, "alpha-brief"), (b, "omega-brief")]:
        new(site, text)
        versions[mem(site, "save", "--task", text)["revision"]] = text
    for site in (a, b, a):
        mem(site, "sync", "--paired")
    full = mem(a, "conflicts")
    check(
        "full-branches",
        {p["revision"]: p["brief"]["context"] for p in full["tips"]} == versions,
    )
    compact = mem(a, "conflicts", "--compact")
    check(
        "response-keys",
        set(compact) == {"tips", "name", "token"} and compact["name"] == "notes",
    )
    check("same-token", full["token"] and compact.get("token") == full["token"])
    check(
        "ordered-revisions-only",
        compact.get("tips") == [{"revision": p["revision"]} for p in full["tips"]],
    )
    check(
        "no-body",
        compact
        and not any(
            t in json.dumps(compact) for t in [*versions.values(), "brief", "format", "parents"]
        ),
    )
    check("unchanged-after", mem(a, "conflicts") == full)
    take = next(rev for rev, value in versions.items() if value == "omega-brief")
    result = mem(a, "resolve", "--expect", compact.get("token", "none"), "--take", take)
    check(
        "resolve-by-token",
        result.get("chosen") == take and mem(a, "export")["brief"]["context"] == "omega-brief",
    )
    check("after-resolution", mem(a, "conflicts", "--compact") == empty)


def pending(root, check):
    def queue(*args):
        return call(root, "queue", *args)

    def brief():
        return queue("list", "--pending")

    node = {
        "host": "workstation",
        "worker": "/opt/relay/worker",
        "timeout": 60,
        "fingerprint": "a" * 64,
    }
    with patch.object(devices, "get", return_value=node):
        check("empty", brief() == {"items": []})
        names = [
            "wrote",
            "theta",
            "done",
            "drop",
            "working",
            "expired",
            "local",
            "ack",
            "late",
        ]
        for key in names:
            new(root, key)
            if key == "local":
                queue("add", key, "--intent", "private")
                continue
            flags = ["--intent", "check", "--expect", "accepted"] if key == "done" else []
            queue("add", key, "--device", "spark", *flags)
        queue("cancel", "drop")
        dispatch._claim(root, "working")
        dispatch._claim(root, "late")
        with closing(Board(root, "owner")) as board:
            board.db.execute("UPDATE relay_jobs SET started=0 WHERE task='late'")
        exchange.revoke(root, "expired")
        for key in ("ack", "done", "wrote"):
            exchange.reply(root, key, exchange.issue(root, key)["id"], "accepted")
        visible = brief()
        rows = visible.get("items", [])
        ids = [row["task"] for row in rows]
        by_id = {row["task"]: row["status"] for row in rows}
        check("ordered-task-ids", ids == ["wrote", "theta", "working", "ack", "late"])
        check("queued", by_id.get("theta") == "queued")
        check("running", by_id.get("working") == "running")
        check("late-uncertain", by_id.get("late") == "uncertain")
        check("arrived-reviews", by_id.get("ack") == by_id.get("wrote") == "review")
        check(
            "no-terminal-or-private",
            visible and not {"done", "drop", "expired", "local"}.intersection(ids),
        )
        full = queue("list")["items"]
        check(
            "full-default",
            [item["task"] for item in full] == names
            and [item["status"] for item in full]
            == [
                "review",
                "queued",
                "checked",
                "cancelled",
                "running",
                "stale",
                "private",
                "review",
                "uncertain",
            ],
        )
        expected = {
            "items": [
                row for row in full if row["status"] in ("review", "queued", "running", "uncertain")
            ]
        }
        check("same-row-schema", visible == expected and brief() == expected)
        check("no-dispatch", not remote._request.called and not remote._dispatch.called)


def profile(root, check):
    def unpaired(site, name="notes"):
        try:
            memory_pair.profile(site, name)
        except Problem as exc:
            return exc.details["error"] == "memory_not_paired"
        return False

    def status(site):
        return call(site, "memory", "service", "notes", "status")

    a, b, c = (root / k for k in ["clean", "empty", "old"])
    for site in (a, b, c):
        site.mkdir()
    with patch.object(memory_service, "manage", return_value={"running": False}):
        check("no-profile", unpaired(a))
        check("unpaired-does-not-initialize", not (a / SPACE).exists())
        result = status(b)
        check(
            "unpaired-status",
            result.get("paired") is False and result.get("sync_report") == "inactive",
        )
        check("status-does-not-initialize", not (b / SPACE).exists())
        new(c, "old-task")
        db = c / SPACE / "workspace.sqlite3"
        initial = db.read_bytes()
        check("missing-table", unpaired(c))
        check("schema-untouched", db.read_bytes() == initial)
        room = root / "paired"
        channel = call(c, "memory", "pair", "notes", "--folder", room, "--init")["channel"]
        with closing(Board(c, "audit", read_only=True)) as board:
            row = dict(board.db.execute("SELECT * FROM memory_pairs WHERE name='notes'").fetchone())
        connect = sqlite3.connect
        with patch.object(sqlite3, "connect", wraps=connect) as connect_spy:
            result = memory_pair.profile(c, "notes")
            check(
                "read-only-connection",
                connect_spy.called
                and all(
                    "mode=ro" in str(arg.args[0]) and arg.kwargs.get("uri")
                    for arg in connect_spy.call_args_list
                ),
            )
        check("complete-profile", result == row and result["channel"] == channel)
        check("unpaired-name", unpaired(c, "another"))
        check(
            "paired-status",
            status(c)
            == {
                "running": False,
                "paired": True,
                "sync_report": "inactive",
                "last_sync": dict.fromkeys(("observed", "state", "reason", "revision")),
            },
        )


if __name__ == "__main__":
    results = {}
    with (
        tempfile.TemporaryDirectory(prefix="relay-blind-") as temp,
        patch.object(remote, "_request", side_effect=RuntimeError("network disabled")),
        patch.object(remote, "_dispatch", side_effect=RuntimeError("dispatch disabled")),
    ):
        for suite in (conflict, pending, profile):
            folder = Path(temp) / suite.__name__
            folder.mkdir()
            results[suite.__name__] = result = {"passed": [], "failed": []}

            def check(key, success, result=result):
                result["passed" if success else "failed"].append(key)

            suite(folder, check)
    print(json.dumps(results, separators=(",", ":")))
    if any(r["failed"] or len(r["passed"]) != 10 for r in results.values()):
        sys.exit(1)
