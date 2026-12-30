"""Opt-in digest of the brief, independent of transport encoding and byte count."""

import argparse
import hashlib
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


def options(*flags):
    parser = argparse.ArgumentParser()
    remote.add_parser(parser.add_subparsers(required=True))
    return parser.parse_args(
        ["ssh", "--host", "spark", "--worker", "/opt/review", "--task", "notes", *flags]
    )


def test_digest_uses_original_text_and_ignores_existing_fields():
    plain = {"id": "a" * 32, "version": 1, "brief": '查\n"😀"'}
    offer = {**plain, "text_sha256": "wrong", "internal": "private"}
    assert exchange.wire(offer) == plain
    expected = hashlib.sha256(plain["brief"].encode()).hexdigest()
    assert exchange.wire(offer, text_sha256=True) == {**plain, "text_sha256": expected}
    assert offer["text_sha256"] == "wrong"


@pytest.mark.parametrize(
    "flags",
    [
        ["--text-sha256"],
        ["--text-sha256", "--brief-bytes"],
        ["--brief-bytes", "--text-sha256"],
    ],
)
def test_ssh_digest_and_frame_size(tmp_path, monkeypatch, flags):
    with closing(Board(tmp_path, "owner")) as board:
        invoke(
            board,
            "work_create",
            {"task": "notes", "goal": "Review", "context": "核对简报", "next_step": "Check"},
        )
    offer = exchange.issue(tmp_path, "notes")
    raw = offer["brief"].encode()
    expected = {k: offer[k] for k in ("id", "version", "brief")}
    expected["text_sha256"] = hashlib.sha256(raw).hexdigest()
    if "--brief-bytes" in flags:
        expected["brief_bytes"] = len(raw)

    def worker(argv, payload, timeout):
        assert json.loads(payload) == expected
        return json.dumps({"id": offer["id"], "answer": "Checked."}).encode()

    monkeypatch.setattr(remote, "_request", worker)
    result = remote.run(tmp_path, options(*flags))
    assert result["status"] == "answered"
    assert result["request_bytes"] == len(json.dumps(expected, ensure_ascii=False).encode()) + 1


@pytest.mark.parametrize("mode", [["--mcp-config"], ["--codex"], ["--serve-offer", "a" * 32]])
def test_digest_only_for_direct_ssh(mode):
    for args in (["--text-sha256", *mode], [*mode, "--text-sha256"]):
        with pytest.raises(SystemExit) as error:
            options(*args)
        assert error.value.code == 2


def test_digest_counts_towards_request_limit(tmp_path, monkeypatch):
    offer = {"id": "a" * 32, "version": 1, "brief": ""}
    offer["brief"] = "x" * (65535 - len(json.dumps(offer)))
    monkeypatch.setattr(exchange, "read", lambda *a: {**offer, "status": "open"})
    monkeypatch.setattr(remote, "_request", lambda *a: pytest.fail("oversize frame sent"))
    with closing(Board(tmp_path, "owner")), pytest.raises(Problem, match="brief_too_large"):
        remote._dispatch(tmp_path, options("--text-sha256"), offer["id"])
