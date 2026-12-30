"""Verify pinned deliveries together and route at most one correction per input set."""

import json
import time
import tomllib
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from local_mcp import (
    memory,
    memory_pair,
    muse,
    server,
    team,
    team_compare,
    team_git,
    team_graph,
    team_listen,
    team_merge,
    team_wake,
)
from local_mcp.store import Board, Problem, content_id, path_key, snapshot


def _require(ok):
    if not ok:
        raise Problem("invalid_integration_config")


def _config(path):
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(65537)
        _require(len(raw) <= 65536)
        cfg = tomllib.loads(raw.decode())
    except (OSError, ValueError, RecursionError):
        raise Problem("invalid_integration_config") from None
    separate = "remote" not in cfg
    keys = {"task", "services", "checks"}
    _require(cfg.keys() == (keys if separate else keys | {"remote"}))
    memory.check_name(cfg["task"])
    _require(separate or isinstance(cfg["remote"], str))
    services = cfg["services"]
    _require(isinstance(services, dict) and 1 <= len(services) <= 8 and cfg["task"] not in services)
    owners = set()
    names = {"integration"}
    for task, spec in services.items():
        memory.check_name(task)
        fields = {"files", "edit"}
        _require(
            isinstance(spec, dict)
            and spec.keys() == (fields | {"repo", "remote"} if separate else fields)
        )
        if separate:
            _require(
                isinstance(spec["repo"], str)
                and Path(spec["repo"]).is_absolute()
                and isinstance(spec["remote"], str)
                and path_key(task) not in names
            )
            names.add(path_key(task))
        for paths in (spec["files"], spec["edit"]):
            _require(isinstance(paths, list))
            team_git._scope(paths)
        editable = {path_key(f) for f in spec["edit"]}
        _require(set(spec["edit"]) <= set(spec["files"]) and (separate or not owners & editable))
        owners.update(editable)
    checks = cfg["checks"]
    _require(isinstance(checks, list) and 1 <= len(checks) <= 16)
    seen = set()
    for check in checks:
        _require(
            isinstance(check, dict)
            and check.keys() - {"compare", "consult"} == {"id", "argv", "hint"}
        )
        if "compare" in check:
            _require(type(check["compare"]) is bool and separate and len(services) == 2)
        memory.check_name(check["id"])
        _require(check["id"] not in seen)
        seen.add(check["id"])
        hint = check["hint"]
        _require(
            server.valid(hint, server.string(300, "expectation"))
            and hint.isprintable()
            and not muse.SENSITIVE.search(hint)
        )
        commands = [check["argv"]]
        if "consult" in check:
            advisors = check["consult"]
            _require(
                check.get("compare") is True
                and isinstance(advisors, dict)
                and advisors.keys() == services.keys()
                and "inspect" not in advisors
            )
            commands.extend(advisors.values())
            # Proposal order matters even when hashing a configuration with sorted keys.
            check["consult"] = list(advisors.items())
        for argv in commands:
            _require(
                isinstance(argv, list)
                and 1 <= len(argv) <= 128
                and all(isinstance(s, str) and "\0" not in s for s in argv)
                and argv[0]
            )
    return cfg


def _targets(root, cfg):
    if "remote" in cfg:
        return team_git.destination(root, cfg["remote"])
    return team_compare.targets(root, cfg["services"])


def _evaluate(root, cfg, base, rows, timeout, retry):
    commits = {}
    scopes = {}
    for task, row in rows.items():
        spec = cfg["services"][task]
        ref = team_git.receive(
            root, cfg["remote"], base, row["revision"], spec["files"], row["digest"]
        )
        commits[task] = ref["commit"]
        scopes[task] = spec["edit"]
    records = []
    result = {"result": "passed", "target": None}
    with team_merge.merged(root, base, commits, scopes) as checkout:
        tree = team_merge.checked_tree(checkout)
        changed = team_git._git(
            checkout, "diff", "--cached", "--name-only", "--no-renames", "-z"
        ).split(b"\0")
        owners = {p: t for t, paths in scopes.items() for p in paths if p.encode() in changed}
        for check in cfg["checks"]:
            begin = time.monotonic()
            code, tail = team_merge.captured_check(checkout, check["argv"], timeout=timeout)
            if team_merge.checked_tree(checkout) != tree:
                raise Problem("integration_inputs_changed")
            records.append({"id": check["id"], "exit": code, "ms": team_wake._elapsed(begin)})
            if code:
                result.update(result="inspect", test=check["id"])
                site = team_listen.location(tail, checkout, owners) if code == 1 else None
                if site and not retry:
                    result.update(result="repair", target=site[0], line=site[1], hint=check["hint"])
                break
    return result, {"commits": commits, "tree": tree, "checks": records}


def _state(board, key, heads, cfg):
    status = team_graph.describe(heads)
    gate = cfg["task"]
    previous = None
    if (
        gate not in heads
        and board.db.execute("SELECT 1 FROM heads WHERE task=?", (gate,)).fetchone()
    ):
        raise Problem("integration_report_conflict")
    if gate in heads:
        track = board.db.execute(
            "SELECT revision FROM team_tracks WHERE room=? AND task=? AND stopped=0", (key, gate)
        ).fetchone()
        row = heads[gate][0]
        if (
            not track
            or track[0] != status[gate]["revision"]
            or row["goal"] != team_listen.REPORT
            or board._get(gate)["actor"] != "relay-team"
        ):
            raise Problem("integration_report_conflict")
        try:
            previous = server.strict_json(row["context"])
        except (ValueError, RecursionError):
            raise Problem("integration_report_conflict") from None
        if not isinstance(previous, dict):
            raise Problem("integration_report_conflict")
    rows = {}
    for task in cfg["services"]:
        if status.get(task, {}).get("phase") != "reported_done":
            continue
        row = heads[task][0]
        if (
            row["context"] == team_wake.GIT_SUMMARY
            and (row["check"] or {}).get("status") == "passed"
        ):
            rows[task] = row
    return rows, previous


def _record(board, key, heads, gate, pins, report):
    """A normal pinned team task, not a fabricated local receipt on the host checkout."""
    now = int(board.clock())
    if gate not in heads:
        board._change(
            "work_create",
            {"task": gate, "goal": team_listen.REPORT, "next_step": "Await review"},
            now,
        )
        team._change(
            board,
            key,
            SimpleNamespace(
                action="track",
                task=gate,
                provides=None,
                accepts=[],
                needs=[f"{task}={rev}" for task, rev in pins.items()],
            ),
            heads,
        )
    else:
        board.db.execute(
            "UPDATE team_tracks SET needs=? WHERE room=? AND task=?", (json.dumps(pins), key, gate)
        )
    claim = board._change(
        "work_claim", {"task": gate, "version": board._get(gate)["version"]}, now, team_rebase=True
    )
    passed = report["result"] == "passed"
    board._change(
        "work_update",
        {
            "task": gate,
            "version": claim["version"],
            "context": json.dumps(report, ensure_ascii=False, separators=(",", ":")),
            "state": "done" if passed else "open",
            "evidence": "Isolated integration checks passed."
            if passed
            else "Isolated integration failed.",
            "next_step": "Review deliveries." if passed else "Inspect integration failure.",
        },
        now,
    )
    team._refresh(board, key, heads)
    row = heads[gate][0]
    if row["state"] != ("done" if passed else "open"):
        raise Problem("integration_report_conflict")
    return row["revision"]


def run(root, opts):
    cfg = _config(opts.config)
    channel = memory_pair.load(root, opts)
    gate = cfg["task"]
    destination = _targets(root, cfg)
    base = team_git._git(root, "rev-parse", "--verify", "HEAD").strip().decode()
    for task, spec in cfg["services"].items():
        repo = root if "remote" in cfg else Path(destination[task][0])
        snapshot(repo, spec["files"])

    def evaluate():
        with team._open(root, opts.name) as (board, key):
            heads = team._load(board.db, key)
            rows, previous = _state(board, key, heads, cfg)
        pending = sorted(cfg["services"].keys() - rows.keys())
        if pending:
            return {"result": "waiting", "pending": pending}, False
        pins = {task: r["revision"] for task, r in rows.items()}
        generation = content_id([base, destination, cfg, {t: r["needs"] for t, r in rows.items()}])
        if (
            previous
            and previous.get("generation") == generation
            and heads[gate][0]["needs"] == pins
        ):
            return {
                "result": "unchanged",
                "prior": previous["result"],
                "revision": heads[gate][0]["revision"],
            }, False
        retry = bool(
            previous
            and previous.get("generation") == generation
            and previous.get("result") in ("repair", "inspect")
        )
        if _targets(root, cfg) != destination:
            raise Problem("git_remote_changed")
        begin = time.monotonic()
        try:
            if "remote" in cfg:
                result, details = _evaluate(root, cfg, base, rows, opts.timeout, retry)
            else:
                result, details = team_compare.evaluate(
                    root, cfg, base, destination, rows, opts.timeout, retry
                )
        except Problem as exc:
            # A replica can lag behind the room. No check has run at this point.
            if (opts.listen or opts.watch) and exc.details["error"] in {
                "git_branch_missing",
                "git_remote_unavailable",
                "git_fetch_failed",
            }:
                return {"result": "waiting", "reason": exc.details["error"]}, False
            raise
        team_wake._sync(root, opts, channel)
        if (
            _targets(root, cfg) != destination
            or team_git._git(root, "rev-parse", "HEAD").strip().decode() != base
        ):
            raise Problem("integration_target_changed")
        with team._open(root, opts.name) as (board, key), board.db:
            board.db.execute("BEGIN IMMEDIATE")
            heads = team._load(board.db, key)
            team._refresh(board, key, heads)
            if _state(board, key, heads, cfg) != (rows, previous):
                return {"result": "superseded"}, False
            revision = _record(
                board,
                key,
                heads,
                gate,
                pins,
                result | {"tree": details["tree"], "generation": generation},
            )
        team_wake._sync(root, opts, channel)
        return result | details | {
            "revision": revision,
            "pins": pins,
            "ms": team_wake._elapsed(begin),
        }, True

    def step(_):
        # Serialize evaluation only. A long-running listener must not block status
        # checks and one-shot invocations during idle polling.
        with (
            closing(Board(root, "relay-team")) as board,
            memory.note_lock(board, ["integration", opts.name, gate]),
        ):
            return evaluate()

    return team_listen.poll(opts, lambda: team_wake._sync(root, opts, channel), step)
