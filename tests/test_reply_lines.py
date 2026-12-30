"""Exercise the same reply path in one checkout or two independent service clones."""

import hashlib
import json
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ROOT / "services"
if SERVICES.is_dir():
    sys.path[:0] = [str(SERVICES / name) for name in ("mailbox", "worker")]
elif str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

RAW = "Received\r\n\r\n  item\rDone"
CLEAN = "Received\n\n  item\nDone"
TOO_LONG = "a" * 1798 + "\r\nb"
TASK = "check"


def _issue(root):
    from local_mcp import exchange
    from local_mcp.server import invoke
    from local_mcp.store import Board

    with closing(Board(root, "host")) as board:
        invoke(
            board,
            "work_create",
            {"task": TASK, "goal": "Review text", "context": "Two lines", "next_step": "Read"},
        )
    return exchange.issue(root, TASK)["id"]


def test_upstream_retries_keep_the_same_review(tmp_path):
    from local_mcp import exchange
    from local_mcp.server import invoke
    from local_mcp.store import Board, Problem

    key = _issue(tmp_path)
    review = exchange.reply(tmp_path, TASK, key, "  " + RAW + "\n")
    assert review["created"]
    with closing(Board(tmp_path, "host")) as board:
        text = invoke(board, "work_read", {"task": review["task"]})["context"]
        assert text.partition("\n\n")[2] == CLEAN
    assert exchange.reply(tmp_path, TASK, key, CLEAN) == {**review, "created": False}
    with pytest.raises(Problem, match="reply_conflict"):
        exchange.reply(tmp_path, TASK, key, CLEAN.replace("  ", ""))


def test_upstream_legacy_receipt_keeps_its_exact_hash(tmp_path, monkeypatch):
    from local_mcp import exchange
    from local_mcp.store import Problem

    key = _issue(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(exchange, "canonical_answer", str.strip)
        review = exchange.reply(tmp_path, TASK, key, RAW)
    assert exchange.reply(tmp_path, TASK, key, RAW) == {**review, "created": False}
    with pytest.raises(Problem, match="reply_conflict"):
        exchange.reply(tmp_path, TASK, key, RAW + "!")


@pytest.mark.parametrize("invalid", [TOO_LONG, "result\r\n/private/file"])
def test_upstream_validate_before_canonicalizing(tmp_path, invalid):
    from local_mcp import exchange

    with pytest.raises(exchange.InvalidReply):
        exchange.reply(tmp_path, TASK, _issue(tmp_path), invalid)


@pytest.fixture
def box(tmp_path):
    from local_mcp import folder

    packet = {"id": "a" * 32, "version": 1, "brief": "Review"}
    (tmp_path / folder.MARKER).write_bytes(folder.STAMP)
    (tmp_path / f"{packet['id']}.brief.json").write_bytes(folder._encode(packet))
    return tmp_path, packet


def _collect(box):
    from local_mcp import folder

    directory, packet = box
    with folder._box(directory) as fd:
        return folder._collect(fd, packet)


def _deliver(box, text):
    from local_mcp import folder

    directory, packet = box
    folder.send_reply(directory, packet["id"], text)
    return _collect(box)


def test_mailbox_writes_lf_and_recognizes_retry(box):
    from local_mcp import folder

    directory, packet = box
    key = packet["id"]
    assert _deliver(box, RAW) == CLEAN
    assert json.loads((directory / f"{key}.reply.json").read_bytes())["answer"] == CLEAN
    assert not folder.send_reply(directory, key, CLEAN)["created"]


def test_mailbox_can_still_collect_legacy_frames(box):
    from local_mcp import folder
    from local_mcp.store import Problem

    directory, packet = box
    digest = hashlib.sha256(folder._encode(packet)).hexdigest()
    frame = {"id": packet["id"], "answer": RAW, "brief_sha256": digest}
    (directory / f"{packet['id']}.reply.json").write_bytes(folder._encode(frame))
    assert _collect(box) == RAW
    assert not folder.send_reply(directory, packet["id"], RAW)["created"]
    with pytest.raises(Problem, match="folder_conflict"):
        folder.send_reply(directory, packet["id"], RAW + "!")
    assert _collect(box) == RAW


@pytest.mark.parametrize("invalid", [TOO_LONG, "result\r\n/private/file", 5])
def test_mailbox_validate_original_text(box, invalid):
    from local_mcp.store import Problem

    with pytest.raises(Problem, match="folder_invalid_answer"):
        _deliver(box, invalid)


def _infer(text):
    from examples import qwen_worker

    engine = Mock()
    sample = SimpleNamespace(text=text, finish_reason="stop", token_ids=[1])
    engine.generate.return_value = [SimpleNamespace(prompt_token_ids=[1], outputs=[sample])]
    return qwen_worker.infer(engine, Mock(), SimpleNamespace, "Review", qwen4=True)[0]


def test_worker_emits_lf_for_plain_text():
    assert _infer("  " + RAW + "\n") == CLEAN


def test_worker_checks_length_before_conversion():
    with pytest.raises(ValueError):
        _infer(TOO_LONG)


def test_integration_preserves_internal_separators(box):
    # Exercise the actual parser and mailbox. Only generation is deterministic.
    original = "first\u2028second\u0085third"
    assert _deliver(box, _infer(original)) == original


def test_endtoend_mixed_line_endings(box):
    assert _deliver(box, _infer("one\r\ntwo\rthree\u2028four")) == "one\ntwo\nthree\u2028four"
