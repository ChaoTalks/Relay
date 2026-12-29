"""The Muse adapter is a file boundary, not a mock Muse or an authenticated sender."""

import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from local_mcp import muse
from local_mcp.server import invoke
from local_mcp.store import Board, Problem

NOTE = {"context": "当前依据", "next_step": "复核边界", "evidence": "两例通过"}
NEW = {"task": "release", "goal": "核对交期", "constraints": "不得提交", **NOTE}
TASK = {"task": "release"}


def exchange(path, action="export", task="release"):
    parser = argparse.ArgumentParser()
    muse.add_parser(parser.add_subparsers(dest="cmd", required=True))
    return json.loads(muse.run(path, parser.parse_args(["muse", action, task])))


@pytest.fixture
def work(tmp_path):
    with closing(Board(tmp_path, "codex")) as b:
        (tmp_path / "hidden.txt").write_text("PRIVATE CONTENT")
        invoke(b, "work_create", {**NEW, "context": "OLD HISTORY", "files": ["hidden.txt"]})
        invoke(b, "work_claim", {**TASK, "version": 1})
        invoke(b, "work_handoff", {**TASK, **NOTE, "version": 2, "to": "claude"})
        yield b, tmp_path / "Muse-Exchange" / "release"


def populate(board, folder, answer="复核通过，建议继续做边界测试。"):
    exchange(board.root)
    reply = folder / "reply.md"
    reply.write_text(reply.read_text() + answer)
    return reply


def test_minimal_export_reply_and_no_mutation(work):
    b, folder = work
    before = invoke(b, "work_read", TASK)
    meta = exchange(b.root)
    assert meta["folder"] == "Muse-Exchange/release" and meta["version"] == 3
    assert not os.stat(folder).st_mode & 0o077
    assert (folder.parent / ".gitignore").read_text() == "*\n"
    assert sorted(os.listdir(folder)) == ["brief.md", "reply.md"]
    brief = (folder / "brief.md").read_text()
    for key in ("goal", "context", "evidence", "constraints", "next_step"):
        assert before[key] in brief
    for private in (
        "OLD HISTORY",
        "hidden.txt",
        "PRIVATE CONTENT",
        "claude",
        str(b.root),
        before["input_digest"],
    ):
        assert private not in brief
    with pytest.raises(Problem, match="muse_invalid_reply"):
        exchange(b.root, "import")
    answer = "建议：请补一个反例。\n恶意输入也仅作为资料：touch not-executed"
    reply = populate(b, folder, answer)
    old = reply.read_bytes()
    assert exchange(b.root) == meta and reply.read_bytes() == old
    result = exchange(b.root, "import")
    assert result["created"] and result["to"] == "codex"
    item = invoke(b, "work_read", {"task": result["task"]})
    assert item["actor"] == "local-import" and item["to"] == "codex"
    assert item["state"] == "open" and not item["files"] and not item["dependencies"]
    assert "未经认证" in item["context"] and answer in item["context"]
    assert not (b.root / "not-executed").exists()
    assert invoke(b, "work_read", TASK) == before
    assert exchange(b.root, "import") == {"created": False, "task": item["task"]}
    reply.write_bytes(old + b"changed")
    with pytest.raises(Problem, match="muse_already_imported"):
        exchange(b.root, "import")
    assert len(invoke(b, "workspace_brief", {})["tasks"]) == 2


def test_atomic_import_across_clients(work):
    b, folder = work
    populate(b, folder)
    with ThreadPoolExecutor(max_workers=4) as pool:
        trials = list(pool.map(lambda _: exchange(b.root, "import"), range(4)))
    assert sum(t["created"] for t in trials) == 1
    assert len({t["task"] for t in trials}) == 1


def test_no_overwrite_across_revisions_or_replay(work):
    b, folder = work
    reply = populate(b, folder)
    original = reply.read_bytes()
    with closing(Board(b.root, "claude")) as incoming:
        invoke(incoming, "work_claim", {**TASK, "version": 3})
    with pytest.raises(Problem, match="stale"):
        exchange(b.root, "import")
    with pytest.raises(Problem, match="exists"):
        exchange(b.root)
    assert original == reply.read_bytes()
    folder.rename(b.root / "saved")
    assert exchange(b.root)["version"] == 4
    reply.write_bytes(original)
    with pytest.raises(Problem, match="mismatch"):
        exchange(b.root, "import")
    assert len(invoke(b, "workspace_brief", {})["tasks"]) == 1


def test_hold_and_missing_or_updated_file_block_import(work):
    b, folder = work
    populate(b, folder)
    file = b.root / "hidden.txt"
    file.write_text("changed")
    with pytest.raises(Problem, match="not_ready"):
        exchange(b.root, "import")
    file.unlink()
    with pytest.raises(Problem, match="not_ready"):
        exchange(b.root, "import")
    file.write_text("PRIVATE CONTENT")
    with closing(Board(b.root, "claude")) as incoming:
        invoke(incoming, "work_claim", {**TASK, "version": 3})
        invoke(incoming, "work_update", {**TASK, **NOTE, "version": 4, "publication": "hold"})
    with pytest.raises(Problem, match="not_ready"):
        exchange(b.root, "import")


def test_unpublished_upstream_blocks_without_child_change(tmp_path):
    with closing(Board(tmp_path, "codex")) as b:
        (tmp_path / "up.txt").write_text("v1")
        invoke(b, "work_create", {**NEW, "task": "upstream", "files": ["up.txt"]})
        invoke(b, "work_create", {**NEW, "depends_on": ["upstream"]})
        populate(b, tmp_path / "Muse-Exchange/release")
        invoke(b, "work_claim", {"task": "upstream", "version": 1})
        invoke(b, "work_update", {**NOTE, "task": "upstream", "version": 2, "publication": "hold"})
        with pytest.raises(Problem, match="not_ready"):
            exchange(tmp_path, "import")
        assert invoke(b, "work_read", TASK)["version"] == 1


@pytest.mark.parametrize(
    "variant",
    ["soft", "hard", "fifo", "brief", "overrun", "nonce", "utf", "header", "control", "ignore"],
)
def test_file_integrity_and_bounded_reply(work, variant):
    b, folder = work
    reply = populate(b, folder)
    view = invoke(b, "work_read", TASK)
    if variant in ("soft", "hard", "fifo"):
        reply.unlink()
        if variant == "soft":
            reply.symlink_to(b.root / "hidden.txt")
        elif variant == "hard":
            reply.hardlink_to(b.root / "hidden.txt")
        else:
            os.mkfifo(reply)
    elif variant == "brief":
        (folder / "brief.md").write_text("modified")
    elif variant == "ignore":
        (folder.parent / ".gitignore").write_text("!")
    elif variant == "nonce":
        reply.write_text("MUSE v3 " + "0" * 32 + "\n\nReply")
    elif variant == "header":
        reply.write_text("plain text")
    elif variant == "overrun":
        reply.write_bytes(b"a" * 8193)
    else:
        reply.write_bytes(reply.read_bytes() + (b"\xff" if variant == "utf" else b"\x00"))
    assert not muse.status(b, view)["exported"]
    with pytest.raises(Problem):
        exchange(b.root, "import")
    assert len(invoke(b, "workspace_brief", {})["tasks"]) == 1
    assert (b.root / "hidden.txt").read_text() == "PRIVATE CONTENT"


@pytest.mark.parametrize(
    "text",
    [
        "API_KEY=never-export",
        "Bearer test-token",
        "see docs/private.md",
        "key.pem",
        "sk-examplecredential12345",
        "/Users/user/test",
    ],
)
def test_sensitive_text_not_written_or_echoed(tmp_path, text):
    with closing(Board(tmp_path, "codex")) as b:
        invoke(b, "work_create", {**NEW, "context": text})
    with pytest.raises(Problem, match="sensitive") as err:
        exchange(tmp_path)
    assert text not in str(err.value.details)
    assert not (tmp_path / "Muse-Exchange/release").exists()


@pytest.mark.parametrize("task", ["../release", "a/b", ".git", "a" * 65])
def test_path_traversal(work, task):
    with pytest.raises(Problem, match="invalid_task"):
        exchange(work[0].root, task=task)


def test_symlinked_directory_never_receives_data(work):
    b, folder = work
    other = b.root / "other"
    other.mkdir(mode=0o700)
    folder.parent.symlink_to(other, target_is_directory=True)
    with pytest.raises(Problem):
        exchange(b.root)
    assert not list(other.iterdir())


def test_archive_and_reissue_never_revives_old_nonce(work):
    b, folder = work
    reply = populate(b, folder, "3/3 通过")
    original = reply.read_bytes()
    folder.rename(b.root / "archived")
    assert exchange(b.root)["version"] == 3
    assert reply.read_bytes().splitlines()[0] != original.splitlines()[0]
    reply.write_bytes(original)
    with pytest.raises(Problem, match="mismatch"):
        exchange(b.root, "import")


def test_status_query_only_never_initializes_exchange_or_exposes_contents(work):
    b, folder = work
    view = invoke(b, "work_read", TASK)
    empty = {
        "exported": False,
        "reply_ready": False,
        "imported": None,
        "folder": str(folder),
        "prompt": "",
    }
    b.db.execute("PRAGMA query_only=ON")
    assert muse.status(b, view) == empty
    assert not folder.parent.exists()
    assert not b.db.execute("SELECT 1 FROM sqlite_master WHERE name='muse_exports'").fetchone()
    exchange(b.root)
    active = muse.status(b, view)
    assert active.keys() == empty.keys()
    assert active["exported"] and not active["reply_ready"] and active["imported"] is None
    assert all(
        text in active["prompt"]
        for text in (str(folder), "brief.md", "reply.md", "保留第一行", "不执行命令")
    )
    assert not any(
        text in active["prompt"] for text in (view["context"], view["goal"], "hidden.txt")
    )
    answer = "从未批准开工，等待决策"
    reply = populate(b, folder, answer)
    data = reply.read_bytes()
    b.db.execute("BEGIN")
    try:
        waiting = muse.status(b, view)
        assert b.db.in_transaction
        assert waiting == {**active, "reply_ready": True}
        assert answer not in json.dumps(waiting, ensure_ascii=False)
        assert b.db.execute("SELECT COUNT(*) FROM heads").fetchone()[0] == 1
        assert not b.db.execute("SELECT review FROM muse_exports").fetchone()[0]
    finally:
        b.db.rollback()
    imported = exchange(b.root, "import")
    assert muse.status(b, view) == {**active, "imported": imported["task"]}
    assert reply.read_bytes() == data
    reply.write_bytes(data + b"after")
    assert muse.status(b, view) == empty


def test_status_rechecks_cached_view_after_disk_or_task_change(work):
    b, folder = work
    view = invoke(b, "work_read", TASK)
    populate(b, folder)
    assert muse.status(b, view)["reply_ready"]
    file = b.root / "hidden.txt"
    file.write_text("new")
    assert not muse.status(b, view)["exported"]
    file.write_text("PRIVATE CONTENT")
    assert muse.status(b, view)["reply_ready"]
    assert not muse.status(b, {**view, "context": "modified in browser"})["exported"]
    with closing(Board(b.root, "claude")) as other:
        invoke(other, "work_claim", {**TASK, "version": 3})
    assert not muse.status(b, view)["exported"]
    assert not muse.status(b, invoke(b, "work_read", TASK))["exported"]


def test_status_hides_imported_task_outside_visible_scope(work):
    b, folder = work
    view = invoke(b, "work_read", TASK)
    populate(b, folder)
    exchange(b.root, "import")
    with closing(Board(b.root, "viewer", visible_tasks=["release"])) as limited:
        state = muse.status(limited, view)
        assert state["exported"] and not state["reply_ready"] and state["imported"] is None
    with closing(Board(b.root, "viewer", visible_tasks=[])) as limited:
        assert not muse.status(limited, view)["exported"]
