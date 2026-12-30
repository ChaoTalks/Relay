"""Check the same real offer against both consumers, including legacy senders."""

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


@pytest.fixture(params=["worker", "folder"])
def consumer(request, tmp_path):
    if request.param == "worker":

        def receive(packet):
            raw = (json.dumps(packet, ensure_ascii=False) + "\n").encode()
            return read_offer(BytesIO(raw))

        return receive, ValueError

    (tmp_path / folder.MARKER).write_bytes(folder.STAMP)

    def receive(packet):
        key = packet["id"]
        (tmp_path / f"{key}.brief.json").write_bytes(folder._encode(packet))
        return folder.get_brief(tmp_path, key)

    return receive, Problem


@pytest.mark.parametrize("count", [False, True])
def test_consume_offer(consumer, count):
    receive, _ = consumer
    packet = exchange.wire(OFFER, brief_bytes=count)
    assert receive(packet) == (OFFER | {"brief_bytes": 10} if count else OFFER)


@pytest.mark.parametrize("bad", [True, False, None, 1.0, "1", -1, 0, 2, [], {}])
def test_invalid_count(consumer, bad):
    receive, error = consumer
    packet = exchange.wire(OFFER | {"brief": "x"}, brief_bytes=True)
    with pytest.raises(error):
        receive(packet | {"brief_bytes": bad})


@pytest.mark.parametrize("count", [False, True])
def test_unknown_field(consumer, count):
    receive, error = consumer
    with pytest.raises(error):
        receive(exchange.wire(OFFER, brief_bytes=count) | {"extra": 0})


def test_character_count_is_not_byte_count(consumer):
    receive, error = consumer
    packet = exchange.wire(OFFER, brief_bytes=True)
    with pytest.raises(error):
        receive(packet | {"brief_bytes": len(OFFER["brief"])})


def test_folder_sender_collects_counted_offer(tmp_path):
    root, box = tmp_path / "sender", tmp_path / "mailbox"
    root.mkdir()
    with closing(Board(root, "owner")) as board:
        invoke(
            board,
            "work_create",
            {
                "task": "notes",
                "goal": "Check brief",
                "context": OFFER["brief"],
                "next_step": "Read",
            },
        )
    parser = argparse.ArgumentParser()
    folder.add_parser(parser.add_subparsers(required=True))
    args = parser.parse_args(["folder", "--folder", str(box), "--task", "notes", "--brief-bytes"])
    issued = folder.run(root, args)
    assert issued["status"] == "open"
    key = issued["id"]
    packet = folder.get_brief(box, key)
    assert packet == exchange.wire(exchange.read(root, "notes", key), brief_bytes=True)
    assert folder.send_reply(box, key, "Checked.")["created"]
    received = folder.run(root, args)
    assert received["status"] == "answered" and received["created"]
    assert folder.run(root, args) == {**received, "created": False}
