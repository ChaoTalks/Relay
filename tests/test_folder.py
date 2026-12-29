"""Real isolated local mailboxes. No cloud account, model call, or real project involved."""

import argparse
import os
import shutil
import sys
from contextlib import closing
from io import StringIO
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from local_mcp import exchange, folder
from local_mcp.peer import Peer
from local_mcp.server import invoke
from local_mcp.store import Board, Problem

SOURCE = {
    "task": "strict",
    "goal": "Check dates",
    "next_step": "Review differences",
    "context": "safe facts",
    "files": ["internal.txt"],
}


@pytest.fixture
def case(tmp_path):
    root, box = tmp_path / "job", tmp_path / "mailbox"
    root.mkdir()
    (root / "internal.txt").write_text("DO_NOT_SHARE_FILE")
    with closing(Board(root, "host")) as b:
        invoke(b, "work_create", {**SOURCE, "context": "DO_NOT_SHARE_HISTORY"})
        invoke(b, "work_claim", {"task": "strict", "version": 1})
        invoke(
            b,
            "work_handoff",
            {
                "task": "strict",
                "version": 2,
                "to": "other",
                "context": "safe facts",
                "evidence": "checked",
                "next_step": "review this",
            },
        )
    return root, box


def op(root, box, *flags):
    parser = argparse.ArgumentParser()
    folder.add_parser(parser.add_subparsers(required=True))
    args = parser.parse_args(["folder", "--folder", str(box), *flags])
    return folder.run(root, args)


def send(root, box, *flags):
    return op(root, box, "--task", "strict", *flags)


def test_roundtrip_over_two_directories(case, tmp_path, monkeypatch):
    root, box = case
    issued = send(root, box)
    assert issued["status"] == "open" and send(root, box) == issued
    key = issued["id"]
    assert folder.ID.fullmatch(key)
    assert sorted(p.name for p in box.iterdir()) == sorted([folder.MARKER, key + ".brief.json"])
    remote = tmp_path / "mirror"
    shutil.copytree(box, remote)
    assert op(tmp_path, remote, "--pending") == {"pending": [key]}
    packet = op(tmp_path, remote, "--read", key)
    assert set(packet) == {"id", "version", "brief"}
    assert packet["version"] == 3 and "safe facts" in packet["brief"]
    for word in ("DO_NOT_SHARE", str(root), "strict", "internal.txt", "workspace.sqlite3"):
        assert word not in str(packet)
    monkeypatch.setattr(sys, "stdin", StringIO("Please check the latest date.\n"))
    assert op(tmp_path, remote, "--reply", key) == {"created": True, "id": key}
    assert not folder.pending(remote) and folder.pending(box) == [key]
    assert not folder.send_reply(remote, key, "Please check the latest date.")["created"]
    with pytest.raises(Problem, match="folder_conflict"):
        folder.send_reply(remote, key, "Different")
    reply = key + ".reply.json"
    shutil.copyfile(remote / reply, box / reply)
    received = send(root, box)
    assert received["status"] == "answered" and received["created"]
    assert send(root, box) == {**received, "created": False}
    assert received["task"] != "strict"
    with closing(Board(root, "host")) as b:
        assert invoke(b, "work_read", {"task": "strict"})["version"] == 3
        item = invoke(b, "work_read", {"task": received["task"]})
        assert item["to"] == "codex" and "Please check the latest date." in item["context"]
    assert not (remote / ".agent-space").exists()


def test_incremental_reply_can_be_retried_from_the_folder_cli(case, monkeypatch):
    root, box = case
    key = send(*case)["id"]
    peer = Peer(box, key, True, changes=True)
    peer.call("relay_read", {"id": key})
    answer = "复核完成。\nNo changes."
    assert peer.call("relay_reply", {"id": key, "answer": answer})["created"]
    monkeypatch.setattr(sys, "stdin", StringIO(answer + "\n"))
    assert op(root, box, "--reply", key) == {"id": key, "created": False}
    with pytest.raises(Problem, match="folder_conflict"):
        peer.call("relay_reply", {"id": key, "answer": "Replace"})
    assert send(*case)["status"] == "answered"


def test_full_mailbox_accepts_replays_without_spending_another_slot(case, monkeypatch):
    _, box = case
    monkeypatch.setattr(folder, "MAX_FILES", 2)
    offer = send(*case)
    key = offer["id"]
    (box / ".DS_Store").touch()
    assert send(*case) == offer
    with pytest.raises(Problem, match="folder_full"):
        folder.send_reply(box, key, "OK")
    assert folder.pending(box) == [key]

    monkeypatch.setattr(folder, "MAX_FILES", 3)
    assert folder.send_reply(box, key, "OK")["created"]
    assert not folder.send_reply(box, key, "OK")["created"]
    with pytest.raises(Problem, match="folder_conflict"):
        folder.send_reply(box, key, "Changed")
    assert send(*case)["status"] == "answered"

    # A sync arriving from another machine could already have exceeded the limit.
    monkeypatch.setattr(folder, "MAX_FILES", 2)
    with pytest.raises(Problem, match="folder_full"):
        folder.send_reply(box, key, "OK")


def test_full_mailbox_does_not_publish_an_extra_brief(case, monkeypatch):
    root, box = case
    key = send(*case)["id"]
    monkeypatch.setattr(folder, "MAX_FILES", 2)
    exchange.revoke(root, "strict")
    with pytest.raises(Problem, match="folder_full"):
        send(*case)
    assert [entry.name for entry in box.glob("*.brief.json")] == [key + ".brief.json"]


def test_watch_does_not_reissue_on_change(case, monkeypatch):
    root, box = case
    original = exchange.issue
    count = []

    def spy(*a):
        count.append(1)
        return original(*a)

    def change(_):
        (root / "internal.txt").write_text("changed")

    monkeypatch.setattr(folder.exchange, "issue", spy)
    monkeypatch.setattr(folder.time, "sleep", change)
    with pytest.raises(Problem, match="muse_source_not_ready"):
        send(root, box, "--watch", "1")
    assert count == [1] and len(folder.pending(box)) == 1


def test_watch_reply_and_revoke(case, monkeypatch):
    root, box = case

    def receive(_):
        folder.send_reply(box, folder.pending(box)[0], "READY")

    monkeypatch.setattr(folder.time, "sleep", receive)
    result = send(root, box, "--watch", "2")
    assert result["created"] and result["status"] == "answered"
    exchange.revoke(root, "strict")
    monkeypatch.setattr(folder.time, "sleep", lambda _: exchange.revoke(root, "strict"))
    with pytest.raises(Problem, match="exchange_not_active"):
        send(root, box, "--watch", "2")
    assert len(folder.pending(box)) == 1


@pytest.mark.parametrize("value", ["-1", "86401", "inf", "nan"])
def test_bounded_watch(case, value):
    with pytest.raises(Problem, match="folder_invalid_watch"):
        send(*case, "--watch", value)


def test_watch_timeout(case):
    assert send(*case, "--watch", "0.005")["status"] == "timeout"


def test_only_empty_external_mailbox(case, tmp_path):
    root, box = case
    with pytest.raises(Problem, match="folder_inside_project"):
        send(root, root / "publish")
    assert not (root / "publish").exists()
    with pytest.raises(Problem, match="folder_unsafe_directory"):
        send(root, box / ".." / "other")
    box.mkdir(mode=0o700)
    with pytest.raises(Problem, match="folder_not_initialized"):
        folder.pending(box)
    (box / "private.txt").write_text("untouched")
    with pytest.raises(Problem, match="folder_unexpected_file"):
        send(root, box)
    assert not (box / folder.MARKER).exists()
    for unused in ("parent", "final"):
        alias = tmp_path / unused
        alias.symlink_to(box, target_is_directory=True)
        with pytest.raises(Problem):
            send(root, alias / "child" if unused == "parent" else alias)
    assert not (box / "child").exists()
    with closing(Board(root, "host")) as b:
        assert exchange.status(b, "strict")["status"] == "unshared"


@pytest.mark.parametrize("role", ["reply", "brief", "marker"])
@pytest.mark.parametrize("kind", ["soft", "hard", "fifo"])
def test_dont_read_linked_or_nonregular_files(case, tmp_path, role, kind):
    root, box = case
    key = send(*case)["id"]
    filename = folder.MARKER if role == "marker" else f"{key}.{role}.json"
    f = box / filename
    src = tmp_path / "linked"
    if f.exists():
        f.rename(src)
    else:
        src.write_text("PRIVATE")
    if kind == "soft":
        f.symlink_to(src)
    elif kind == "hard":
        f.hardlink_to(src)
    else:
        os.mkfifo(f)
    with pytest.raises(Problem, match="folder_unsafe_file"):
        send(root, box)
    with closing(Board(root, "host")) as b:
        assert exchange.status(b, "strict")["status"] == "open"


@pytest.mark.parametrize("id_", ["../x", "/etc/passwd", "a" * 31, "F" * 32, None])
def test_bad_id(case, id_):
    send(*case)
    with pytest.raises(Problem, match="folder_invalid_id"):
        folder.get_brief(case[1], id_)
    if id_ is not None:  # None explicitly selects inbox mode.
        with pytest.raises(Problem, match="folder_invalid_id"):
            folder.pending(case[1], selected=id_)


def test_missing_scoped_id_never_falls_back_to_inbox(case, monkeypatch):
    key = send(*case)["id"]
    missing = ("0" if key[0] != "0" else "1") + key[1:]
    monkeypatch.setattr(folder, "_brief", lambda *_: pytest.fail("unexpected brief access"))
    assert folder.pending(case[1], selected=missing) == []


@pytest.mark.parametrize("answer", [None, "x" * 1801, "", "api_key=xxx", "/private/facts.txt"])
def test_bad_answer(case, answer):
    key = send(*case)["id"]
    with pytest.raises(Problem, match="folder_invalid_answer"):
        folder.send_reply(case[1], key, answer)
    assert folder.pending(case[1]) == [key]


def test_conflicting_cloud_copy_and_malformed_packets(case):
    root, box = case
    key = send(root, box)["id"]
    folder.send_reply(box, key, "OK")
    reply = box / (key + ".reply.json")
    raw = reply.read_bytes()
    duplicate = box / (key + ".reply (conflict).json")
    duplicate.write_bytes(raw)
    with pytest.raises(Problem, match="folder_unexpected_file"):
        send(*case)
    duplicate.unlink()
    for data, error in [
        (raw[:-1], "folder_incomplete"),
        (b'{"id":', "folder_incomplete"),
        (b"x" * (folder.MAX_REPLY + 1), "folder_too_large"),
        (b"[]\n", "folder_invalid_packet"),
        (b"\xff\n", "folder_invalid_packet"),
        (raw.replace(key.encode(), b"z" * 32), "folder_invalid_packet"),
        (b'{"answer":"old",' + raw[1:], "folder_invalid_packet"),
        (raw.replace(b'"brief_sha256":"', b'"brief_sha256":"0'), "folder_conflict"),
    ]:
        reply.write_bytes(data)
        with pytest.raises(Problem, match=error):
            send(*case)
    reply.write_bytes(raw)
    assert send(*case)["created"]


def test_hash_pin_before_or_after_answer(case):
    root, box = case
    key = send(root, box)["id"]
    brief = box / (key + ".brief.json")
    original = brief.read_bytes()
    seen = folder.get_brief(box, key)
    brief.write_bytes(original.replace(b"safe facts", b"new facts"))
    with pytest.raises(Problem, match="folder_conflict"):
        folder.send_reply(box, key, "reviewed", expected_brief=seen)
    folder.send_reply(box, key, "reviewed")
    with pytest.raises(Problem, match="folder_conflict"):
        send(*case)
    brief.write_bytes(original)
    with pytest.raises(Problem, match="folder_conflict"):
        send(*case)
    with closing(Board(root, "host")) as b:
        assert exchange.status(b, "strict")["status"] == "open"
