"""Generate portable local launches and check their real stdio permissions."""

import argparse
import json
import shlex
import subprocess
import sys
import tomllib
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from local_mcp import connect
from local_mcp.server import PROTOCOLS, SPECS, invoke
from local_mcp.store import Board
from local_mcp.verification import run_check


def options(*args):
    parser = argparse.ArgumentParser()
    connect.add_parser(parser.add_subparsers(dest="cmd", required=True))
    return parser.parse_args(["connect", *args])


def launch(root, *args):
    return subprocess.run(
        [
            sys.executable,
            "-IB",
            str(ROOT / "local_mcp/pair.py"),
            "--project",
            str(root),
            "connect",
            *args,
        ],
        cwd=root.parent,
        capture_output=True,
        encoding="utf-8",
        check=True,
        timeout=20,
    )


def test_formats_roundtrip_without_initializing_project(tmp_path):
    root = tmp_path / """闹市 '한글' "$HOME" \\项目"""
    root.mkdir()
    flags = ["--agent", "muse", "--task", "review-a", "--task", "review-b", "--task", "review-a"]
    cfg = json.loads(connect.run(root, options(*flags)))["mcpServers"]["local_space"]
    toml = connect.run(root, options(*flags, "--format", "codex"))
    command = connect.run(root, options(*flags, "--format", "stdio"))
    assert tomllib.loads(toml)["mcp_servers"]["local_space"] == cfg
    assert shlex.split(command) == [cfg["command"], *cfg["args"]]
    assert cfg["args"][-6:] == ["--access", "reader", "--task", "review-a", "--task", "review-b"]
    assert str(root.resolve()) in cfg["args"]
    assert not list(root.iterdir())


@pytest.mark.parametrize(
    "flags",
    [
        ["--agent", "muse"],
        ["--agent", "muse", "--access", "participant"],
        ["--agent", "muse", "--all"],
        ["--agent", "muse", "--all-tasks", "--task", "demo"],
        ["--agent", "muse", "--task", "../escape"],
        ["--agent", "muse", "--task", "x" * 65],
        ["--agent", "a b", "--all-tasks"],
        ["--agent", "x" * 49, "--all-tasks"],
        ["--all-tasks"],
    ],
)
def test_scope_and_names_must_be_explicit(flags):
    with pytest.raises(SystemExit):
        options(*flags)


@pytest.mark.parametrize(
    ("role", "scope"),
    [
        ("reader", ["--task", "demo"]),
        ("participant", ["--task", "demo"]),
        ("reader", ["--task", "future"]),
        ("participant", ["--all-tasks"]),
    ],
)
def test_actual_scoped_smoke_never_prints_data_or_modifies_tasks(tmp_path, role, scope):
    root = tmp_path / "协作 空间"
    root.mkdir()
    mark = "do-not-print-goal"
    with closing(Board(root, "owner")) as board:
        for key in ("unrelated", "demo"):
            invoke(
                board,
                "work_create",
                {"task": key, "goal": mark, "context": "sensitive", "next_step": "next"},
            )
        before = invoke(board, "workspace_brief", {})
        checked = launch(root, "--agent", "muse", "--access", role, *scope, "--smoke")
        assert before == invoke(board, "workspace_brief", {})
    cfg = json.loads(checked.stdout)["mcpServers"]["local_space"]
    status = json.loads(checked.stderr)
    assert mark not in checked.stdout + checked.stderr
    assert "unrelated" not in checked.stdout + checked.stderr
    assert status["ok"] and status["agent"] == "muse" and status["access"] == role
    expected = {"workspace_brief", "work_read"} if role == "reader" else set(SPECS)
    assert set(status["tools"]) == expected
    assert cfg["args"][-len(scope) :] == scope


def test_reject_oversize_grant_before_printing_a_broken_connection(tmp_path):
    flags = [arg for i in range(129) for arg in ("--task", str(i))]
    with pytest.raises(SystemExit, match="128"):
        connect.run(tmp_path, options("--agent", "muse", *flags))


def session(root, role, visible, *calls):
    scope = [arg for task in visible for arg in ("--task", task)] if visible else ["--all-tasks"]
    opts = options("--agent", "muse", "--access", role, "--format", "stdio", *scope)
    command = connect.run(root, opts)
    requests = [
        {"id": 0, "method": "initialize", "params": {"protocolVersion": PROTOCOLS[0]}},
        {"method": "notifications/initialized"},
        {"id": 1, "method": "tools/list"},
    ]
    for n, (name, args) in enumerate(calls, start=2):
        requests.append(
            {"id": n, "method": "tools/call", "params": {"name": name, "arguments": args}}
        )
    wire = "".join(json.dumps({"jsonrpc": "2.0", **r}) + "\n" for r in requests)
    proc = subprocess.run(
        shlex.split(command),
        input=wire,
        cwd=root.parent,
        text=True,
        capture_output=True,
        check=True,
        timeout=10,
    )
    replies = [json.loads(line) for line in proc.stdout.splitlines()]
    assert [r["id"] for r in replies] == list(range(2 + len(calls)))
    schemas = {t["name"]: t for t in replies[1]["result"]["tools"]}
    out = []
    for reply in replies[2:]:
        r = reply["result"]
        data = json.loads(r["content"][0]["text"])
        assert r["isError"] == ("error" in data)
        out.append(data)
    return schemas, out


NOTE = {"goal": "public", "context": "safe", "next_step": "review"}


@pytest.mark.parametrize("role", ["reader", "participant"])
def test_granted_ids_filter_before_pagination_and_reject_other_tasks(tmp_path, role):
    visible = [f"public{i}" for i in range(23)]
    with closing(Board(tmp_path, "owner")) as board:
        for i in range(70):
            task = visible[i // 3] if i % 3 == 1 else f"unshared{i}"
            invoke(board, "work_create", {"task": task, **NOTE})
    _, (first, deny, write) = session(
        tmp_path,
        role,
        visible,
        ("workspace_brief", {}),
        ("work_read", {"task": "unshared2"}),
        ("work_claim", {"task": "unshared2", "version": 1}),
    )
    assert len(first["tasks"]) == 20 and first["more"]
    assert deny == {"error": "task_out_of_scope"}
    assert write == {"error": "read_only" if role == "reader" else "task_out_of_scope"}
    _, (second,) = session(tmp_path, role, visible, ("workspace_brief", {"after": first["cursor"]}))
    assert len(second["tasks"]) == 3 and not second["more"]
    assert {r["task"] for r in first["tasks"] + second["tasks"]} == set(visible)


@pytest.mark.parametrize("scope", [["shared"], None])
def test_reader_redacts_history_files_and_check_metadata(tmp_path, scope):
    path = tmp_path / "private-path.txt"
    path.write_text("sample")
    with closing(Board(tmp_path, "owner")) as board:
        invoke(
            board,
            "work_create",
            {
                **NOTE,
                "task": "shared",
                "context": "hidden-old-brief",
                "files": [path.name],
                "verification": "required",
            },
        )
        invoke(board, "work_claim", {"task": "shared", "version": 1})
        invoke(
            board,
            "work_update",
            {
                "task": "shared",
                "version": 2,
                "context": "approved",
                "next_step": "review",
                "state": "open",
            },
        )
        assert (
            run_check(board, "shared", [sys.executable, "-I", "-c", "pass"])["status"] == "passed"
        )
    path.write_text("revision")
    schemas, (brief, item, history, claim) = session(
        tmp_path,
        "reader",
        scope,
        ("workspace_brief", {}),
        ("work_read", {"task": "shared"}),
        ("work_read", {"task": "shared", "before": 2}),
        ("work_claim", {"task": "shared", "version": 3}),
    )
    assert set(schemas) == {"work_read", "workspace_brief"}
    assert all(t["annotations"]["readOnlyHint"] for t in schemas.values())
    assert "before" not in schemas["work_read"]["inputSchema"]["properties"]
    assert "project" not in brief
    assert item["files_need_review"] and item["check_status"] == "stale"
    assert item["context"] == "approved"
    assert history == {"error": "history_not_shared"} and claim == {"error": "read_only"}
    for visible in (item, brief["tasks"][0]):
        assert not (
            {
                "history",
                "seq",
                "observed",
                "dependencies",
                "receipt",
                "input_digest",
                "files",
                "missing_files",
                "changed_files",
                "lease_until",
                "owner",
                "mine",
                "at",
            }
            & visible.keys()
        )
        assert "hidden-old-brief" not in json.dumps(visible)
        assert path.name not in json.dumps(visible)
    with closing(Board(tmp_path, "owner")) as board:
        assert invoke(board, "work_read", {"task": "shared"})["version"] == 3


def test_participant_grant_does_not_authorize_rebinding_or_arbitrary_queries(tmp_path):
    with closing(Board(tmp_path, "owner")) as board:
        invoke(board, "work_create", {**NOTE, "task": "private"})
    create = {**NOTE, "context": "earlier-private-state", "task": "shared"}
    update = {"task": "shared", "version": 2, "context": "published", "next_step": "review"}
    schemas, rows = session(
        tmp_path,
        "participant",
        ["shared"],
        ("work_create", {**NOTE, "task": "new"}),
        ("work_create", {**create, "depends_on": ["private"]}),
        ("work_create", {**create, "files": ["private.txt"]}),
        ("work_create", {**create, "verification": "required"}),
        ("work_create", create),
        ("work_claim", {"task": "shared", "version": 1}),
        ("work_update", {**update, "files": ["private.txt"]}),
        ("work_handoff", {**update, "files": [], "to": "codex", "evidence": "ok"}),
        ("work_handoff", {**update, "to": "codex", "evidence": "checked"}),
        ("work_read", {"task": "shared"}),
        ("work_read", {"task": "shared", "before": 3}),
    )
    assert set(schemas) == set(SPECS)
    for schema in schemas.values():
        assert not {"before", "files", "verification"}.intersection(
            schema["inputSchema"]["properties"]
        )
    assert rows[:2] == [{"error": "task_out_of_scope"}] * 2
    assert rows[2:4] == rows[6:8] == [{"error": "scope_change_denied"}] * 2
    assert rows[4]["version"] == 1 and rows[5]["mine"]
    assert rows[8]["to"] == "codex" and rows[9]["version"] == 3
    assert "history" not in rows[9] and "earlier-private-state" not in json.dumps(rows[9])
    assert rows[10] == {"error": "history_not_shared"}


@pytest.mark.parametrize("role", ["reader", "participant"])
def test_unshared_upstream_hidden_on_stale_claim_and_unsafe_path(tmp_path, role):
    path = tmp_path / "unpublished-path.txt"
    path.write_text("v1")
    with closing(Board(tmp_path, "owner")) as b:
        invoke(b, "work_create", {**NOTE, "task": "private-upstream", "files": [path.name]})
        invoke(b, "work_create", {**NOTE, "task": "shared", "depends_on": ["private-upstream"]})
        invoke(b, "work_claim", {"task": "private-upstream", "version": 1})
        path.write_text("v2")
        current = invoke(b, "work_read", {"task": "private-upstream"})
        invoke(
            b,
            "work_update",
            {
                "task": "private-upstream",
                "version": 2,
                "observed": current["observed"],
                "context": "v2",
                "next_step": "review",
            },
        )
        token = invoke(b, "work_read", {"task": "shared"})["review_token"]
    calls = [
        ("work_read", {"task": "shared"}),
        ("work_claim", {"task": "shared", "version": 1, "accept_inputs": token}),
    ]
    _, (item, rejected) = session(tmp_path, role, ["shared"], *calls)
    assert item["dependency_status"] == "review" and "review_token" not in item
    assert not item.get("dependencies")
    assert rejected == {"error": "read_only" if role == "reader" else "unshared_dependencies"}
    path.rename(tmp_path / "saved.txt")
    path.symlink_to("saved.txt")
    _, errors = session(tmp_path, role, ["shared"], *calls)
    assert all(set(r) == {"error"} for r in errors)
    all_output = json.dumps([item, rejected, errors])
    assert "private-upstream" not in all_output and path.name not in all_output


def test_conflicting_file_error_hides_other_task(tmp_path):
    with closing(Board(tmp_path, "sensitive-owner")) as board:
        for task in ("shared", "hidden-job"):
            invoke(board, "work_create", {**NOTE, "task": task, "files": ["internal.txt"]})
        invoke(board, "work_claim", {"task": "hidden-job", "version": 1})
        _, (denied,) = session(
            tmp_path, "participant", ["shared"], ("work_claim", {"task": "shared", "version": 1})
        )
    assert denied == {"error": "file_busy"}


@pytest.mark.parametrize(
    "ids,task",
    [
        ((1, 2, 3), "out-of-scope"),
        ((True, 2, 3), "demo"),
        ((1, 2.0, 3), "demo"),
        ((2, 1, 3), "demo"),
    ],
)
def test_smoke_rejects_wrong_scope_or_ids_without_echoing_server_data(
    tmp_path, monkeypatch, capsys, ids, task
):
    def wrong_response(*args, **kwargs):
        result = [
            {"serverInfo": {"name": "local_space"}, "protocolVersion": PROTOCOLS[0]},
            {"tools": [{"name": "workspace_brief"}, {"name": "work_read"}]},
            {
                "isError": False,
                "content": [
                    {
                        "text": json.dumps(
                            {
                                "agent": "muse",
                                "tasks": [{"task": task, "goal": "private-content"}],
                            }
                        )
                    }
                ],
            },
        ]
        wire = "".join(json.dumps({"id": n, "result": r}) + "\n" for n, r in zip(ids, result))
        return subprocess.CompletedProcess(args, 0, wire, "private-content")

    monkeypatch.setattr(connect.subprocess, "run", wrong_response)
    with pytest.raises(SystemExit, match="check failed") as err:
        connect.run(tmp_path, options("--agent", "muse", "--task", "demo", "--smoke"))
    captured = capsys.readouterr()
    assert not captured.out and not captured.err and "private-content" not in str(err.value)
