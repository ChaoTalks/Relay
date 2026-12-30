"""Check both receivers separately and a mailbox handoff to the standalone worker."""

import argparse
import json
import sys
from contextlib import closing
from io import BytesIO
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from examples.qwen_worker import read_offer
from local_mcp import exchange, folder
from local_mcp.server import invoke
from local_mcp.store import Board, Problem

OFFER = {"id": "a" * 32, "version": 3, "brief": '查\n"😀"'}
INVALID = [{"text_sha256": bad} for bad in (None, 0, True, [], {}, "0" * 64, "z" * 64, "bad")] + [
    {"brief": '看\n"😀"'},
    {"extra": 0},
    {"brief_bytes": 1},
]


def _send(tmp_path, context, count):
    root, box = tmp_path / "sender", tmp_path / "mailbox"
    root.mkdir()
    with closing(Board(root, "owner")) as board:
        invoke(
            board,
            "work_create",
            {"task": "notes", "goal": "Check brief", "context": context, "next_step": "Read"},
        )
    parser = argparse.ArgumentParser()
    folder.add_parser(parser.add_subparsers(required=True))
    flags = ["--brief-bytes"] if count else []
    args = parser.parse_args(
        ["folder", "--folder", str(box), "--task", "notes", "--text-sha256", *flags]
    )
    issued = folder.run(root, args)
    assert issued["status"] == "open"
    key = issued["id"]
    packet = folder.get_brief(box, key)
    offer = exchange.read(root, "notes", key)
    assert packet == exchange.wire(offer, brief_bytes=count, text_sha256=True)
    return root, args, packet


def _worker(packet):
    frame = (json.dumps(packet, ensure_ascii=False) + "\n").encode()
    return read_offer(BytesIO(frame))


@pytest.mark.parametrize("count", [False, True])
def test_folder_sends_and_collects_digest(tmp_path, count):
    root, args, packet = _send(tmp_path, OFFER["brief"], count)
    assert folder.send_reply(args.folder, packet["id"], "Checked.")["created"]
    result = folder.run(root, args)
    assert result["status"] == "answered" and result["created"]


@pytest.mark.parametrize("update", INVALID)
def test_folder_rejects_corruption(tmp_path, update):
    packet = exchange.wire(OFFER, brief_bytes=True, text_sha256=True)
    key = packet["id"]
    (tmp_path / folder.MARKER).write_bytes(folder.STAMP)
    (tmp_path / f"{key}.brief.json").write_bytes(folder._encode(packet | update))
    with pytest.raises(Problem, match="folder_invalid_packet"):
        folder.get_brief(tmp_path, key)


@pytest.mark.parametrize("count", [False, True])
def test_worker_accepts_digest(count):
    packet = exchange.wire(OFFER, brief_bytes=count, text_sha256=True)
    assert _worker(packet) == packet


@pytest.mark.parametrize("update", INVALID)
def test_worker_rejects_corruption(update):
    packet = exchange.wire(OFFER, brief_bytes=True, text_sha256=True)
    with pytest.raises(ValueError):
        _worker(packet | update)


def test_integration_preserves_decomposed_unicode(tmp_path):
    # A name copied from another filesystem may represent é as two code points.
    context = "Review cafe\u0301"
    _, _, packet = _send(tmp_path, context, True)
    assert context in packet["brief"]
    assert _worker(packet) == packet
