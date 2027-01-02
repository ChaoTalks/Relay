"""Compare finite TLC state projections with Relay using only synthetic data."""

import json
import re
import tempfile
from contextlib import closing
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from local_mcp import devices, dispatch, exchange, memory_sync, server, team_cases, team_decide
from local_mcp.store import Board, Problem, content_id


def require(ok, detail):
    if not ok:
        raise ValueError(f"Relay/model mismatch: {detail}")


def dispatch_check(rows):
    views = {(row["reply"], json.loads(row["view"])) for row in rows if row["view"] != '"none"'}
    require(views == {("1", "checked"), ("2", "review")}, views)
    require(
        all(
            any(r["phase"] == '"uncertain"' and r["view"] == json.dumps(view) for r in rows)
            for _, view in views
        ),
        "missing late reply",
    )
    for reply, expected in sorted(views):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(devices, "get", return_value={"fingerprint": "a" * 64}),
            closing(Board(Path(tmp), "owner")) as board,
        ):
            root = board.root
            server.invoke(
                board,
                "work_create",
                {"task": "sum", "goal": "Add", "context": "One plus zero", "next_step": "Sum"},
            )
            opts = SimpleNamespace(task="sum", device="worker", intent="check", expect="1")
            dispatch._add(root, opts)
            offer = exchange.status(board, "sum")["id"]
            with patch.object(
                dispatch.remote, "_dispatch", side_effect=Problem("worker_timeout")
            ) as send:
                result = dispatch._process(root, dispatch._claim(root, "sum"), single=True)
                require(send.call_count == 1 and result["status"] == "uncertain", result)
                require(dispatch._claim(root, "sum") is None, "timeout requeued")
            first = exchange.reply(root, "sum", offer, reply)
            repeat = exchange.reply(root, "sum", offer, reply)
            require(not repeat["created"] and first["task"] == repeat["task"], "duplicate receipt")
            try:
                exchange.reply(root, "sum", offer, "other")
            except Problem as exc:
                require(exc.details["error"] == "reply_conflict", exc.details)
            else:
                raise ValueError("Conflicting reply accepted")
            row, _, _, answer = dispatch._read_reply(root, "sum")
            require((row["status"], answer) == (expected, reply), "reply before refresh")
            server.invoke(board, "work_claim", {"task": "sum", "version": 1})
            try:
                dispatch._read_reply(root, "sum")
            except Problem as exc:
                require(exc.details["error"] == "workspace_changed", exc.details)
            else:
                raise ValueError("Stale reply visible")
    return {"receipt_classes": len(views)}


def sync_check(rows):
    # Reconstruct what each site has received, without using the model's heads.
    parents = {1: [], 2: [1], 3: [], 4: [1, 3], 5: [1, 2, 3], 6: [1, 2, 3, 4]}
    inputs = set()
    for row in rows:
        published = [int(n) for n in re.findall(r"\d+", row["sent"])]
        counts = json.loads("[" + row["copies"][2:-2] + "]")
        tips = re.findall(r"\{([\d, ]+)\}", row["tips"])
        require(len(tips) == 2 and len(counts) == 6, row)
        for left, tip in zip((True, False), tips):
            packets = []
            for n in published:
                copies = 1 if left == (n <= 2) else counts[n - 1]
                packets.extend([{"revision": n, "parents": parents[n]}] * copies)
            actual = tuple(p["revision"] for p in memory_sync._heads(packets))
            require(actual == tuple(map(int, tip.split(","))), (packets, tip))
            inputs.add(tuple(p["revision"] for p in packets))
    for end in ("<<5, 5>>", "<<6, 6>>"):
        require(any(r["current"] == end for r in rows), f"unreachable resolution {end}")
    return {"site_packet_sets_with_duplicates": len(inputs)}


KINDS = ("ok", "unknown", "failed", "wrongCases", "wrongBranch", "stale")


def council_check(rows):
    pairs = {}
    for row in rows:
        action = json.loads(row["delivery"])
        if action != "waiting":
            pair = tuple(json.loads("[" + row["replies"][2:-2] + "]"))
            require(pairs.setdefault(pair, action) == action, pair)
    require(pairs.keys() == set(product(KINDS, repeat=2)), "missing receipt pair")
    for end in ('"passed"', '"failed"', '"superseded"'):
        require(any(r["joint"] == end for r in rows), f"unreachable integration result {end}")
    cases = [{"id": "one", "input": "x", "A": "x", "B": False}]
    tasks = ("web", "export")
    config = {
        "cases": cases,
        "question": "Keep x?",
        "options": {"A": "Keep", "B": "Drop"},
        "services": {t: {"wake": t} for t in tasks},
    }
    opts = SimpleNamespace(name="room", choose=None, confirm=None, config=None, draft_cases=False)
    replies = {}

    def peer(task, data, *, applying=False):
        if not applying:
            return {
                "name": "room",
                "task": task,
                "action": "awaiting_confirmation",
                "launched": False,
                "operation": "adapt",
                "decision_stdin": True,
                "cases_digest": content_id(cases),
                "inputs": {"orders": "b" * 64},
                "expect": "c" * 64,
                "revision": "d" * 64,
                "edit": ["schema"],
                "remote": "origin",
                "base": "a" * 40,
                "attempts": 1,
            }
        require(data["confirm"] == "c" * 64 and data["choice"] == "A", "missing confirmation")
        kind = replies[task]
        if kind == "unknown":
            return {"action": "inspect"}
        return {
            "task": task,
            "action": "adapt",
            "launched": True,
            "phase": "reported_done",
            "sync": "stale" if kind == "stale" else "current",
            "revision": "e" * 64,
            "check": "failed" if kind == "failed" else "passed",
            "acceptance": content_id(
                team_cases.select(cases, "B" if kind == "wrongCases" else "A")
            ),
            "git": {
                "branch": "other" if kind == "wrongBranch" else "codex/relay-" + "e" * 64,
                "base": "a" * 40,
                "commit": "f" * 40,
            },
        }

    with (
        patch.object(team_decide, "_config", return_value=config),
        patch.object(team_decide, "_advice", return_value={"choice": "A"}),
        patch.object(team_decide, "_call", peer),
    ):
        preview = team_decide.run(opts)
        require(
            preview["status"] == "agree" and preview["action"] == "awaiting_confirmation",
            "agreement bypassed confirmation",
        )
        opts.choose, opts.confirm = "A", preview["expect"]
        for pair, expected in sorted(pairs.items()):
            replies = dict(zip(tasks, pair))
            require(team_decide.run(opts)["action"] == expected, pair)
        config["question"] = "Keep y?"
        try:
            team_decide.run(opts)
        except Problem as exc:
            require(exc.details["error"] == "team_confirmation_changed", exc.details)
        else:
            raise ValueError("Stale approval accepted")
    return {"receipt_pairs": len(pairs), "delivered": list(pairs.values()).count("delivered")}


CHECKS = {"Dispatch": dispatch_check, "Sync": sync_check, "Council": council_check}
