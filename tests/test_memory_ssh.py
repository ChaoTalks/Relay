"""SSH framing exercised with the real local service, no network, model or project state."""

import json
import sys
from pathlib import Path

import pytest

from local_mcp import memory, memory_folder, memory_ssh, remote
from local_mcp.store import Problem

CLI = "/opt/relay/local_mcp/pair.py"
BRIEF = {
    "goal": "One",
    "context": "first",
    "constraints": "",
    "evidence": "",
    "next_step": "Review",
}
NOTE = memory.make_packet("selected", BRIEF, [])
REV = NOTE["revision"]
PIN = "c" * 32


def test_ssh_uses_one_trusted_entrypoint_and_sends_only_stdin(monkeypatch, tmp_path):
    request = remote._request
    commands = []
    room = tmp_path / "shared 项目"

    def fake_ssh(argv, payload, timeout, *, limit):
        assert argv[-3:] == ["--", "user@host", "python3 -IB /opt/relay/local_mcp/memory_ssh.py"]
        assert {
            "BatchMode=yes",
            "StrictHostKeyChecking=yes",
            "ForwardAgent=no",
            "ClearAllForwardings=yes",
        } <= set(argv)
        assert str(room) not in str(argv) and "selected" not in str(argv)
        path, _, op, *_ = json.loads(payload)
        assert path == str(room)
        commands.append(op)
        return request(
            [sys.executable, "-IB", str(Path(memory_ssh.__file__).resolve())],
            payload,
            timeout,
            limit=limit,
        )

    monkeypatch.setattr(remote, "_request", fake_ssh)
    payload = memory.encode(NOTE)[:-1].ljust(memory_folder.LIMIT - 1) + b"\n"
    with memory_ssh.open_ssh("user@host", CLI, str(room), init=True) as box:
        assert box.put("selected", REV, payload) is True
        assert box.put("selected", REV, payload) is False
        assert box.revisions("selected") == {REV}
        assert box.revisions("another") == set()
        assert box.read("selected", REV) == payload
        assert commands == ["init", "put", "put", "revisions", "revisions", "read"]
        with pytest.raises(Problem, match="folder_conflict"):
            box.put("selected", REV, b"new\n")
        with memory_folder.open_folder(None, room) as local:
            assert local.channel == box.channel and local.read("selected", REV) == payload
        packet = next(room.glob("*.json"))
        packet.write_bytes(payload[:-1])
        with pytest.raises(Problem, match="folder_incomplete"):
            box.revisions("selected")
        packet.write_bytes(payload.replace(b"first", b"other"))
        with pytest.raises(Problem, match="memory_checksum_mismatch"):
            box.revisions("selected")
        room.rename(tmp_path / "original")
        with memory_folder.open_folder(None, room, init=True) as other:
            with pytest.raises(Problem, match="memory_channel_changed"):
                box.put("selected", "e" * 64, b"wrong folder\n")
            assert not other.revisions("selected")


@pytest.mark.parametrize(
    "host,cli,directory",
    [
        ("-x", CLI, "/tmp/approved"),
        ("host", "relative/local_mcp/pair.py", "/tmp/approved"),
        ("host", "/opt/bad;cmd/local_mcp/pair.py", "/tmp/approved"),
        ("host", "/opt/relay/other.py", "/tmp/approved"),
        ("host", CLI, "relative"),
        ("host", CLI, "/tmp/../other"),
        ("host", CLI, "/tmp/.agent-space/work"),
    ],
)
def test_invalid_locations_never_attempt_ssh(monkeypatch, host, cli, directory):
    monkeypatch.setattr(remote, "_request", lambda *a, **kw: pytest.fail("unexpected SSH call"))
    with pytest.raises(Problem), memory_ssh.open_ssh(host, cli, directory):
        pytest.fail("invalid connection")


@pytest.mark.parametrize(
    "response",
    [
        [PIN, ["short"]],
        [PIN, [REV, REV]],
        ["f" * 32, []],
        [PIN, True],
        ["error", "untrusted details"],
    ],
)
def test_reject_bad_peer_data(monkeypatch, response):
    answers = iter(([PIN, None], response))
    monkeypatch.setattr(remote, "_request", lambda *a, **kw: json.dumps(next(answers)).encode())
    with memory_ssh.open_ssh("host", CLI, "/tmp/room") as box:
        with pytest.raises(Problem) as exc:
            box.revisions("name")
        assert "untrusted" not in str(exc.value)


def test_service_never_creates_unrequested_directories(tmp_path):
    path = tmp_path / "unused"
    for fields in [
        [PIN, "init"],
        [None, "open", "name"],
        [None, "put", "name", REV, "x"],
        [PIN, "invalid-action"],
        [PIN, "read", "bad/name", REV],
        [PIN, "read", "name", "../other"],
    ]:
        with pytest.raises(Problem, match="invalid_memory_transport"):
            memory_ssh._serve(json.dumps([str(path), *fields]).encode())
    assert not path.exists()


def test_model_reply_limit_remains_narrow():
    argv = [sys.executable, "-IB", "-c", "import sys; sys.stdin.read(); print('x'*32768)"]
    with pytest.raises(Problem, match="worker_response_too_large"):
        remote._request(argv, b"test", 5)
    assert len(remote._request(argv, b"test", 5, limit=32769)) == 32769
