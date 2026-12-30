"""Offer projection and direct SSH dispatch with no external processes."""

import argparse
import json
import sys
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from local_mcp import exchange, remote
from local_mcp.server import invoke
from local_mcp.store import Board, Problem


def options(*args):
    parser = argparse.ArgumentParser()
    remote.add_parser(parser.add_subparsers(required=True))
    return parser.parse_args(
        ["ssh", "--host", "spark", "--worker", "/opt/review", "--task", "notes", *args]
    )


def test_wire_projects_only_public_fields_and_counts_unescaped_text():
    legacy = {"id": "a" * 32, "version": 1, "brief": '查\n"😀"'}
    offer = {**legacy, "status": "open", "internal": "private", "brief_bytes": 1}
    assert exchange.wire(offer) == legacy
    assert exchange.wire(offer, brief_bytes=True) == {**legacy, "brief_bytes": 10}
    assert offer["brief_bytes"] == 1


@pytest.mark.parametrize("flags", [[], ["--brief-bytes"]])
def test_ssh_uses_selected_format_and_accounts_for_full_payload(tmp_path, monkeypatch, flags):
    with closing(Board(tmp_path, "owner")) as board:
        invoke(
            board,
            "work_create",
            {"task": "notes", "goal": "核对简报", "context": "已完成", "next_step": "Review"},
        )
    offer = exchange.issue(tmp_path, "notes")
    expected = {k: offer[k] for k in ("id", "version", "brief")}
    if flags:
        expected["brief_bytes"] = len(offer["brief"].encode("utf-8"))
    frame = (json.dumps(expected, ensure_ascii=False) + "\n").encode()

    def worker(argv, payload, timeout):
        assert payload == frame
        assert argv[-1] == "/opt/review"
        return json.dumps({"id": offer["id"], "answer": "Please verify the dates."}).encode()

    monkeypatch.setattr(remote, "_request", worker)
    result = remote.run(tmp_path, options(*flags))
    assert result["status"] == "answered"
    assert result["request_bytes"] == len(frame)


def test_added_length_must_fit_existing_frame_limit(tmp_path, monkeypatch):
    offer = {"id": "a" * 32, "version": 1, "brief": ""}
    offer["brief"] = "x" * (65535 - len(json.dumps(offer)))
    monkeypatch.setattr(exchange, "read", lambda *a: {**offer, "status": "open"})
    monkeypatch.setattr(remote, "_request", lambda *a: pytest.fail("oversize frame sent"))
    with closing(Board(tmp_path, "owner")), pytest.raises(Problem, match="brief_too_large"):
        remote._dispatch(tmp_path, options("--brief-bytes"), offer["id"])


@pytest.mark.parametrize("mode", [["--mcp-config"], ["--codex"], ["--serve-offer", "a" * 32]])
def test_wire_change_only_for_explicit_direct_dispatch(mode):
    with pytest.raises(SystemExit) as error:
        options("--brief-bytes", *mode)
    assert error.value.code == 2
