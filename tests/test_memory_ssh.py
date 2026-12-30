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


STREAM = "rt-" + "a" * 48


def team_record(task, *, pad=0, stream=STREAM):
    from local_mcp import team_packet, team_source

    packet = team_packet.make(stream, task, team_source._redacted(1, "blocked"), {}, [])
    data = memory.encode(packet)
    if pad:
        data = data[:-1].ljust(pad - 1) + b"\n"
    return packet["revision"], data


@pytest.fixture
def paired(monkeypatch, tmp_path):
    room = tmp_path / "team"
    with memory_folder.open_folder(None, room, init=True) as folder:
        channel = folder.channel
    ops = []

    def serve(argv, payload, timeout, *, limit):
        path, pin, op, *_ = json.loads(payload)
        assert path == str(room) and pin == channel
        assert len(payload) <= memory_ssh.REQUEST_LIMIT
        ops.append(op)
        data = json.dumps(memory_ssh._serve(payload), separators=(",", ":")).encode()
        assert len(data) <= limit
        return data

    monkeypatch.setattr(remote, "_request", serve)
    with memory_ssh.open_ssh("host", CLI, str(room), team_pin=channel) as box:
        yield box, room, ops


def test_pinned_team_uses_one_idle_call_and_one_batch_per_direction(paired):
    box, room, ops = paired
    pairs = [team_record(f"task-{i}") for i in range(5)]
    assert box.pull(STREAM, set()) == (set(), {})
    assert box.batch and ops == ["pull"]
    assert box.put_many(STREAM, pairs) == 5
    assert box.put_many(STREAM, pairs) == 0
    known = {pairs[0][0]}
    assert box.pull(STREAM, known) == (set(dict(pairs)), dict(pairs[1:]))
    assert box.pull(STREAM, set(dict(pairs))) == (set(dict(pairs)), {})
    assert ops == ["pull", "put_many", "put_many", "pull", "pull"]
    path = next(room.glob("*.json"))
    path.write_bytes(path.read_bytes()[:-1])
    with pytest.raises(Problem, match="folder_incomplete"):
        box.pull(STREAM, set(dict(pairs)))


def test_team_batch_validates_every_entry_before_publication_and_pins_each_call(paired):
    box, room, _ = paired
    rev, raw = team_record("first")
    other, _ = team_record("second")
    box.pull(STREAM, set())
    with pytest.raises(Problem, match="memory_checksum_mismatch"):
        box.put_many(STREAM, [(rev, raw), (other, raw)])
    with pytest.raises(Problem, match="invalid_memory_transport"):
        box.put_many(STREAM, [(rev, raw), (rev, raw)])
    with pytest.raises(Problem, match="invalid_memory_transport"):
        box.put_many("selected", [(rev, raw)])
    assert not list(room.glob("*.json"))
    room.rename(room.parent / "previous")
    with memory_folder.open_folder(None, room, init=True):
        with pytest.raises(Problem, match="memory_channel_changed"):
            box.put_many(STREAM, [(rev, raw)])
        with pytest.raises(Problem, match="memory_channel_changed"):
            box.pull(STREAM, set())
        assert not list(room.glob("*.json"))


def test_team_pull_large_frames_leave_remaining_packets_for_single_reads(paired):
    box, room, ops = paired
    pairs = [team_record(f"large-{i}", pad=memory_folder.LIMIT) for i in range(2)]
    with memory_folder.open_folder(None, room) as folder:
        for rev, data in pairs:
            assert folder.put(STREAM, rev, data)
    ids, prefetched = box.pull(STREAM, set())
    assert ids == set(dict(pairs)) and len(prefetched) == 1
    assert {rev: prefetched.get(rev) or box.read(STREAM, rev) for rev in ids} == dict(pairs)
    with pytest.raises(Problem, match="invalid_memory_transport"):
        box.put_many(STREAM, pairs)
    assert ops == ["pull", "read"]


def provider_record():
    from local_mcp import team_packet, team_source

    empty = {"fields": {}, "required": [], "extra": False}
    contract = {"semantics": "ping", "request": empty, "response": empty}
    source = team_source._redacted(1, "open") | {
        "goal": "Check service",
        "context": "Probe",
        "digest": REV,
        "interface": {"provides": contract, "accepts": {}},
    }
    packet = team_packet.make(STREAM, "service", source, {}, [])
    return packet["revision"], memory.encode(packet)


def test_overflowing_known_hints_still_negotiate_the_peer_format(paired):
    box, _, ops = paired
    known = {f"{i:064x}" for i in range(memory_ssh.MAX_KNOWN + 1)}
    assert box.pull(STREAM, known) == (set(), {})
    assert box.batch and box.put_many(STREAM, [provider_record()]) == 1
    assert ops == ["pull", "put_many"]


def test_team_pull_previous_peer_uses_pinned_legacy_commands(paired, monkeypatch):
    box, _, ops = paired
    old_request = remote._request

    def older_peer(argv, payload, timeout, *, limit):
        _, pin, op, *_ = json.loads(payload)
        assert pin == box.channel
        if op == "pull":
            ops.append(op)
            return b'["error","invalid_memory_transport"]'
        return old_request(argv, payload, timeout, limit=limit)

    monkeypatch.setattr(remote, "_request", older_peer)
    rev, data = team_record("legacy")
    assert box.pull(STREAM, set()) == (set(), {})
    assert not box.batch
    with pytest.raises(Problem, match="team_peer_upgrade_required"):
        box.put(STREAM, *provider_record())
    assert box.put(STREAM, rev, data)
    assert box.pull(STREAM, set()) == ({rev}, {})
    assert box.read(STREAM, rev) == data
    assert ops == ["pull", "revisions", "put", "pull", "revisions", "read"]


@pytest.mark.parametrize(
    "response",
    [
        [PIN, [[REV, REV], []]],
        [PIN, [[REV], ["invalid"]]],
        [PIN, [[], ["Cg=="]]],
        ["a" * 32, [[], []]],
        ["error", "worker_failed"],
    ],
)
def test_team_pull_rejects_malformed_peer_without_downgrade(monkeypatch, response):
    calls = []

    def respond(*args, **kwargs):
        calls.append(json.loads(args[1])[2])
        return json.dumps(response).encode()

    monkeypatch.setattr(remote, "_request", respond)
    with memory_ssh.open_ssh("host", CLI, "/tmp/room", team_pin=PIN) as box:
        with pytest.raises(Problem):
            box.pull(STREAM, set())
        assert calls == ["pull"] and not box.batch


def test_team_sync_coalesces_calls_and_rechecks_disclosure_between_batches(
    tmp_path, monkeypatch, capsys
):
    import argparse
    from contextlib import closing
    from types import SimpleNamespace

    from local_mcp import memory_pair, pair, team
    from local_mcp.server import invoke
    from local_mcp.store import Board

    root = tmp_path / "project"
    room = tmp_path / "room"
    root.mkdir()
    parser = argparse.ArgumentParser()
    pair.add_team_parser(parser.add_subparsers(required=True))

    def command(*args):
        return team.run(root, parser.parse_args(["team", args[0], "service", *args[1:]]))

    def sync():
        with pytest.raises(SystemExit) as exit_info:
            command("sync")
        assert exit_info.value.code == 0
        return json.loads(capsys.readouterr().out)

    calls = []

    def transport(argv, payload, timeout, *, limit):
        op = json.loads(payload)[2]
        calls.append(op)
        result = memory_ssh._serve(payload)
        if op == "put_many" and calls.count(op) == 1:
            # Make the next pending task stale while its predecessor is in flight.
            (root / "task8.py").write_text("changed")
        return json.dumps(result).encode()

    monkeypatch.setattr(remote, "_request", transport)
    memory_pair.pair(
        root,
        SimpleNamespace(
            name="service",
            folder=str(room),
            init=True,
            ssh="host",
            remote_cli=CLI,
            via=None,
        ),
    )
    with closing(Board(root, "author")) as board:
        for i in range(10):
            task = f"task{i}"
            (root / f"{task}.py").write_text("initial")
            invoke(
                board,
                "work_create",
                {
                    "task": task,
                    "files": [f"{task}.py"],
                    "goal": "Check",
                    "context": f"First version {i}",
                    "next_step": "Review",
                },
            )
            command("track", task)
    with pytest.raises(Problem, match="memory_sync_retry"):
        sync()
    assert calls == ["init", "pull", "put_many"]
    assert len(list(room.glob("*.json"))) == 8
    calls.clear()
    assert sync()["sent"] == 2
    assert calls == ["pull", "put_many"]
    assert not any("First version 8" in p.read_text() for p in room.glob("*.json"))
    calls.clear()
    assert sync()["sent"] == 0
    assert calls == ["pull"]

    with memory_folder.open_folder(None, room) as local:
        stream = team.stream("service", local.channel)
        for i in range(3):
            assert local.put(stream, *team_record(f"remote{i}", stream=stream))
    calls.clear()
    assert sync()["received"] == 3
    assert calls == ["pull"]
