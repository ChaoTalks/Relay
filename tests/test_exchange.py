"""The host is authoritative. All tasks live in isolated temporary projects."""

import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from local_mcp import exchange, muse
from local_mcp.pair import imported_review
from local_mcp.server import invoke
from local_mcp.store import Board, Problem

TASK = "release"
DATA = {
    "task": TASK,
    "goal": "Review the announcement",
    "constraints": "Only claim evidence on hand",
    "context": "One local test",
    "next_step": "Propose wording",
}


@pytest.fixture
def host(tmp_path):
    (tmp_path / "internal.txt").write_text("UNSHARED FILE CONTENT")
    with closing(Board(tmp_path, "owner")) as board:
        invoke(board, "work_create", {**DATA, "files": ["internal.txt"], "context": "OLD HISTORY"})
        invoke(board, "work_claim", {"task": TASK, "version": 1})
        invoke(
            board,
            "work_update",
            {
                "task": TASK,
                "version": 2,
                "state": "open",
                "context": DATA["context"],
                "next_step": DATA["next_step"],
                "evidence": "The test passed",
            },
        )
        yield board


def source(host):
    return invoke(host, "work_read", {"task": TASK})


def test_offer_is_minimal_and_reused_for_one_snapshot(host):
    assert exchange.status(host, TASK) == {"status": "unshared"}
    offered = exchange.issue(host.root, TASK)
    assert offered == exchange.issue(host.root, TASK)
    assert set(offered) == {"id", "version", "status", "brief"}
    assert offered["version"] == 3 and offered["status"] == "open"
    assert re.fullmatch(r"[a-f0-9]{32}", offered["id"])
    assert exchange.read(host.root, TASK, offered["id"]) == offered
    for text in [
        DATA["goal"],
        DATA["context"],
        DATA["constraints"],
        DATA["next_step"],
        "The test passed",
    ]:
        assert text in offered["brief"]
    for text in [
        "internal.txt",
        "OLD HISTORY",
        "UNSHARED FILE CONTENT",
        str(host.root),
        ".agent-space",
        "reply.md",
    ]:
        assert text not in offered["brief"]
    assert source(host)["version"] == 3
    assert exchange.status(host, TASK)["review"] is None


def test_task_pairing_and_replay_do_not_expose_prior_answer(host):
    invoke(host, "work_create", {**DATA, "task": "other"})
    offered = exchange.issue(host.root, TASK)
    other = exchange.issue(host.root, "other")
    assert offered["id"] != other["id"]
    for action in (exchange.read, exchange.reply):
        with pytest.raises(Problem, match="exchange_not_active"):
            action(
                host.root, TASK, other["id"], *(["nonempty"] if action == exchange.reply else [])
            )
    before = source(host)
    token = offered["id"]
    text = "A unique external suggestion"
    record = exchange.reply(host.root, TASK, token, text)
    assert record["created"] and record["task"].startswith("relay-")
    assert exchange.reply(host.root, TASK, token, "  " + text + "\n") == {
        **record,
        "created": False,
    }
    with pytest.raises(Problem, match="reply_conflict"):
        exchange.reply(host.root, TASK, token, "another answer")
    assert source(host) == before
    status = exchange.status(host, TASK)
    assert status["status"] == "answered" and status["review"] == record["task"]
    assert text not in str(status)
    assert exchange.issue(host.root, TASK) == {**offered, "status": "answered"}
    assert exchange.read(host.root, TASK, token) == {**offered, "status": "answered"}
    assert exchange.status(host, "other")["status"] == "open"
    review = invoke(host, "work_read", {"task": record["task"]})
    assert review["to"] == "codex" and review["state"] == "open"
    assert review["context"] == "Unauthenticated external reply\n\n" + text
    assert review["actor"] == "relay-import" and not review["files"] and not review["dependencies"]
    cmd = imported_review(host.root, record["task"])
    assert text not in str(cmd)
    args = json.loads(
        next(x.split("=", 1)[1] for x in cmd if x.startswith("mcp_servers.local_space.args="))
    )
    assert {x for x in args if x.startswith("--task=")} == {
        "--task=" + TASK,
        "--task=" + record["task"],
    }
    assert args[args.index("--access") + 1] == "reader"


@pytest.mark.parametrize("already_answered", [False, True])
def test_revoke_invalidates_remote_and_host_read_paths(host, already_answered):
    key = exchange.issue(host.root, TASK)["id"]
    if already_answered:
        review = exchange.reply(host.root, TASK, key, "Observation")["task"]
    exchange.revoke(host.root, TASK)
    assert exchange.status(host, TASK) == {"status": "revoked"}
    with pytest.raises(Problem, match="exchange_not_active"):
        exchange.read(host.root, TASK, key)
    with pytest.raises(Problem, match="exchange_not_active"):
        exchange.reply(host.root, TASK, key, "Observation")
    if already_answered:
        with pytest.raises(Problem):
            imported_review(host.root, review)
        assert "Observation" in invoke(host, "work_read", {"task": review})["context"]
    new = exchange.issue(host.root, TASK)
    assert new["id"] != key and new["status"] == "open"
    with pytest.raises(Problem, match="exchange_not_active"):
        exchange.reply(host.root, TASK, key, "Late delivery")
    assert exchange.reply(host.root, TASK, new["id"], "Current")["created"]


def test_version_change_stales_previous_offer_even_for_identical_file_bytes(host):
    first = exchange.issue(host.root, TASK)
    invoke(host, "work_claim", {"task": TASK, "version": 3})
    assert exchange.status(host, TASK) == {"status": "stale"}
    with pytest.raises(Problem, match="workspace_changed"):
        exchange.reply(host.root, TASK, first["id"], "late")
    invoke(
        host,
        "work_update",
        {
            "task": TASK,
            "version": 4,
            "state": "open",
            "context": "New result",
            "next_step": "Check independently",
        },
    )
    new = exchange.issue(host.root, TASK)
    assert new["version"] == 5 and new["id"] != first["id"] and "New result" in new["brief"]
    with pytest.raises(Problem, match="exchange_not_active"):
        exchange.read(host.root, TASK, first["id"])


@pytest.mark.parametrize("change", ["drift", "missing", "hold", "unverified"])
def test_no_offer_for_unready_task(host, change):
    task = TASK
    if change == "hold":
        invoke(host, "work_claim", {"task": TASK, "version": 3})
        invoke(
            host,
            "work_update",
            {
                "task": TASK,
                "version": 4,
                "publication": "hold",
                "context": "pending",
                "next_step": "wait",
            },
        )
    elif change == "unverified":
        task = "needs-receipt"
        (host.root / "verify.txt").write_text("candidate")
        invoke(
            host,
            "work_create",
            {**DATA, "task": task, "verification": "required", "files": ["verify.txt"]},
        )
    elif change == "drift":
        (host.root / "internal.txt").write_text("modified")
    else:
        (host.root / "internal.txt").unlink()
    with pytest.raises(Problem, match="muse_source_not_ready"):
        exchange.issue(host.root, task)
    assert exchange.status(host, task) == {"status": "unshared"}


def test_recheck_after_staging_rolls_back_review_if_file_changes(host, monkeypatch):
    offered = exchange.issue(host.root, TASK)
    old_change = Board._change

    def intercept(board, operation, args, now):
        item = old_change(board, operation, args, now)
        if operation == "work_create" and board.actor == "relay-import":
            (host.root / "internal.txt").write_text("replaced during import")
        return item

    monkeypatch.setattr(Board, "_change", intercept)
    with pytest.raises(Problem, match="muse_source_not_ready"):
        exchange.reply(host.root, TASK, offered["id"], "Try to publish")
    assert exchange.status(host, TASK) == {"status": "stale"}
    assert len(invoke(host, "workspace_brief", {})["tasks"]) == 1
    assert not host.db.execute("SELECT 1 FROM relay_exchanges WHERE review IS NOT NULL").fetchone()


@pytest.mark.parametrize(
    "text", ["api_key=not-a-real-secret", "password=example", "/private/place"]
)
def test_decline_sensitive_offer_and_preserve_no_partial_publication(host, text):
    invoke(host, "work_create", {**DATA, "task": "private", "context": text})
    with pytest.raises(Problem, match="muse_sensitive_text"):
        exchange.issue(host.root, "private")
    assert exchange.status(host, "private") == {"status": "unshared"}


@pytest.mark.parametrize(
    "text", [None, 42, "   ", "\x00", "\ud800", "字" * 1801, "password=example", "/path/example"]
)
def test_invalid_external_answer_does_not_use_up_offer(host, text):
    key = exchange.issue(host.root, TASK)["id"]
    with pytest.raises(Problem, match="invalid_reply"):
        exchange.reply(host.root, TASK, key, text)
    assert exchange.status(host, TASK)["status"] == "open"
    assert exchange.reply(host.root, TASK, key, "字" * 1800)["created"]


def test_file_padding_and_direct_reply_length_at_the_limit(host):
    key = exchange.issue(host.root, TASK)["id"]
    text = "字" * 1800
    header = "MUSE v3 " + "a" * 32
    # File framing whitespace is discarded before checking the body length.
    assert muse._answer(f"{header}\r\n{text}\r\n".encode(), header) == text
    with pytest.raises(Problem, match="^invalid_reply$"):
        exchange.reply(host.root, TASK, key, text + "\n")
    assert exchange.reply(host.root, TASK, key, text)["created"]


@pytest.mark.parametrize("same", [True, False])
def test_concurrent_replies_create_one_host_task(host, same):
    key = exchange.issue(host.root, TASK)["id"]
    ready = Barrier(4, timeout=5)

    def respond(index):
        ready.wait()
        try:
            return exchange.reply(host.root, TASK, key, "Consistent" if same else f"Answer {index}")
        except Problem as exc:
            return exc.details

    with ThreadPoolExecutor(max_workers=4) as team:
        results = list(team.map(respond, range(4)))
    assert sum(r.get("created", False) for r in results) == 1
    assert sum(r == {"error": "reply_conflict"} for r in results) == (0 if same else 3)
    assert {r["task"] for r in results if "task" in r} == {exchange.status(host, TASK)["review"]}
    assert len(invoke(host, "workspace_brief", {})["tasks"]) == 2
