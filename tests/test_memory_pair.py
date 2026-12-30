"""Exercise the real pairing CLI without connecting to SSH or a service manager."""

import json
import sqlite3
import sys
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_mcp import (
    memory_folder,
    memory_pair,
    memory_service,
    memory_ssh,
    memory_sync,
    pair,
    remote,
)
from local_mcp.server import invoke
from local_mcp.store import Board, Problem

NOTE = "progress"
HOST = "person@home-station"
CLI = "/opt/relay/local_mcp/pair.py"
VIA = "station.example.test"


@pytest.fixture
def cli(monkeypatch, capsys):
    def no_ssh(*args, **kwargs):
        pytest.fail("Unexpected SSH invocation")

    def service(root, name, action):
        assert action == "status"
        return {"running": False}

    monkeypatch.setattr(remote, "_request", no_ssh)
    monkeypatch.setattr(memory_service, "manage", service)

    def call(root, action, *args, error=None, code=0):
        argv = ["relay", "--project", str(root), "memory", action, NOTE, *map(str, args)]
        monkeypatch.setattr(sys, "argv", argv)
        try:
            pair.main()
        except SystemExit as exc:
            status = exc.code
        else:
            status = 0
        out, err = capsys.readouterr()
        if error:
            assert status == 2 and not out and "Traceback" not in err
            if error != "usage":
                assert json.loads(err)["error"] == error
            return None
        assert status == code and not err, err
        return json.loads(out.splitlines()[-1])

    return call


@pytest.fixture
def sites(tmp_path):
    a, b, folder = tmp_path / "first", tmp_path / "second", tmp_path / "shared room"
    a.mkdir()
    b.mkdir()
    return a, b, folder


def save(cli, root, task, parent=None):
    with closing(Board(root, "local")) as board:
        invoke(
            board,
            "work_create",
            {"task": task, "goal": "Check progress", "context": task, "next_step": "Review"},
        )
    return cli(root, "save", "--task", task, *(["--expect", parent] if parent else []))["revision"]


@pytest.mark.parametrize("existing", ["project", "workspace", "database"])
def test_handoff_unpaired_profile_has_no_side_effects(cli, sites, existing):
    root, _, _ = sites
    workspace = root / ".agent-space"
    database = workspace / "workspace.sqlite3"
    if existing != "project":
        with closing(Board(root, "local")):
            pass
        if existing == "workspace":
            database.unlink()
    files_before = sorted(root.rglob("*"))
    database_before = database.read_bytes() if database.exists() else None

    with pytest.raises(Problem) as exc:
        memory_pair.profile(root, NOTE)
    assert exc.value.details["error"] == "memory_not_paired"
    status = cli(root, "service", "status")
    assert status["running"] is False
    assert status["paired"] is False
    assert "last_sync" not in status
    assert sorted(root.rglob("*")) == files_before
    if database_before is not None:
        assert database.read_bytes() == database_before


def test_handoff_paired_profile_uses_read_only_board(cli, sites, monkeypatch):
    root, _, folder = sites
    paired = cli(root, "pair", "--folder", folder, "--init")

    def read_only_board(*args, **kwargs):
        assert kwargs.get("read_only") is True
        return Board(*args, **kwargs)

    monkeypatch.setattr(memory_pair, "Board", read_only_board)
    last_sync = dict.fromkeys(("observed", "state", "reason", "revision"))
    assert memory_pair.profile(root, NOTE) == {
        "name": NOTE,
        "target": json.dumps([str(folder), None, None, None], ensure_ascii=False),
        "channel": paired["channel"],
        **last_sync,
    }
    with pytest.raises(Problem) as exc:
        memory_pair.profile(root, "another-note")
    assert exc.value.details["error"] == "memory_not_paired"
    status = cli(root, "service", "status")
    assert status["running"] is False
    assert status["paired"] is True
    assert status["last_sync"] == last_sync


def test_profile_does_not_hide_database_errors_as_missing_pair(sites):
    root, _, _ = sites
    with closing(Board(root, "local")) as board:
        board.db.execute("CREATE TABLE memory_pairs(unexpected TEXT)")
    with pytest.raises(sqlite3.OperationalError):
        memory_pair.profile(root, NOTE)


def test_pair_does_not_publish_or_import_bodies(cli, sites, monkeypatch):
    a, b, room = sites
    current = save(cli, a, "first-draft")
    p = cli(a, "pair", "--folder", room, "--init")
    assert p["changed"] and p["transport"] == "folder"
    assert not list(room.glob("*.json"))
    assert cli(a, "sync", "--paired")["sent"] == 1
    with monkeypatch.context() as m:
        m.setattr(memory_folder._Folder, "revisions", lambda *args: pytest.fail("Pair read notes"))
        second = cli(b, "pair", "--folder", room)
        assert second == p
        assert cli(b, "pair", "--folder", room, "--init") == {**second, "changed": False}
        cli(b, "export", error="memory_not_found")
    assert cli(b, "sync", "--paired")["revision"] == current
    back = save(cli, b, "reviewed", current)
    assert cli(b, "sync", "--paired")["sent"] == 1
    assert cli(a, "sync", "--paired")["revision"] == back
    assert cli(a, "export") == cli(b, "export")
    again = cli(a, "sync", "--paired")
    assert again["received_bytes"] == again["sent_bytes"] == 0


def test_empty_channel_stays_pinned_across_retries_and_replacement(cli, sites):
    a, b, room = sites
    original = cli(a, "pair", "--folder", room, "--init")
    other = room.with_name("different")
    cli(a, "pair", "--folder", other, "--init", error="memory_pair_conflict")
    assert not other.exists()
    room.rename(other)
    cli(a, "pair", "--folder", room, "--init", error="folder_unavailable")
    assert not room.exists()
    assert cli(b, "pair", "--folder", room, "--init")["channel"] != original["channel"]
    cli(a, "pair", "--folder", room, error="memory_channel_changed")
    save(cli, a, "never-publish-here")
    cli(a, "sync", "--folder", room, error="memory_channel_changed")
    cli(a, "sync", "--paired", error="memory_channel_changed")
    report = cli(a, "service", "status")["last_sync"]
    assert report["state"] == "blocked" and report["reason"] == "memory_channel_changed"
    assert not list(room.glob("*.json"))


def test_unpaired_and_override_are_rejected_before_transport(cli, sites):
    a, _, room = sites
    assert not cli(a, "service", "status")["paired"]
    for action in ("start", "enable"):
        cli(a, "service", action, error="memory_not_paired")
    cli(a, "sync", "--paired", error="memory_not_paired")
    cli(a, "pair", "--folder", "relative", error="absolute_memory_folder_required")
    cli(a, "pair", "--folder", room, "--via", VIA, error="invalid_ssh_options")
    cli(a, "pair", "--folder", room, "--init")
    for flags in (
        ["--init"],
        ["--ssh", HOST],
        ["--remote-cli", CLI],
        ["--ssh", HOST, "--remote-cli", CLI],
    ):
        cli(a, "sync", "--paired", *flags, error="paired_sync_override")
    for flag in ("--folder", "--via"):
        cli(a, "sync", "--paired", flag, "another", error="usage")
    assert cli(a, "service", "status")["last_sync"] == dict.fromkeys(
        ("observed", "state", "reason", "revision")
    )


def test_paired_watch_records_offline_then_recovers_without_pairing_again(cli, sites, monkeypatch):
    a, _, room = sites
    channel = cli(a, "pair", "--folder", room, "--init")["channel"]
    head = save(cli, a, "checkpoint")
    missing = room.rename(room.with_name("unavailable"))
    now = 0

    def restore(delay):
        nonlocal now
        before = memory_pair.profile(a, NOTE)
        assert before["channel"] == channel
        assert before["state"] == "offline" and before["reason"] == "folder_unavailable"
        missing.rename(room)
        now += delay

    monkeypatch.setattr(memory_sync, "time", SimpleNamespace(monotonic=lambda: now, sleep=restore))
    result = cli(a, "sync", "--paired", "--watch", "1")
    assert result["sent"] == 1 and result["revision"] == head
    status = cli(a, "service", "status")["last_sync"]
    assert status["state"] == "current" and status["reason"] is None
    assert status["revision"] == head
    cli(a, "forget", "--expect", head)
    assert not cli(a, "pair", "--folder", room)["changed"]
    assert cli(a, "sync", "--paired", code=1)["status"] == "forgotten"
    cli(a, "export", error="memory_not_found")


def test_conflicting_paired_notes_keep_both_tips_until_resolution(cli, sites):
    a, b, room = sites
    cli(a, "pair", "--folder", room, "--init")
    cli(b, "pair", "--folder", room)
    left, right = save(cli, a, "left"), save(cli, b, "right")
    cli(a, "sync", "--paired")
    for root, rev in ((b, right), (a, left)):
        assert cli(root, "sync", "--paired", code=1)["status"] == "conflict"
        assert not cli(root, "pair", "--folder", room)["changed"]
        status = cli(root, "service", "status")["last_sync"]
        assert status["state"] == "conflict" and status["revision"] == rev
        assert status["observed"] > 0 and status["reason"] is None
    tips = cli(a, "conflicts")
    assert cli(b, "conflicts") == tips
    merged = cli(a, "resolve", "--expect", tips["token"], "--take", right)
    for root in (a, b):
        assert cli(root, "sync", "--paired")["revision"] == merged["revision"]
        assert cli(root, "service", "status")["last_sync"]["state"] == "current"
        assert cli(root, "conflicts")["tips"] == []


def test_overlay_route_keeps_original_key_and_does_not_repair_on_change(cli, sites, monkeypatch):
    a, _, room = sites
    calls = []

    def ssh(argv, data, timeout, *, limit):
        assert argv[-3:] == ["--", HOST, "python3 -IB /opt/relay/local_mcp/memory_ssh.py"]
        assert {
            "HostName=" + VIA,
            "HostKeyAlias=home-station",
            "StrictHostKeyChecking=yes",
            "UpdateHostKeys=no",
            "VerifyHostKeyDNS=no",
            "PermitLocalCommand=no",
            "ControlPath=none",
            "BatchMode=yes",
            "ClearAllForwardings=yes",
            "ForwardAgent=no",
        } <= set(argv)
        assert [k for k in argv if k.startswith("HostName=")] == ["HostName=" + VIA]
        assert not any(str(room) in k for k in argv)
        calls.append(json.loads(data)[2])
        return json.dumps(memory_ssh._serve(data)).encode()

    monkeypatch.setattr(remote, "_request", ssh)
    args = ["--folder", room, "--ssh", HOST, "--remote-cli", CLI, "--via"]
    save(cli, a, "unpublished")
    assert cli(a, "pair", *args, VIA, "--init")["transport"] == "ssh"
    assert not cli(a, "pair", *args, VIA, "--init")["changed"]
    cli(a, "pair", *args, "other.example.test", error="memory_pair_conflict")
    assert calls == ["init", "open"]
    assert cli(a, "sync", "--paired")["sent"] == 1
    assert calls == ["init", "open", "open", "revisions", "put"]


@pytest.mark.parametrize(
    "via", ["", "-oProxyCommand=x", "x y", "x@host", "x;true", "x\n", "%h", "a" * 254, 42]
)
def test_invalid_route_never_contacts_ssh(monkeypatch, via):
    monkeypatch.setattr(
        remote, "_request", lambda *a, **kw: pytest.fail("Unexpected SSH invocation")
    )
    with (
        pytest.raises(Problem, match="invalid_ssh_options"),
        memory_ssh.open_ssh(HOST, CLI, "/tmp/room", via=via),
    ):
        pytest.fail("Unsafe route accepted")
