"""Working notes in separate local databases, with a sometimes disconnected folder."""

import json
import shutil
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest

from local_mcp.server import invoke
from local_mcp.store import Board

PROGRAM = Path(__file__).resolve().parents[1] / "local_mcp/pair.py"
NAME = "limits"


def command(root, *args):
    return [sys.executable, "-IB", str(PROGRAM), "--project", str(root), "memory", *args]


def cli(root, *args, packet=None, reject=False):
    result = subprocess.run(
        command(root, *args),
        cwd=root,
        input=json.dumps(packet) if packet else "",
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert "Traceback" not in result.stderr
    if reject:
        assert result.returncode != 0
        return
    assert result.stdout, result.stderr
    data = json.loads(result.stdout)
    assert result.returncode == 0 or data.get("status") in ("conflict", "forgotten"), result.stderr
    return data


def save(root, task, previous=None, *, name=NAME):
    with closing(Board(root, "owner")) as board:
        invoke(
            board,
            "work_create",
            {"task": task, "goal": "Review limits", "context": task, "next_step": "Verify"},
        )
    guard = ["--expect", previous] if previous else []
    return cli(root, "save", name, "--task", task, *guard)["revision"]


def sync(root, room, *args, reject=False):
    return cli(root, "sync", NAME, "--folder", str(room), *args, reject=reject)


@pytest.fixture
def shared(tmp_path):
    home, peer, room = tmp_path / "laptop", tmp_path / "工作站", tmp_path / "shared room"
    home.mkdir()
    peer.mkdir()
    first = save(home, "start")
    sent = sync(home, room, "--init")
    assert sent["sent"] == 1 and sent["status"] == "current"
    received = sync(peer, room)
    assert received["channel"] == sent["channel"] and received["received"] == 1
    assert received["revision"] == first
    return home, peer, room, first


def test_restart_transfers_only_the_selected_latest_note(shared):
    home, peer, room, first = shared
    save(home, "unrelated", name="private")
    middle = save(home, "draft", first)
    newest = save(home, "verified", middle)
    assert cli(peer, "export", NAME)["revision"] == first
    assert sync(home, room)["sent"] == 1
    assert sync(peer, room)["revision"] == newest
    assert cli(peer, "export", NAME)["brief"]["context"] == "verified"
    assert len(cli(peer, "list")["memories"]) == 1
    files = list(room.glob("*.json"))
    assert len(files) == 2
    for file in files:
        assert b"draft" not in file.read_bytes() and b"unrelated" not in file.read_bytes()
    for project in (home, peer):
        again = sync(project, room)
        assert again["sent"] == again["received"] == 0
        assert again["sent_bytes"] == again["received_bytes"] == 0
    with closing(Board(peer, "reader", read_only=True)) as board:
        assert not invoke(board, "workspace_brief", {})["tasks"]
    back = save(peer, "returned", newest)
    sync(peer, room)
    assert sync(home, room)["revision"] == back


def test_out_of_order_delivery_never_rolls_back(shared, tmp_path):
    home, peer, room, first = shared
    mirror = shutil.copytree(room, tmp_path / "provider")
    middle = save(home, "second", first)
    sync(home, room)
    newest = save(home, "third", middle)
    sync(home, room)
    for revision in (newest, middle):
        (packet,) = room.glob(f"*.{revision}.json")
        shutil.copy2(packet, mirror)
        result = sync(peer, mirror)
        assert result["status"] == "current" and result["revision"] == newest


def test_late_delivery_invalidates_conflict_preview(shared, tmp_path):
    # Sync.tla staleReview counterexample: Deliver(1), Preview, Deliver(2), Resolve.
    home, peer, room, first = shared
    mirror = shutil.copytree(room, tmp_path / "offline")
    local = save(peer, "right", first)
    draft = save(home, "draft", first)
    sync(home, room)
    final = save(home, "final", draft)
    sync(home, room)

    def deliver(revision):
        (packet,) = room.glob(f"*.{revision}.json")
        shutil.copy2(packet, mirror)
        assert sync(peer, mirror)["status"] == "conflict"
        preview = cli(peer, "conflicts", NAME)
        assert {p["revision"] for p in preview["tips"]} == {local, revision}
        return preview

    before = deliver(draft)
    after = deliver(final)
    assert before["token"] != after["token"]
    # The chosen side is still valid. Only the other side changed.
    result = subprocess.run(
        command(peer, "resolve", NAME, "--expect", before["token"], "--take", local),
        cwd=peer,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert (
        result.returncode != 0 and json.loads(result.stderr)["error"] == "memory_conflict_changed"
    )
    assert cli(peer, "conflicts", NAME) == after
    resolved = cli(peer, "resolve", NAME, "--expect", after["token"], "--take", local)
    assert resolved["chosen"] == local
    sync(peer, mirror)
    assert sync(home, mirror)["revision"] == resolved["revision"]


def test_split_branches_wait_for_review_and_then_converge(shared, tmp_path):
    home, peer, room, first = shared
    mirror = shutil.copytree(room, tmp_path / "offline")
    a = save(home, "apple", first)
    b = save(peer, "orange", first)
    sync(home, room)
    sync(peer, mirror)
    (packet,) = mirror.glob(f"*.{b}.json")
    shutil.copy2(packet, room)
    newcomer = tmp_path / "new"
    newcomer.mkdir()
    for project, local in ((home, a), (peer, b), (newcomer, None)):
        seen = sync(project, room)
        assert seen["status"] == "conflict" and seen["revision"] == local
        notes = cli(project, "conflicts", NAME)
        assert {v["revision"]: v["brief"]["context"] for v in notes["tips"]} == {
            a: "apple",
            b: "orange",
        }
    assert not cli(newcomer, "list")["memories"]
    token = cli(home, "conflicts", NAME)["token"]
    cli(home, "resolve", NAME, "--expect", "0" * 64, "--take", b, reject=True)
    cli(home, "resolve", NAME, "--expect", token, "--take", first, reject=True)
    assert cli(home, "export", NAME)["revision"] == a
    cli(home, "resolve", NAME, "--expect", token, "--take", b)
    resolved = cli(home, "export", NAME)
    assert {first, a, b} <= set(resolved["parents"])
    assert resolved["revision"] not in {a, b} and resolved["brief"]["context"] == "orange"
    assert sync(home, room)["sent"] == 1
    for project in (peer, newcomer):
        assert sync(project, room)["status"] == "current"
        assert cli(project, "export", NAME) == resolved


def test_handoff_compact_conflicts_keep_revision_order_and_resolution_token(shared, tmp_path):
    home, peer, room, first = shared
    mirror = shutil.copytree(room, tmp_path / "offline")
    local = save(home, "apple", first)
    remote = save(peer, "orange", first)
    sync(home, room)
    sync(peer, mirror)
    (packet,) = mirror.glob(f"*.{remote}.json")
    shutil.copy2(packet, room)
    assert sync(home, room)["status"] == "conflict"

    full = cli(home, "conflicts", NAME)
    assert full["name"] == NAME and full["token"]
    assert {tip["revision"]: tip["brief"]["context"] for tip in full["tips"]} == {
        local: "apple",
        remote: "orange",
    }
    compact = cli(home, "conflicts", NAME, "--compact")
    assert compact == {
        "name": NAME,
        "token": full["token"],
        "tips": [{"revision": tip["revision"]} for tip in full["tips"]],
    }
    resolved = cli(home, "resolve", NAME, "--expect", compact["token"], "--take", remote)
    assert resolved["chosen"] == remote


def test_three_versions_need_an_explicit_revision(shared, tmp_path):
    home, peer, room, first = shared
    third = tmp_path / "third"
    third.mkdir()
    sync(third, room)
    for site, text in ((home, "one"), (peer, "two"), (third, "three")):
        save(site, text, first)
        sync(site, room)
    sync(home, room)
    result = cli(home, "conflicts", NAME, "--compare")
    assert result["differences"] == ["context"]
    assert len(result["tips"]) == 3
    assert all("choice" not in tip for tip in result["tips"])
    resolve = ("resolve", NAME, "--expect", result["token"])
    cli(home, *resolve, "--choose", "A", reject=True)
    pick = result["tips"][0]["revision"]
    assert cli(home, *resolve, "--take", pick)["chosen"] == pick


def test_handoff_compact_conflicts_without_divergence(shared):
    home, _, _, _ = shared
    assert cli(home, "conflicts", NAME, "--compact") == {
        "name": NAME,
        "token": None,
        "tips": [],
    }


def test_forget_suppresses_even_later_remote_changes_until_explicit_import(shared):
    home, peer, room, first = shared
    cli(peer, "forget", NAME, "--expect", first)
    assert sync(peer, room)["status"] == "forgotten"
    newest = save(home, "newer", first)
    sync(home, room)
    assert sync(peer, room)["status"] == "forgotten"
    assert not cli(peer, "list")["memories"]
    cli(peer, "import", NAME, packet=cli(home, "export", NAME))
    assert sync(peer, room)["revision"] == newest


def test_replaced_directory_never_receives_a_bound_note(shared, tmp_path):
    home, peer, room, first = shared
    room.rename(tmp_path / "original")
    other = tmp_path / "other"
    other.mkdir()
    save(other, "different")
    sync(other, room, "--init")
    before = {p.name: p.read_bytes() for p in room.iterdir()}
    save(home, "never-leak", first)
    sync(home, room, reject=True)
    assert {p.name: p.read_bytes() for p in room.iterdir()} == before
    assert cli(peer, "export", NAME)["revision"] == first


def test_packet_with_mismatched_filename_blocks_import_until_repaired(shared):
    home, peer, room, first = shared
    latest = save(home, "verified", first)
    sync(home, room)
    (path,) = room.glob(f"*.{latest}.json")
    other = path.with_name(path.name.replace(latest, "0" * 64))
    path.rename(other)
    sync(peer, room, reject=True)
    assert cli(peer, "export", NAME)["revision"] == first
    other.rename(path)
    assert sync(peer, room)["revision"] == latest


def test_one_watcher_observes_two_successive_checkpoints_without_restarting(shared):
    home, peer, room, revision = shared
    args = command(peer, "sync", NAME, "--folder", str(room), "--watch", "30")
    with subprocess.Popen(args, cwd=peer, stdout=subprocess.DEVNULL) as receiver:
        try:
            for update in ("prepared", "tested"):
                revision = save(home, update, revision)
                sync(home, room)
                deadline = time.monotonic() + 10
                while cli(peer, "export", NAME)["revision"] != revision:
                    assert receiver.poll() is None and time.monotonic() < deadline
                    time.sleep(0.1)
        finally:
            receiver.terminate()


def test_forget_conflict_only_checks_all_reviewed_tips(shared, tmp_path):
    home, peer, room, first = shared
    newcomer = tmp_path / "newcomer"
    newcomer.mkdir()
    local = save(home, "one", first)
    save(peer, "two", first)
    sync(home, room)
    sync(peer, room)
    assert sync(newcomer, room)["status"] == "conflict"
    old = cli(newcomer, "conflicts", NAME)
    assert len(old["tips"]) == 2 and not cli(newcomer, "list")["memories"]
    # The originating device can advance its own branch while review is pending.
    save(home, "three", local)
    sync(home, room)
    sync(newcomer, room)
    fresh = cli(newcomer, "conflicts", NAME)
    assert old["token"] != fresh["token"]
    cli(newcomer, "resolve", NAME, "--expect", old["token"], "--choose", "A", reject=True)
    cli(newcomer, "forget", NAME, "--expect", old["token"], reject=True)
    cli(newcomer, "forget", NAME, "--expect", fresh["tips"][0]["revision"], reject=True)
    assert cli(newcomer, "conflicts", NAME) == fresh
    assert cli(newcomer, "forget", NAME, "--expect", fresh["token"])["changed"]
    assert cli(newcomer, "conflicts", NAME)["tips"] == []
    assert sync(newcomer, room)["status"] == "forgotten"
    assert not cli(newcomer, "list")["memories"]
    assert sync(peer, room)["status"] == "conflict"


@pytest.mark.parametrize("probe", ["empty", "invalid", "failed_send"])
def test_unfinished_first_exchange_does_not_pin_a_channel(shared, tmp_path, probe):
    from local_mcp import memory_folder, memory_sync
    from local_mcp.store import Problem

    _, _, good, revision = shared
    target, other = tmp_path / "target", tmp_path / "other"
    target.mkdir()
    with memory_folder.open_folder(target, other, init=True) as box:
        if probe == "empty":
            assert memory_sync.sync_once(target, NAME, box)["revision"] is None
        elif probe == "invalid":
            box.put(NAME, "0" * 64, b"{}\n")
            with pytest.raises(Problem):
                memory_sync.sync_once(target, NAME, box)
        else:
            assert save(target, "start") == revision

            def unavailable(*_):
                raise Problem("folder_unavailable")

            box.put = unavailable
            with pytest.raises(Problem, match="folder_unavailable"):
                memory_sync.sync_once(target, NAME, box)
    result = sync(target, good)
    assert result["status"] == "current" and result["revision"] == revision
    sync(target, other, reject=True)


def test_forget_during_read_cancels_pending_upload(shared):
    from local_mcp import memory_folder, memory_sync
    from local_mcp.store import Problem

    home, _, room, first = shared
    newest = save(home, "local", first)
    with memory_folder.open_folder(home, room) as box:
        revisions = box.revisions

        def interleave(name):
            ids = revisions(name)
            cli(home, "forget", NAME, "--expect", newest)
            return ids

        box.revisions = interleave
        with pytest.raises(Problem, match="memory_sync_retry"):
            memory_sync.sync_once(home, NAME, box)
        assert revisions(NAME) == {first}
    assert sync(home, room)["status"] == "forgotten"


def test_publish_serializes_only_same_note_forget(shared, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import contextmanager
    from threading import Event
    from types import SimpleNamespace

    from local_mcp import memory, memory_folder, memory_sync

    home, _, room, first = shared
    newest = save(home, "newest", first)
    unrelated = save(home, "unrelated", name="other")
    publishing, allow_return, forgetting = Event(), Event(), Event()
    lock = memory.note_lock

    @contextmanager
    def observed_lock(board, name):
        if board.actor == "relay-memory" and name == NAME:
            forgetting.set()
        with lock(board, name):
            yield

    monkeypatch.setattr(memory, "note_lock", observed_lock)
    with memory_folder.open_folder(home, room) as box, ThreadPoolExecutor(2) as pool:
        publish = box.put

        def blocked_put(*args):
            publishing.set()
            assert allow_return.wait(15)
            return publish(*args)

        box.put = blocked_put
        sender = pool.submit(memory_sync.sync_once, home, NAME, box)
        try:
            assert publishing.wait(5)
            opts = SimpleNamespace(memory_action="forget", name=NAME, expect=newest)
            deletion = pool.submit(memory.run, home, opts)
            assert forgetting.wait(5)
            # A second CLI using another note must be able to commit while both wait.
            assert cli(home, "forget", "other", "--expect", unrelated)["changed"]
            assert not deletion.done()
            assert cli(home, "export", NAME)["revision"] == newest
        finally:
            allow_return.set()
        assert sender.result(timeout=5)["sent"] == 1
        assert deletion.result(timeout=5)["changed"]
    assert sync(home, room)["status"] == "forgotten"


def test_concurrent_first_channels_cannot_both_receive_one_note(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from local_mcp import memory_folder, memory_sync
    from local_mcp.store import Problem

    home = tmp_path / "home"
    home.mkdir()
    save(home, "publish-once")
    rooms = (tmp_path / "one", tmp_path / "two")
    scans = Barrier(2, timeout=10)

    def compete(room):
        with memory_folder.open_folder(home, room, init=True) as box:
            revisions = box.revisions

            def aligned(name):
                ids = revisions(name)
                scans.wait()
                return ids

            box.revisions = aligned
            try:
                return memory_sync.sync_once(home, NAME, box)["status"]
            except Problem as exc:
                return exc.details["error"]

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(compete, rooms)) == ["current", "memory_sync_retry"]
    assert sorted(len(list(room.glob("*.json"))) for room in rooms) == [0, 1]


@pytest.mark.parametrize("link_type", ["symlink", "hardlink"])
def test_lock_file_alias_cannot_redirect_mutations(tmp_path, link_type):
    from local_mcp.store import SPACE, content_id

    home = tmp_path / "home"
    home.mkdir()
    with closing(Board(home, "owner")) as board:
        invoke(
            board,
            "work_create",
            {"task": "example", "goal": "check", "context": "ready", "next_step": "share"},
        )
    path = home / SPACE / f"memory-{content_id(NAME)}.lock"
    unrelated = tmp_path / "external"
    unrelated.write_text("must remain unchanged")
    if link_type == "symlink":
        path.symlink_to(unrelated)
    else:
        path.hardlink_to(unrelated)
    cli(home, "save", NAME, "--task", "example", reject=True)
    assert not cli(home, "list")["memories"]
    assert unrelated.read_text() == "must remain unchanged"
