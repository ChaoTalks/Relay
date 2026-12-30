"""Snapshots use real queue and verification records, with an offline device binding."""

import argparse
import json
import sys
from contextlib import closing

import pytest

from local_mcp import devices, dispatch, exchange, remote, team_source, verification
from local_mcp.server import invoke
from local_mcp.store import Board, Problem

TASK = "wire"


@pytest.fixture
def board(tmp_path, monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("Reading a team snapshot must never contact another device")

    def lookup(root, device, *, verify):
        assert root == tmp_path and device == "isolated" and not verify
        return {"fingerprint": "d" * 64}

    monkeypatch.setattr(devices, "get", lookup)
    monkeypatch.setattr(remote, "_request", offline)
    monkeypatch.setattr(remote, "_dispatch", offline)
    (tmp_path / "api.py").write_text("version = 2")
    with closing(Board(tmp_path, "author", clock=lambda: 100)) as b:
        yield b


def create(board, **fields):
    return invoke(
        board,
        "work_create",
        {
            "task": TASK,
            "files": ["api.py"],
            "goal": "Review the response",
            "context": "Revision two",
            "next_step": "Run the local check",
            **fields,
        },
    )


def queue(board, *args):
    parser = argparse.ArgumentParser()
    dispatch.add_parser(parser.add_subparsers(required=True))
    return dispatch.run(board.root, parser.parse_args(["queue", *args]))


def read(board, **kwargs):
    with closing(Board(board.root, "sync", clock=board.clock, read_only=True)) as b, b.db:
        b.db.execute("BEGIN")
        return team_source.capture(b, TASK, **kwargs)


def check(board, code=0):
    return verification.run_check(board, TASK, [sys.executable, "-I", "-c", f"exit({code})"])


def redacted(result, state):
    assert result["state"] == state
    assert all(not value for key, value in result.items() if key not in ("state", "version"))


def test_exact_local_proof_without_paths_or_commands(board):
    with pytest.raises(Problem, match="not_found"):
        read(board)
    record = create(board, verification="required")
    redacted(read(board), "blocked")
    result = check(board)
    assert read(board) == {
        "version": 1,
        "state": "open",
        "digest": record["input_digest"],
        "goal": record["goal"],
        "context": record["context"],
        "evidence": "",
        "queue": None,
        "reply": None,
        "check": {k: result[k] for k in ("status", "input_digest", "argv_sha256")},
    }
    (board.root / "api.py").write_text("version = 3")
    redacted(read(board), "blocked")


@pytest.mark.parametrize("context", ["Review API.py", "Read personal/data", "password: private"])
def test_sensitive_source_is_withdrawn(board, context):
    create(board, context=context)
    redacted(read(board), "withdrawn")


def test_private_and_held_work_are_redacted(board):
    create(board)
    invoke(board, "work_claim", {"task": TASK, "version": 1})
    assert read(board)["state"] == "active"
    invoke(
        board,
        "work_update",
        {
            "task": TASK,
            "version": 2,
            "state": "open",
            "context": "Editing",
            "next_step": "Wait",
            "publication": "hold",
        },
    )
    redacted(read(board), "blocked")
    queue(board, "add", TASK, "--intent", "private")
    redacted(read(board), "withdrawn")


@pytest.mark.parametrize("answer, status", [("match", "checked"), ("another", "review")])
def test_late_reply_is_validated_without_mutating_queue(board, answer, status):
    create(board)
    queue(board, "add", TASK, "--device", "isolated", "--intent", "check", "--expect", "match")
    assert read(board)["queue"] == "queued"
    offer = exchange.issue(board.root, TASK)
    reply = exchange.reply(board.root, TASK, offer["id"], answer)
    before = tuple(board.db.iterdump())
    result = read(board)
    assert result["queue"] == status
    assert result["reply"] == {"status": status, "review": reply["task"], "text": answer}
    assert "isolated" not in json.dumps(result)
    assert "expected" not in result and "fingerprint" not in result
    assert tuple(board.db.iterdump()) == before
    assert dispatch._get(board, TASK)["status"] == "queued"
    exchange.revoke(board.root, TASK)
    assert read(board)["queue"] == "stale" and read(board)["reply"] is None


def test_reply_rechecks_file_disclosure(board):
    create(board)
    queue(board, "add", TASK, "--device", "isolated")
    exchange.reply(board.root, TASK, exchange.issue(board.root, TASK)["id"], "Check api.py")
    assert read(board)["queue"] == "stale" and read(board)["reply"] is None


@pytest.mark.parametrize("replied", [True, False])
def test_rebinding_invalidates_replies_and_pending_offers(board, monkeypatch, replied):
    create(board)
    queue(board, "add", TASK, "--device", "isolated")
    if replied:
        exchange.reply(board.root, TASK, exchange.issue(board.root, TASK)["id"], "Allowed")
    assert read(board)["queue"] == ("review" if replied else "queued")
    monkeypatch.setattr(devices, "get", lambda *args, **kwargs: {"fingerprint": "a" * 64})
    assert read(board)["queue"] == "stale" and read(board)["reply"] is None


@pytest.mark.parametrize("queued", [False, True])
def test_rebase_requires_fresh_success_and_never_reuses_old_evidence_or_offer(board, queued):
    create(board, evidence="First check")
    if queued:
        queue(board, "add", TASK, "--device", "isolated")
    offer = exchange.issue(board.root, TASK)
    check(board)
    base = {"base_version": 1, "base_run": team_source.run_id(board, TASK)}
    redacted(read(board, **base), "blocked")
    # Even successive checks in the same clock tick have distinct run IDs.
    check(board, 1)
    redacted(read(board, **base), "blocked")
    check(board)
    exchange.reply(board.root, TASK, offer["id"], "Late reply")
    assert read(board)["reply"]["text"] == "Late reply"
    after = read(board, **base)
    assert after["state"] == "open" and after["check"]["status"] == "passed"
    assert after["reply"] is None and after["evidence"] == ""
    invoke(board, "work_claim", {"task": TASK, "version": 1})
    assert read(board, **base)["evidence"] == ""
    invoke(
        board,
        "work_update",
        {
            "task": TASK,
            "version": 2,
            "state": "done",
            "context": "Done",
            "next_step": "Review",
            "evidence": "Second check",
        },
    )
    finished = read(board, **base)
    assert finished["state"] == "done" and finished["evidence"] == "Second check"


@pytest.mark.parametrize("queued", [False, True, "old_job"])
def test_new_offer_on_a_later_checkpoint_remains_available_after_rebase(board, queued):
    create(board)
    base = {"base_version": 1, "base_run": team_source.run_id(board, TASK)}
    if queued == "old_job":
        queue(board, "add", TASK, "--device", "isolated")
    invoke(board, "work_claim", {"task": TASK, "version": 1})
    invoke(
        board,
        "work_update",
        {
            "task": TASK,
            "version": 2,
            "context": "Updated for new contract",
            "evidence": "Same tick",
            "state": "open",
            "next_step": "Review",
        },
    )
    check(board)
    if queued is True:
        queue(board, "add", TASK, "--device", "isolated")
    exchange.reply(board.root, TASK, exchange.issue(board.root, TASK)["id"], "Current reply")
    result = read(board, **base)
    assert result["evidence"] == "Same tick"
    assert result["queue"] == "review"
    assert result["reply"]["text"] == "Current reply"


def test_new_lease_alone_is_not_a_new_contract(board):
    create(board)
    base = {"base_version": 1, "base_run": team_source.run_id(board, TASK)}
    board.clock = lambda: 102
    invoke(board, "work_claim", {"task": TASK, "version": 1})
    check(board)
    queue(board, "add", TASK, "--device", "isolated")
    exchange.reply(board.root, TASK, exchange.issue(board.root, TASK)["id"], "Old requirements")
    assert read(board)["reply"]["text"] == "Old requirements"
    assert read(board, **base)["reply"] is None


def test_folder_offer_requires_a_matching_current_receipt(board):
    create(board)
    offer = exchange.issue(board.root, TASK)
    assert read(board)["queue"] == "queued" and read(board)["reply"] is None
    answer = exchange.reply(board.root, TASK, offer["id"], "Check both cases")
    result = read(board)
    assert result["queue"] == "review"
    assert result["reply"] == {
        "status": "review",
        "review": answer["task"],
        "text": "Check both cases",
    }
    exchange.revoke(board.root, TASK)
    assert read(board)["queue"] == "stale" and read(board)["reply"] is None
    invoke(board, "work_claim", {"task": TASK, "version": 1})
    assert read(board)["queue"] is None and read(board)["reply"] is None


@pytest.mark.parametrize("answer", ["api.py", "Reply"])
def test_folder_reply_is_checked_for_filenames_and_content_drift(board, answer):
    create(board)
    offer = exchange.issue(board.root, TASK)
    exchange.reply(board.root, TASK, offer["id"], answer)
    if answer == "Reply":
        board.db.execute("UPDATE relay_exchanges SET reply_hash = ?", ("b" * 64,))
    result = read(board)
    assert result["queue"] == "stale" and result["reply"] is None


def test_imported_reply_cannot_be_republished_as_a_standalone_task(board):
    create(board)
    offer = exchange.issue(board.root, TASK)
    review = exchange.reply(board.root, TASK, offer["id"], "Untrusted answer")["task"]
    assert read(board)["reply"]["review"] == review
    exchange.revoke(board.root, TASK)
    with closing(Board(board.root, "codex")) as agent:
        invoke(agent, "work_claim", {"task": review, "version": 1})
        with agent.db:
            agent.db.execute("BEGIN")
            redacted(team_source.capture(agent, review), "withdrawn")
