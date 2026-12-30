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
    # A mailbox checkout may also carry a stale copy of the worker example.
    sys.path[:0] = [str(SERVICES / name) for name in ("worker", "mailbox")]
elif str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

LABEL = "[AI review] "
ANSWER = "检查缓存\nKeep indentation"
INVALID_MARKED = [
    "",
    "   ",
    "\u200b",
    LABEL + "\t\u200b\u200c\u200d\u2060\ufeff",
    "\ufeff" + LABEL * 2 + "\n\u200c ",
    "\ufeff" + LABEL.rstrip(),
    pytest.param("\ufeff" + (LABEL * 2).ljust(1800, "x"), id="oversize-before-bom"),
    LABEL.rstrip(),
    LABEL * 2 + " \t\n",
    LABEL * 2 + LABEL.rstrip(),
    pytest.param("x" * 1800, id="too-long-after-marking"),
    pytest.param((LABEL * 2).ljust(1801, "x"), id="too-long-before-collapsing"),
]
PRESERVED_BODIES = [
    "  " + ANSWER + "\n" + LABEL + "quoted  ",
    "[AI review]no separator",
    "[AI review]\t" + ANSWER,
    pytest.param("x" * (1800 - 3 * len(LABEL)), id="raw-limit"),
]


def deliver(directory, text, *, mark=True):
    from local_mcp import folder

    directory.mkdir(exist_ok=True)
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


@pytest.mark.parametrize("body", PRESERVED_BODIES)
def test_mailbox_collapses_only_exact_leading_labels(tmp_path, body):
    assert deliver(tmp_path, LABEL * 3 + body) == LABEL + body


@pytest.mark.parametrize(
    "text", [*INVALID_MARKED, "token: do-not-share", LABEL * 2 + "token: do-not-share"]
)
def test_mailbox_still_rejects_invalid_input(tmp_path, text):
    from local_mcp.store import Problem

    with pytest.raises(Problem, match="folder_invalid_answer"):
        deliver(tmp_path, text)
    assert not list(tmp_path.glob("*.reply.json"))


def test_worker_label_text():
    from examples.qwen_worker import mark_review

    assert mark_review(ANSWER) == LABEL + ANSWER
    assert mark_review(LABEL + ANSWER) == LABEL + ANSWER


@pytest.mark.parametrize("body", PRESERVED_BODIES)
def test_worker_collapses_only_exact_leading_labels(body):
    from examples.qwen_worker import mark_review

    assert mark_review(LABEL * 3 + body) == LABEL + body


@pytest.mark.parametrize("text", INVALID_MARKED)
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
    from examples import qwen_worker
    from local_mcp import folder

    if SERVICES.is_dir():
        assert Path(folder.__file__).resolve() == SERVICES / "mailbox/local_mcp/folder.py"
        assert Path(qwen_worker.__file__).resolve() == SERVICES / "worker/examples/qwen_worker.py"

    assert deliver(tmp_path, qwen_worker.mark_review(ANSWER)) == LABEL + ANSWER


@pytest.mark.parametrize("prefix", ["\ufeff", "\ufeff" + LABEL * 2])
@pytest.mark.parametrize(
    "body", ["  Ready", "A\ufeffB\u200b", "👩\u200d💻", "ok\n" + LABEL + "quoted"]
)
def test_copy_from_editor_preserves_body(tmp_path, prefix, body):
    from examples.qwen_worker import mark_review

    raw = prefix + body
    assert deliver(tmp_path / "default", raw, mark=False) == raw
    expected = LABEL + body
    assert mark_review(raw) == expected
    assert deliver(tmp_path / "direct", raw) == expected
    assert deliver(tmp_path / "chain", mark_review(raw)) == expected


@pytest.mark.parametrize("original", [ANSWER, LABEL * 2 + ANSWER])
@pytest.mark.parametrize(
    "worker,mailbox", [(False, False), (True, False), (False, True), (True, True)]
)
def test_review_label_cli(tmp_path, worker, mailbox, original):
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
        original,
        "--model",
        str(tmp_path),
    ]
    if worker:
        command.append("--mark-review")
    result = subprocess.run(
        command, input=json.dumps(offer), text=True, capture_output=True, check=True
    )
    reply = json.loads(result.stdout)
    assert reply["answer"] == (LABEL + ANSWER if worker else original)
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
        assert folder._collect(fd, offer) == (LABEL + ANSWER if worker or mailbox else original)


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
