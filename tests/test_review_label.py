"""Carry one optional plain-text review label across independent deployments."""

import hashlib
import io
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ROOT / "services"
if SERVICES.is_dir():
    sys.path[:0] = [str(SERVICES / name) for name in ("mailbox", "worker")]
elif str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

LABEL = "[AI review] "
ANSWER = "检查缓存\nKeep indentation"


def deliver(directory, text, *, mark=True):
    from local_mcp import folder

    packet = {"id": "a" * 32, "version": 1, "brief": "Review"}
    (directory / folder.MARKER).write_bytes(folder.STAMP)
    (directory / f"{packet['id']}.brief.json").write_bytes(folder._encode(packet))
    opts = SimpleNamespace(
        folder=directory,
        reply=packet["id"],
        mark_review=mark,
        task=None,
        pending=False,
        read=None,
        watch=0,
    )
    with patch.object(sys, "stdin", io.StringIO(text + "\n")):
        folder.run(None, opts)
    with folder._box(directory) as fd:
        return folder._collect(fd, packet)


def test_mailbox_labels_outgoing_text(tmp_path):
    assert deliver(tmp_path, ANSWER) == LABEL + ANSWER


def test_mailbox_default_unchanged(tmp_path):
    assert deliver(tmp_path, ANSWER, mark=False) == ANSWER


@pytest.mark.parametrize("text", ["", "   ", "token: do-not-share", "x" * 1800])
def test_mailbox_still_rejects_invalid_input(tmp_path, text):
    from local_mcp.store import Problem

    with pytest.raises(Problem):
        deliver(tmp_path, text)


def test_worker_label_text():
    from examples.qwen_worker import mark_review

    assert mark_review(ANSWER) == LABEL + ANSWER
    assert mark_review(LABEL + ANSWER) == LABEL + ANSWER


@pytest.mark.parametrize("text", ["", "   ", "x" * 1800])
def test_worker_invalid_label(text):
    from examples.qwen_worker import mark_review

    with pytest.raises(ValueError):
        mark_review(text)


def test_no_duplicate_label(tmp_path):
    # During rolling deployment an older worker emits the original answer.
    from examples import qwen_worker

    mark = getattr(qwen_worker, "mark_review", lambda text: text)
    assert deliver(tmp_path, mark(ANSWER)) in (ANSWER, LABEL + ANSWER)


def test_marked_chain(tmp_path):
    from examples.qwen_worker import mark_review

    assert deliver(tmp_path, mark_review(ANSWER)) == LABEL + ANSWER


@pytest.mark.parametrize(
    "worker,mailbox", [(False, False), (True, False), (False, True), (True, True)]
)
def test_review_label_cli(tmp_path, worker, mailbox):
    # Exercise the real stdout framing and folder CLI. Replace only model generation.
    from examples import qwen_worker
    from local_mcp import folder

    key = "a" * 32
    offer = {"id": key, "version": 1, "brief": "Check"}
    (tmp_path / folder.MARKER).write_bytes(folder.STAMP)
    (tmp_path / f"{key}.brief.json").write_bytes(folder._encode(offer))
    program = """
import sys
sys.path.insert(0,sys.argv.pop(1))
import qwen_worker
answer = sys.argv.pop(1)
qwen_worker.generate = lambda *a, **k: (answer, {"output_tokens": 3})
qwen_worker.main()
"""
    command = [
        sys.executable,
        "-IB",
        "-c",
        program,
        str(Path(qwen_worker.__file__).parent),
        ANSWER,
        "--model",
        str(tmp_path),
    ]
    if worker:
        command.append("--mark-review")
    result = subprocess.run(
        command, input=json.dumps(offer), text=True, capture_output=True, check=True
    )
    reply = json.loads(result.stdout)
    assert reply["metrics"] == {"output_tokens": 3}
    command = [
        sys.executable,
        "-IB",
        str(Path(folder.__file__).with_name("pair.py")),
        "--project",
        str(tmp_path),
        "folder",
        "--folder",
        str(tmp_path),
        "--reply",
        key,
    ]
    if mailbox:
        command.append("--mark-review")
    subprocess.run(command, input=reply["answer"], text=True, capture_output=True, check=True)
    with folder._box(tmp_path) as fd:
        assert folder._collect(fd, offer) == (LABEL if worker or mailbox else "") + ANSWER


def test_upstream_review_identity(tmp_path):
    from local_mcp import exchange
    from local_mcp.server import invoke
    from local_mcp.store import Board

    with closing(Board(tmp_path, "host")) as board:
        invoke(
            board,
            "work_create",
            {
                "task": "review",
                "goal": "Review",
                "context": "test",
                "next_step": "Read",
            },
        )
    key = exchange.issue(tmp_path, "review")["id"]
    expected = LABEL + ANSWER
    result = exchange.reply(tmp_path, "review", key, expected)
    assert not exchange.reply(tmp_path, "review", key, expected)["created"]
    with closing(Board(tmp_path, "host")) as board:
        view = invoke(board, "work_read", {"task": result["task"]})
        assert view["context"].partition("\n\n")[2] == expected
        assert (
            exchange._get(board, "review")["reply_hash"]
            == hashlib.sha256(expected.encode()).hexdigest()
        )
