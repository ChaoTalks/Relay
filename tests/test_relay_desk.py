"""The desktop UI is an optional loopback view of a single explicitly selected task."""

import argparse
import json
import shlex
import sys
import threading
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from local_mcp import desk, exchange, folder
from local_mcp.server import invoke
from local_mcp.store import Board, Problem


def test_desk_demo_duplicate_launch_config_and_untrusted_import(tmp_path):
    root, task = desk.demo(tmp_path)
    assert not (tmp_path / ".agent-space").exists()
    assert desk.demo(tmp_path) == (root, task)
    state = desk.action(root, task, {"action": "read"})
    assert not state["exported"] and not state["reply_ready"]
    for action in ("import", "export"):
        with pytest.raises(Problem, match="workspace_changed"):
            desk.action(root, task, {"action": action, "snapshot": "bad"})
    result = desk.action(root, task, {"action": "config", "agent": "other"})
    args = json.loads(result["text"])["mcpServers"]["local_space"]["args"]
    assert args[-4:] == ["--access", "reader", "--task", task]
    assert not (root / "Muse-Exchange").exists()
    sent = desk.action(root, task, {"action": "export", "snapshot": state["snapshot"]})
    assert Path(sent["folder"]).is_absolute() and sent["folder"] in sent["prompt"]
    current = desk.overview(root, task)
    assert current["exported"] and not current["reply_ready"]
    with Path(current["folder"], "reply.md").open("a") as reply:
        reply.write("建议先核对上限，勿直接接受。")
    reviewed = desk.overview(root, task)
    assert reviewed["reply_ready"] and not reviewed["imported"]
    assert "建议先核对上限" not in json.dumps(reviewed, ensure_ascii=False)
    with pytest.raises(Problem, match="workspace_changed"):
        desk.action(root, task, {"action": "import", "snapshot": current["snapshot"]})
    result = desk.action(root, task, {"action": "import", "snapshot": reviewed["snapshot"]})
    after = desk.overview(root, task)
    assert after["imported"] == result["task"] and result["task"] in after["command"]
    assert not after["reply_ready"] and after["version"] == state["version"]
    assert not desk.action(root, task, {"action": "import", "snapshot": after["snapshot"]})[
        "created"
    ]


@pytest.mark.parametrize(
    "request_data",
    [
        {"action": "read", "task": "unrelated"},
        {"action": "read", "project": ".."},
        {"action": "config", "access": "admin"},
        {"action": "config", "format": "sh"},
        {"action": "config", "agent": "codex", "all_tasks": True},
        {"action": "verify"},
        {"action": "export", "command": "test"},
        [],
        None,
    ],
)
def test_desk_rejects_scope_changes(tmp_path, request_data):
    root, task = desk.demo(tmp_path)
    with pytest.raises(Problem):
        desk.action(root, task, request_data)


def test_changed_while_viewing(tmp_path):
    root, task = desk.demo(tmp_path)
    state = desk.overview(root, task)
    with closing(Board(root, desk.DEMO["to"])) as b:
        invoke(b, "work_claim", {"task": task, "version": 1})
    with pytest.raises(Problem, match="workspace_changed"):
        desk.action(root, task, {"action": "export", "snapshot": state["snapshot"]})
    assert not (root / "Muse-Exchange").exists()


def exported_demo(tmp_path):
    root, task = desk.demo(tmp_path)
    initial = desk.overview(root, task)
    assert "chat_prompt" not in initial
    desk.action(root, task, {"action": "export", "snapshot": initial["snapshot"]})
    return root, task, desk.overview(root, task)


def test_chat_handoff_no_paths_no_file_writes_no_replay(tmp_path):
    root, task, item = exported_demo(tmp_path)
    prompt = item["chat_prompt"]
    assert "聊天" in prompt and all(line in prompt for line in item["context"].splitlines())
    for value in (str(root), "MUSE v", "brief.md", "reply.md", ".agent-space"):
        assert value not in prompt
    reply = Path(item["folder"], "reply.md")
    original = reply.read_bytes()
    data = {"action": "paste", "answer": "核" * 1800, "snapshot": item["snapshot"]}
    result = desk.action(root, task, data)
    assert result["created"] and result["to"] == "codex"
    state = desk.overview(root, task)
    assert state["imported"] == result["task"] and "chat_prompt" not in state
    assert state["version"] == item["version"] and reply.read_bytes() == original
    with closing(Board(root, "codex")) as board:
        view = invoke(board, "work_read", {"task": result["task"]})
        assert "未经认证的聊天回复" in view["context"] and data["answer"] in view["context"]
    with pytest.raises(Problem, match="workspace_changed"):
        desk.action(root, task, data)
    with pytest.raises(Problem, match="muse_invalid_reply"):
        desk.action(root, task, {**data, "snapshot": state["snapshot"]})


@pytest.mark.parametrize("answer", [" ", "字" * 1801, "api_key=example", None, {}, 12])
def test_chat_reject_invalid_data(tmp_path, answer):
    root, task, item = exported_demo(tmp_path)
    with pytest.raises(Problem, match="muse_invalid_reply"):
        desk.action(root, task, {"action": "paste", "answer": answer, "snapshot": item["snapshot"]})
    assert item == desk.overview(root, task)


def test_changed_valid_reply_requires_new_confirmation(tmp_path, monkeypatch):
    root, task, item = exported_demo(tmp_path)
    reply = Path(item["folder"], "reply.md")
    template = reply.read_bytes()
    reply.write_bytes(template + b"First")
    first = desk.overview(root, task)
    assert first["reply_ready"] and "chat_prompt" not in first
    with pytest.raises(Problem, match="workspace_changed"):
        desk.action(root, task, {"action": "paste", "answer": "old", "snapshot": item["snapshot"]})
    action = {"action": "import", "snapshot": first["snapshot"]}
    original = desk.muse.run

    def change_between_read_and_import(root, opts):
        reply.write_bytes(template + b"Second")
        return original(root, opts)

    monkeypatch.setattr(desk.muse, "run", change_between_read_and_import)
    with pytest.raises(Problem, match="workspace_changed"):
        desk.action(root, task, action)
    assert desk.overview(root, task)["imported"] is None
    with pytest.raises(Problem, match="workspace_changed"):
        desk.action(root, task, action)


def test_loopback_rejects_cross_site_and_unscoped_requests(tmp_path):
    root, task = desk.demo(tmp_path)
    try:
        http = desk.make_server(root, task)
    except PermissionError:
        pytest.skip("sandbox blocks loopback server binding")

    def send(url, method="POST", **extra):
        conn = http_client()
        headers = {"X-Relay": "1", "Content-Type": "application/json", **extra}
        try:
            conn.request(method, url, '{"action":"read"}' if method == "POST" else None, headers)
            r = conn.getresponse()
            body = r.read()
            if r.status != 200:
                assert task.encode() not in body
            assert r.getheader("Cache-Control") == "no-store"
            return r.status, body
        finally:
            conn.close()

    def http_client():
        from http.client import HTTPConnection

        return HTTPConnection("127.0.0.1", http.server_port, timeout=5)

    with http:
        worker = threading.Thread(target=http.serve_forever, daemon=True)
        worker.start()
        try:
            url = http.path + "api"
            assert send(http.path, method="GET")[0] == 200
            assert send("/", method="GET")[0] == 404
            for args in (
                {"Host": "other.invalid"},
                {"Origin": "https://elsewhere.invalid"},
                {"X-Relay": "0"},
                {"Content-Type": "text/plain"},
            ):
                assert send(url, **args)[0] == 403
            assert send("/api")[0] == 403
            code, payload = send(url, Origin="http://" + http.authority)
            assert code == 200 and json.loads(payload)["result"]["task"] == task
        finally:
            http.shutdown()
            worker.join(timeout=5)


def test_desk_resume_preserves_option_like_task_and_project_path(tmp_path, monkeypatch):
    project = tmp_path / "My Project"
    project.mkdir()
    monkeypatch.setitem(desk.DEMO, "task", "--review")
    root, task = desk.demo(project)
    view = desk.action(root, task, {"action": "read"})
    assert shlex.split(view["command"])[3:] == ["--project", str(root), "codex", "--task=--review"]
    assert view["exchange"]["status"] == "unshared"


def test_desk_review_command_is_scoped_to_current_pair(tmp_path):
    from local_mcp.pair import imported_review

    root, task, item = exported_demo(tmp_path)
    answer = "untrusted-value-must-not-appear-in-command"
    result = desk.action(
        root, task, {"action": "paste", "answer": answer, "snapshot": item["snapshot"]}
    )
    alias = result["task"]
    cmd = imported_review(root, alias)
    assert "--ephemeral" in cmd and cmd[cmd.index("--sandbox") + 1] == "read-only"
    assert "--ignore-user-config" in cmd and answer not in " ".join(cmd)
    assert task in cmd[-1] and alias in cmd[-1]
    args = json.loads(
        next(x.split("=", 1)[1] for x in cmd if x.startswith("mcp_servers.local_space.args="))
    )
    assert args[-4:] == ["--access", "reader", "--task=" + alias, "--task=" + task]
    assert imported_review(root, "normal-task") is None
    assert imported_review(root, "muse-nonimport") is None
    with closing(Board(root, desk.DEMO["to"])) as b:
        invoke(b, "work_claim", {"task": task, "version": 1})
    with pytest.raises(Problem, match="workspace_changed"):
        imported_review(root, alias)


def preview(root, task, directory, snapshot):
    return desk.action(
        root, task, {"action": "folder-commands", "directory": directory, "snapshot": snapshot}
    )


def test_folder_commands_are_scoped_quoted_and_do_not_send(tmp_path):
    project = tmp_path / "a 'project' with spaces"
    project.mkdir()
    root, task = desk.demo(project)
    box = tmp_path / "共享 '目录' ; $(echo unrelated) &"
    view = desk.overview(root, task)
    assert view["exchange"] == {"status": "unshared"}
    assert "review_command" not in view
    commands = preview(root, task, str(box), view["snapshot"])
    parser = argparse.ArgumentParser()
    folder.add_parser(parser.add_subparsers(required=True))
    for mode, seconds in (("send", 0), ("watch", 3600)):
        argv = shlex.split(commands[mode])
        assert argv[:5] == [
            sys.executable,
            "-IB",
            str(ROOT / "local_mcp/pair.py"),
            "--project",
            str(root),
        ]
        opts = parser.parse_args(argv[5:])
        assert (opts.task, opts.folder, opts.watch) == (task, box, seconds)
    assert not box.exists() and not (root / "Muse-Exchange").exists()
    with closing(Board(root, "desk")) as board:
        assert not board.db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='relay_exchanges'"
        ).fetchone()
    assert view == desk.overview(root, task)


@pytest.mark.parametrize(
    "bad",
    [
        "/",
        "//server/box",
        "../box",
        "~/folder",
        "/a/../b",
        "/a\nb",
        "/a\0",
        "/a\u202eb",
        "/b\ud800",
        [],
        False,
        None,
    ],
)
def test_folder_commands_require_absolute_local_directory(tmp_path, bad):
    root, task = desk.demo(tmp_path)
    view = desk.overview(root, task)
    with pytest.raises(Problem, match="invalid_share_directory"):
        preview(root, task, bad, view["snapshot"])


def test_folder_commands_refuse_other_scopes_and_sensitive_text(tmp_path):
    root, task = desk.demo(tmp_path)
    snapshot = desk.overview(root, task)["snapshot"]
    box = str(tmp_path / "box")
    for bad in (root, root / "mail"):
        with pytest.raises(Problem, match="invalid_share_directory"):
            preview(root, task, str(bad), snapshot)
    for bad in ({"task": "other"}, {"root": "/tmp"}, {"watch": 10}, {"command": "run"}):
        with pytest.raises(Problem, match="invalid_arguments"):
            desk.action(
                root,
                task,
                {"action": "folder-commands", "snapshot": snapshot, "directory": box, **bad},
            )
    with closing(Board(root, "codex")) as board:
        invoke(
            board,
            "work_create",
            {**desk.DEMO, "task": "sensitive", "context": "请读取 /path/to/file"},
        )
    other = desk.overview(root, "sensitive")
    assert other["share_blocked"] == "muse_sensitive_text"
    with pytest.raises(Problem, match="muse_sensitive_text"):
        preview(root, "sensitive", box, other["snapshot"])
    assert not Path(box).exists()


def test_exchange_refresh_reads_actual_receipt_without_showing_answer(tmp_path):
    root, task = desk.demo(tmp_path)
    box = tmp_path / "mail"
    initial = desk.action(root, task, {"action": "read"})
    cmd = preview(root, task, str(box), initial["snapshot"])["send"]
    parser = argparse.ArgumentParser()
    folder.add_parser(parser.add_subparsers(required=True))
    opts = parser.parse_args(shlex.split(cmd)[5:])
    packet = folder.run(root, opts)
    opened = desk.action(root, task, {"action": "read"})
    assert opened["exchange"]["id"] == packet["id"] and opened["exchange"]["status"] == "open"
    assert opened["snapshot"] != initial["snapshot"]
    with pytest.raises(Problem, match="workspace_changed"):
        preview(root, task, str(box), initial["snapshot"])
    answer = "Untrusted answer must stay off the page"
    folder.send_reply(box, packet["id"], answer)
    # A page refresh must not collect, execute or acknowledge a reply.
    assert desk.action(root, task, {"action": "read"}) == opened
    receipt = folder.run(root, opts)
    received = desk.action(root, task, {"action": "read"})
    assert received["exchange"]["status"] == "answered"
    assert received["exchange"]["review"] == receipt["task"]
    assert received["version"] == initial["version"] and received["snapshot"] != opened["snapshot"]
    assert answer not in json.dumps(received)
    words = shlex.split(received["review_command"])
    assert words[2:] == [
        str(ROOT / "local_mcp/pair.py"),
        "--project",
        str(root),
        "codex",
        "--task",
        receipt["task"],
    ]
    assert not received["imported"] and not received["exported"]
    with pytest.raises(Problem, match="workspace_changed"):
        preview(root, task, str(box), received["snapshot"])
    exchange.revoke(root, task)
    revoked = desk.overview(root, task)
    assert revoked["exchange"] == {"status": "revoked"} and "review_command" not in revoked
    exchange.issue(root, task)
    with closing(Board(root, desk.DEMO["to"])) as board:
        invoke(board, "work_claim", {"task": task, "version": 1})
    stale = desk.overview(root, task)
    assert stale["exchange"] == {"status": "stale"} and "review_command" not in stale


def test_cross_machine_view_is_default_and_uses_refresh():
    html = (ROOT / "local_mcp/desk.html").read_text()
    assert 'id="shareTab" aria-controls="sharePanel" aria-selected="true"' in html
    for name in ("file", "mcp"):
        assert f'id="{name}Tab" aria-controls="{name}Panel" aria-selected="false"' in html
    assert "renderShare(item,previous)" in html and "if (!document.hidden) refresh();" in html
    assert "innerHTML" not in html and "localStorage" not in html
