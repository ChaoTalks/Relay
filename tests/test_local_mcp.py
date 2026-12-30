"""Local workspace contract tests. No network, accounts or installed AI clients."""

import json
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from local_mcp import pair
from local_mcp.server import invoke, serve_tools
from local_mcp.store import Board, Problem

NOTE = {"context": "Progress", "next_step": "Review"}
NEW = {**NOTE, "task": "case", "goal": "test", "files": ["api.txt"]}


@pytest.fixture
def team(tmp_path):
    now = [50]
    with ExitStack() as stack:
        clients = [
            stack.enter_context(closing(Board(tmp_path, name, lambda: now[0])))
            for name in ("codex", "claude", "codex")
        ]
        yield (*clients, now)


def read(board):
    return invoke(board, "work_read", {"task": "case"})


def claim(board, rev, **args):
    return invoke(board, "work_claim", {"task": "case", "version": rev, **args})


def update(board, rev, **args):
    return invoke(board, "work_update", {"task": "case", "version": rev, **NOTE, **args})


def test_directed_handoff_and_done(team):
    a, b, other, _ = team
    assert invoke(a, "work_create", NEW)["state"] == "open"
    with pytest.raises(Problem, match="already_exists"):
        invoke(a, "work_create", NEW)
    assert claim(a, 1)["mine"]
    for outsider in (b, other):
        with pytest.raises(Problem, match="busy"):
            claim(outsider, 2)
        with pytest.raises(Problem, match="lease_required"):
            update(outsider, 2)
    params = {"task": "case", "version": 2, **NOTE, "to": "codex", "evidence": "A checked"}
    with pytest.raises(Problem, match="self_handoff"):
        invoke(a, "work_handoff", params)
    params["to"] = "claude"
    assert invoke(a, "work_handoff", params)["owner"] is None
    with pytest.raises(Problem, match="assigned_elsewhere"):
        claim(a, 3)
    assert read(b)["evidence"] == "A checked"
    assert claim(b, 3)["version"] == 4
    with pytest.raises(Problem, match="evidence_required"):
        update(b, 4, state="done")
    assert update(b, 4, state="done", evidence="B verified")["owner"] is None
    with pytest.raises(Problem, match="already_done"):
        claim(a, 5)
    assert [v["version"] for v in read(a)["history"]] == [4, 3, 2, 1]


def test_renew_expire_reclaim_and_stale_writer(team):
    a, b, _, now = team
    invoke(a, "work_create", NEW)
    assert claim(a, 1, ttl_seconds=10)["lease_until"] == 60
    now[0] = 58
    assert claim(a, 2, ttl_seconds=10)["lease_until"] == 68
    now[0] = 68
    assert read(b)["state"] == "open"
    with pytest.raises(Problem, match="lease_required"):
        update(a, 3)
    assert claim(b, 3)["version"] == 4
    with pytest.raises(Problem, match="version_conflict"):
        update(a, 3)
    assert update(b, 4, state="open")["owner"] is None
    assert claim(a, 5)["version"] == 6


def test_scope_overlapping_tasks_and_expansion(team):
    a, b, _, _ = team
    invoke(a, "work_create", NEW)
    invoke(b, "work_create", {**NEW, "task": "second", "files": ["API.txt"]})
    claim(a, 1)
    ident = {"task": "second", "version": 1}
    with pytest.raises(Problem, match="file_busy"):
        invoke(b, "work_claim", ident)
    update(a, 2, files=["other.py"])
    assert invoke(b, "work_claim", ident)["mine"]
    with pytest.raises(Problem, match="file_busy"):
        update(a, 3, files=["other.py", "api.txt"])
    assert read(a)["files"] == ["other.py"]
    with pytest.raises(Problem, match="duplicate_paths"):
        update(a, 3, files=["e\u0301.txt", "É.txt"])


def test_review_exact_contents_and_keep_drift_until_update(team, tmp_path):
    a, b, _, now = team
    path = tmp_path / "api.txt"
    assert invoke(a, "work_create", NEW)["missing_files"] == ["api.txt"]
    path.write_text("secret file contents, never in a tool response")
    snapshot = read(b)
    assert snapshot["changed_files"] == ["api.txt"]
    assert "secret file contents" not in json.dumps(snapshot)
    with pytest.raises(Problem, match="workspace_changed"):
        claim(b, 1)
    path.write_text("revised again")
    with pytest.raises(Problem, match="workspace_changed"):
        claim(b, 1, observed=snapshot["observed"])
    seen = read(b)["observed"]
    assert claim(b, 1, observed=seen, ttl_seconds=10)["changed_files"] == ["api.txt"]
    now[0] += 10
    with pytest.raises(Problem, match="workspace_changed"):
        claim(a, 2)
    claim(a, 2, observed=seen)
    assert not update(a, 3, observed=seen)["changed_files"]
    path.unlink()
    with pytest.raises(Problem, match="workspace_changed"):
        update(a, 4, files=[])
    assert read(a)["missing_files"] == ["api.txt"]


@pytest.mark.parametrize(
    "name", ["../file", ".env", "dir/.git/config", "/tmp/file", "a.key", "a\\b"]
)
def test_unsafe_reference(team, name):
    with pytest.raises(Problem, match="unsafe_reference"):
        invoke(team[0], "work_create", {**NEW, "files": [name]})


def test_links_and_untrusted_storage(tmp_path, team):
    f = tmp_path / "target"
    f.write_text("data")
    (tmp_path / "link").symlink_to(f)
    (tmp_path / "subdir").symlink_to(tmp_path, target_is_directory=True)
    (tmp_path / "alias").hardlink_to(f)
    for name in ["link", "subdir/target", "alias"]:
        with pytest.raises(Problem, match="(unsafe|unsupported)_reference"):
            invoke(team[0], "work_create", {**NEW, "files": [name]})
    project = tmp_path / "other"
    project.mkdir()
    (project / ".agent-space").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match="private"):
        Board(project, "other")


def test_projects_and_pagination(tmp_path, team):
    a, b, _, _ = team
    sub = tmp_path / "sub"
    sub.mkdir()
    invoke(a, "work_create", NEW)
    with closing(Board(sub, "codex")) as isolated, pytest.raises(Problem, match="not_found"):
        read(isolated)
    for i in range(20):
        invoke(a, "work_create", {**NEW, "task": str(i)})
    first = invoke(b, "workspace_brief", {})
    assert len(first["tasks"]) == first["cursor"] == 20 and first["more"]
    second = invoke(b, "workspace_brief", {"after": 20})
    assert not second["more"] and second["tasks"][0]["task"] == "19"
    claim(a, 1)
    for v in range(2, 8):
        update(a, v)
    changes = invoke(b, "workspace_brief", {"after": second["cursor"]})
    assert [t["version"] for t in changes["tasks"]] == [8]
    current = read(b)
    assert current["more_before"] == 3
    history = invoke(b, "work_read", {"task": "case", "before": 3})
    assert [t["version"] for t in history["history"]] == [2, 1]


@pytest.mark.parametrize(
    "version,before,prior,more",
    [
        (1, 2, [], None),
        (6, 2**53 - 1, [5, 4, 3, 2, 1], None),
        (7, 8, [6, 5, 4, 3, 2], 2),
        (8, 7, [6, 5, 4, 3, 2], 2),
        (8, 1, [], None),
    ],
)
def test_history_never_repeats_the_current_version(team, version, before, prior, more):
    writer, reader, *_ = team
    invoke(writer, "work_create", NEW)
    for rev in range(1, version):
        claim(writer, rev)
    item = invoke(reader, "work_read", {"task": "case", "before": before})
    assert item["version"] == version
    assert [row["version"] for row in item["history"]] == prior
    assert item["more_before"] == more


def test_cli_read_history(tmp_path, team, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    writer = team[0]
    invoke(writer, "work_create", NEW)
    for rev in range(1, 8):
        claim(writer, rev)

    def page(*args):
        monkeypatch.setattr(sys, "argv", ["relay", "read", "case", *args])
        pair.main()
        item = json.loads(capsys.readouterr().out)
        assert item["version"] == 8
        return [row["version"] for row in item["history"]], item["more_before"]

    assert page() == ([7, 6, 5, 4, 3], 3)
    assert page("--before", "7") == ([6, 5, 4, 3, 2], 2)
    assert page("--before", "2") == ([1], None)
    assert page("--before", "1") == ([], None)
    assert page("--before", str(2**53 - 1)) == page()
    for invalid in ("0", str(2**53), "abc"):
        with pytest.raises(SystemExit) as error:
            page("--before", invalid)
        assert error.value.code == 2


def test_concurrent_cold_boot_and_one_winner(tmp_path):
    gate = threading.Barrier(4, timeout=10)

    def attempt(i):
        gate.wait()
        with closing(Board(tmp_path, f"worker{i}")) as board:
            try:
                invoke(board, "work_create", NEW)
            except Problem as err:
                assert err.details["error"] == "already_exists"
            gate.wait()
            try:
                return claim(board, 1)["mine"]
            except Problem as err:
                assert err.details["error"] == "version_conflict"
                return False

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(attempt, range(4))) == 1
    assert (tmp_path / ".agent-space/.gitignore").read_text() == "*\n"


@pytest.mark.parametrize(
    "invalid", [{"version": True}, {"task": ""}, {"ttl_seconds": 9}, {"agent": "spoof"}]
)
def test_reject_unknown_or_invalid_fields(team, invalid):
    with pytest.raises(Problem, match="invalid_"):
        invoke(team[0], "work_claim", {"task": "case", "version": 1, **invalid})


def test_stdio_contract(tmp_path):
    cfg = pair.config(tmp_path, "codex")
    calls = [
        {"id": 0, "method": "tools/list"},
        {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        {"id": 3, "method": "tools/call", "params": {"name": "work_create", "arguments": NEW}},
        {"id": 4, "method": "tools/call", "params": {"name": "work_read", "arguments": {}}},
        {"id": 5, "method": "tools/call", "params": {"name": "bad"}},
        {"id": False, "method": "ping"},
        {"id": 6, "method": "ping"},
    ]
    wire = "bad json\n" + "".join(json.dumps({"jsonrpc": "2.0", **c}) + "\n" for c in calls)
    result = subprocess.run(
        [cfg["command"], *cfg["args"]],
        input=wire,
        text=True,
        capture_output=True,
        check=True,
        cwd=tmp_path,
        timeout=10,
    )
    rows = [json.loads(line) for line in result.stdout.splitlines()]
    assert len(rows) == 9
    assert rows[0]["error"]["code"] == -32700
    assert rows[1]["error"]["code"] == -32002
    assert rows[2]["result"]["protocolVersion"] == "2025-06-18"
    assert {tool["name"] for tool in rows[3]["result"]["tools"]} == {
        "workspace_brief",
        "work_read",
        "work_create",
        "work_claim",
        "work_update",
        "work_handoff",
        "work_release",
    }
    assert not rows[4]["result"]["isError"]
    assert all(r["result"]["isError"] for r in rows[5:7])
    assert rows[7]["error"]["code"] == -32600
    assert rows[8]["result"] == {}


def test_stdio_strict_json(monkeypatch):
    initialize = b'{"jsonrpc":"2.0","id":1,"method":"initialize"}'
    tool_call = b'{"jsonrpc":"2.0","id":0,"method":"tools/call","params":'
    invalid = [
        tool_call + b'{"name":"probe"},"id":2}',
        tool_call + rb'{"name":"probe","arguments":{"key":1,"\u006bey":2}}}',
        *(
            tool_call + b'{"name":"probe","arguments":{"key":' + token + b"}}}"
            for token in (b"NaN", b"Infinity", b"-Infinity")
        ),
        tool_call + b'{"name":"\xff"}}',
        (tool_call + b'{"name":"probe"}}').decode().encode("utf-16-le"),
        tool_call,
    ]
    valid = tool_call + '{"name":"probe","arguments":{"key":"进度"}}}'.encode()
    source = BytesIO(b"\n".join([initialize, *invalid, b"[]", valid]) + b"\n")
    output = BytesIO()
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=source))
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(buffer=output))
    calls = []
    serve_tools("test", "", [], lambda name, args: calls.append((name, args)))

    _, *errors, invalid_request, success = map(json.loads, output.getvalue().splitlines())
    assert [(row["id"], row["error"]["code"]) for row in errors] == [(None, -32700)] * len(invalid)
    assert invalid_request["id"] is None
    assert invalid_request["error"]["code"] == -32600
    assert success["id"] == 0
    assert not success["result"]["isError"]
    assert calls == [("probe", {"key": "进度"})]


@pytest.mark.parametrize("agent", ["claude", "codex"])
def test_ephemeral_launch_with_read_only_task(tmp_path, monkeypatch, agent):
    monkeypatch.chdir(tmp_path)
    run = []
    monkeypatch.setattr(sys, "argv", ["pair.py", agent, "--task", "sample-review"])
    monkeypatch.setattr(pair.os, "execvp", lambda _, command: run.extend(command))
    pair.main()
    assert run[0] == agent and str(tmp_path) in " ".join(run)
    assert "sample-review" in run[-1] and "work_read" in run[-1]
    assert ("--mcp-config" if agent == "claude" else "-c") in run
    assert not list(tmp_path.iterdir())
