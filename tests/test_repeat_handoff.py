"""Independent acceptance contracts for repeated reviews of the same implementation."""

import sys
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_mcp import exchange, folder, muse, pair, verification
from local_mcp.server import invoke
from local_mcp.store import Board, Problem

# Fixed before sampling. The source and follow-up prompts have no access to these tests.
EXPECTED = {
    "offer_lease": ["stale", "workspace_changed", "open", "exchange_not_active"],
    "offer_revoke": ["revoked", "invalid_reply", "id_changed", "created", "answered"],
    "offer_restore": ["stale", "muse_source_not_ready", "answered", "reused", "reply_conflict"],
    "mail_preview": ["hidden", "folder_invalid_packet", "folder_conflict", "listed", "created"],
    "mail_padding": ["created", "reused", "folder_conflict", "created", "reused"],
    "mail_integrity": ["hidden", "folder_conflict", "folder_invalid_packet", "created", "reused"],
    "chain_hold": ["hold", "upstream_blocked", "wait", "muse_source_not_ready", "current"],
    "chain_repin": ["review", "upstream_review", "unpublished", "review", "muse_source_not_ready"],
    "chain_diamond": ["missing+unpublished", "B+C", "wait", "digest_kept", "current"],
    "check_done": ["failed", "recheck", "muse_source_not_ready", "passed", "current"],
    "check_drift": ["stale", "review", "stale", "ready", "current"],
    "check_recover": ["passed", "verification_requires_files", "stale", "passed", "ready"],
}

BRIEF = {"context": "Review the batch", "next_step": "Check the limits"}


def _create(board, task="A", *parents, required=False):
    path = board.root / f"{task}.txt"
    path.write_text("original")
    return invoke(
        board,
        "work_create",
        {
            **BRIEF,
            "goal": "Verify the export",
            "task": task,
            "files": [path.name],
            "depends_on": list(parents),
            "verification": "required" if required else "optional",
        },
    )


def _read(board, task="A"):
    return invoke(board, "work_read", {"task": task})


def _transition(board, method, task="A", **changes):
    version = _read(board, task)["version"]
    return invoke(board, method, {"task": task, "version": version, **changes})


def _error(fn, *args, **kwargs):
    with pytest.raises(Problem) as exc:
        fn(*args, **kwargs)
    return exc.value.details["error"]


def _event(receipt):
    assert type(receipt["created"]) is bool
    return "created" if receipt["created"] else "reused"


def _answered(board):
    _create(board)
    key = exchange.issue(board.root, "A")["id"]
    result = exchange.reply(board.root, "A", key, "ok")
    assert result["created"] and _read(board, result["task"])["context"].endswith("\n\nok")
    return key, result["task"]


def _offer_lease(board):
    key, review = _answered(board)
    before = _read(board)
    _transition(board, "work_claim")
    _transition(board, "work_release")
    after = _read(board)
    assert after["version"] == 3 and before["input_digest"] == after["input_digest"]
    state = exchange.status(board, "A")
    retry = _error(exchange.reply, board.root, "A", key, "ok")
    new = exchange.issue(board.root, "A")
    assert new["id"] != key and new["version"] == 3
    assert exchange.status(board, "A")["review"] is None
    assert _read(board, review)["version"] == 1
    return [state["status"], retry, new["status"], _error(exchange.read, board.root, "A", key)]


def _offer_revoke(board):
    key, review = _answered(board)
    exchange.revoke(board.root, "A")
    state = exchange.status(board, "A")
    invalid = _error(exchange.reply, board.root, "A", key, "x" * 1801)
    new = exchange.issue(board.root, "A")
    assert new["id"] != key and new["version"] == 1
    result = exchange.reply(board.root, "A", new["id"], "ok")
    assert result["task"] != review
    status = exchange.status(board, "A")
    assert status["review"] == result["task"] and _read(board, review)["version"] == 1
    return [state["status"], invalid, "id_changed", _event(result), status["status"]]


def _offer_restore(board):
    key, review = _answered(board)
    path = board.root / "A.txt"
    path.write_text("edited")
    state = exchange.status(board, "A")
    denied = _error(exchange.reply, board.root, "A", key, "ok")
    path.write_text("original")
    restored = exchange.status(board, "A")
    result = exchange.reply(board.root, "A", key, " ok ")
    conflict = _error(exchange.reply, board.root, "A", key, "another")
    assert restored["review"] == result["task"] == review
    assert _read(board, review)["context"].endswith("\n\nok")
    return [state["status"], denied, restored["status"], _event(result), conflict]


def _mailbox(board):
    _create(board)
    opts = SimpleNamespace(
        folder=board.root.parent / "mailbox",
        task="A",
        watch=0,
        pending=False,
        read=None,
        reply=None,
    )
    issued = folder.run(board.root, opts)
    assert issued["status"] == "open"
    return opts, issued["id"]


def _pending(opts, key):
    ids = folder.pending(opts.folder)
    assert ids in ([], [key])
    return "listed" if ids else "hidden"


def _mail_preview(board):
    opts, key = _mailbox(board)
    original = folder.get_brief(opts.folder, key)
    path = opts.folder / f"{key}.brief.json"
    raw = path.read_bytes()
    path.write_bytes(b" " + raw)
    listed = _pending(opts, key)
    invalid = _error(folder.get_brief, opts.folder, key)
    path.write_bytes(raw)
    rejected = _error(
        folder.send_reply, opts.folder, key, "ok", expected_brief=original | {"version": 2}
    )
    pending = _pending(opts, key)
    assert folder.send_reply(opts.folder, key, "ok", expected_brief=original)["created"]
    result = folder.run(board.root, opts)
    assert result["id"] == key and _read(board, result["task"])["context"].endswith("\n\nok")
    return [listed, invalid, rejected, pending, _event(result)]


def _mail_padding(board):
    opts, key = _mailbox(board)
    sent = folder.send_reply(opts.folder, key, "ok")
    retry = folder.send_reply(opts.folder, key, "ok")
    path = opts.folder / f"{key}.reply.json"
    raw = path.read_bytes()
    conflict = _error(folder.send_reply, opts.folder, key, " ok ")
    assert path.read_bytes() == raw
    result = folder.run(board.root, opts)
    direct = exchange.reply(board.root, "A", key, " ok ")
    assert direct["task"] == result["task"] and result["status"] == "answered"
    return [_event(sent), _event(retry), conflict, _event(result), _event(direct)]


def _mail_integrity(board):
    opts, key = _mailbox(board)
    folder.send_reply(opts.folder, key, "ok")
    path = opts.folder / f"{key}.reply.json"
    original = path.read_bytes()
    frame = {"id": key, "answer": "ok", "brief_sha256": "0" * 64}
    path.write_bytes(folder._encode(frame))
    listed = _pending(opts, key)
    conflict = _error(folder.run, board.root, opts)
    path.write_bytes(folder._encode(frame | {"extra": True}))
    invalid = _error(folder.run, board.root, opts)
    assert exchange.status(board, "A")["review"] is None
    path.write_bytes(original)
    first, second = folder.run(board.root, opts), folder.run(board.root, opts)
    assert first["task"] == second["task"] and _read(board, first["task"])["version"] == 1
    return [listed, conflict, invalid, _event(first), _event(second)]


def _chain(board):
    _create(board)
    _create(board, "B", "A")
    return _create(board, "C", "B")


def _reason(board, task):
    (edge,) = _read(board, task)["dependencies"]
    return "+".join(edge["blocked_by"])


def _chain_hold(board):
    original = _chain(board)
    _transition(board, "work_claim")
    _transition(board, "work_update", **BRIEF, publication="hold")
    held = _read(board, "C")
    events = [
        _reason(board, "B"),
        _reason(board, "C"),
        pair.preflight(held, "0" * 64)["decision"],
        _error(muse._source, board, "C"),
    ]
    _transition(board, "work_update", **BRIEF, publication="ready")
    restored = _read(board, "C")
    assert held["input_digest"] == original["input_digest"] == restored["input_digest"]
    return events + [pair.preflight(restored, original["input_digest"])["decision"]]


def _chain_repin(board):
    original = _chain(board)
    _transition(board, "work_claim")
    (board.root / "A.txt").write_text("second")
    _transition(board, "work_update", **BRIEF, observed=_read(board)["observed"])
    middle = _read(board, "B")
    events = [middle["dependency_status"], _reason(board, "C")]
    accepted = _transition(board, "work_claim", "B", accept_inputs=middle["review_token"])
    assert accepted["rechecking"] and not accepted["changed_files"]
    events.append(_reason(board, "C"))
    _transition(board, "work_update", "B", **BRIEF, evidence="Checked new inputs")
    leaf = _read(board, "C")
    assert leaf["input_digest"] != original["input_digest"] and not leaf["changed_files"]
    return events + [pair.preflight(leaf)["decision"], _error(muse._source, board, "C")]


def _chain_diamond(board):
    _create(board)
    _create(board, "B", "A")
    _create(board, "C", "A")
    original = _create(board, "D", "B", "C")
    path = board.root / "A.txt"
    path.unlink()
    reason = _reason(board, "B")
    signal = pair.preflight(_read(board, "D"))
    assert signal["input_digest"] != original["input_digest"]
    path.write_text("original")
    restored = pair.preflight(_read(board, "D"))
    assert restored["input_digest"] == original["input_digest"] and not restored["upstream"]
    return [
        reason,
        "+".join(signal["upstream"]),
        signal["decision"],
        "digest_kept",
        restored["decision"],
    ]


# These fixed local commands run only in disposable projects. No task or model supplies code.
PASS = [sys.executable, "-IB", "-c", "pass"]
FAIL = [sys.executable, "-IB", "-c", "raise SystemExit(1)"]
EDIT = [
    sys.executable,
    "-IB",
    "-c",
    "from pathlib import Path; Path('A.txt').write_text('changed')",
]


def _check_done(board):
    _create(board, required=True)
    _transition(board, "work_claim")
    assert verification.run_check(board, "A", PASS)["status"] == "passed"
    _transition(board, "work_update", **BRIEF, state="done", evidence="Passed")
    failed = verification.run_check(board, "A", FAIL)
    signal = pair.preflight(_read(board))
    assert signal["state"] == "done" and failed["exit_code"] == 1
    denied = _error(muse._source, board, "A")
    passed = verification.run_check(board, "A", PASS)
    assert passed["input_digest"] == failed["input_digest"] and passed["exit_code"] == 0
    return [
        failed["status"],
        signal["decision"],
        denied,
        passed["status"],
        pair.preflight(_read(board))["decision"],
    ]


def _check_drift(board):
    original = _create(board)
    result = verification.run_check(board, "A", EDIT)
    signal = pair.preflight(_read(board))
    assert result["exit_code"] == 0 and signal["changed_files"] == ["A.txt"]
    (board.root / "A.txt").write_text("original")
    restored = _read(board)
    assert restored["receipt"] == result and restored["input_digest"] == original["input_digest"]
    ready = muse._source(board, "A")
    return [
        result["status"],
        signal["decision"],
        restored["receipt"]["status"],
        ready["publication"],
        pair.preflight(restored)["decision"],
    ]


def _check_recover(board):
    _create(board, required=True)
    old = verification.run_check(board, "A", PASS)
    _transition(board, "work_claim")
    _transition(board, "work_release")
    before = _read(board)
    assert before["receipt"] == old and old["version"] < before["version"]
    path = board.root / "A.txt"
    path.unlink()
    missing = _error(verification.run_check, board, "A", PASS)
    stale = _read(board)["receipt"]
    assert stale == old | {"status": "stale"}
    path.write_text("original")
    restored = _read(board)["receipt"]
    assert restored == old
    ready = muse._source(board, "A")
    return [
        before["receipt"]["status"],
        missing,
        stale["status"],
        restored["status"],
        ready["publication"],
    ]


def observe(name, root):
    cases = {
        "offer_lease": _offer_lease,
        "offer_revoke": _offer_revoke,
        "offer_restore": _offer_restore,
        "mail_preview": _mail_preview,
        "mail_padding": _mail_padding,
        "mail_integrity": _mail_integrity,
        "chain_hold": _chain_hold,
        "chain_repin": _chain_repin,
        "chain_diamond": _chain_diamond,
        "check_done": _check_done,
        "check_drift": _check_drift,
        "check_recover": _check_recover,
    }
    project = root / "source"
    project.mkdir()
    with closing(Board(project, "owner")) as board:
        return cases[name](board)


@pytest.mark.parametrize("name", EXPECTED)
def test_repeat_handoff(tmp_path, name):
    assert observe(name, tmp_path) == EXPECTED[name]
