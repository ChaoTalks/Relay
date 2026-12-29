"""Filesystem transport contracts for immutable working notes."""

import hashlib
import os
import re
from concurrent.futures import ThreadPoolExecutor

import pytest

from local_mcp import memory
from local_mcp import memory_folder as transport
from local_mcp.store import Problem

BRIEF = {
    "goal": "One",
    "context": "first",
    "constraints": "",
    "evidence": "",
    "next_step": "Review",
}
NOTE = memory.make_packet("selected", BRIEF, [])
REV = NOTE["revision"]
DATA = memory.encode(NOTE)
FILE = hashlib.sha256(b"selected").hexdigest() + "." + REV + ".json"


@pytest.fixture
def paths(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    return root, tmp_path / "room"


def test_initialization_is_explicit_and_stable(paths):
    root, room = paths
    with pytest.raises(Problem, match="folder_unavailable"), transport.open_folder(root, room):
        pass
    assert not room.exists()
    room.mkdir(mode=0o700)
    with pytest.raises(Problem, match="folder_not_initialized"), transport.open_folder(root, room):
        pass
    with transport.open_folder(root, room, init=True) as first:
        channel = first.channel
        assert re.fullmatch("[a-f0-9]{32}", channel)
        assert first.put("selected", REV, DATA)
        assert not first.put("selected", REV, DATA)
        assert first.revisions("other") == set()
        assert first.revisions("selected") == {REV}
        assert (room / FILE).read_bytes() == DATA
    with transport.open_folder(None, room, init=True) as second:
        assert second.channel == channel
        assert second.read("selected", REV) == DATA
        with pytest.raises(Problem, match="folder_conflict"):
            second.put("selected", REV, b"rewrite\n")
        assert second.read("selected", REV) == DATA
    with transport.open_folder(root, room.with_name("second"), init=True) as other:
        assert other.channel != channel


def test_concurrent_first_writers_publish_one_complete_frame(paths):
    def publish(_):
        with transport.open_folder(*paths, init=True) as box:
            return box.channel, box.put("selected", REV, DATA)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(publish, range(8)))
    assert len({channel for channel, _ in results}) == 1
    assert sum(created for _, created in results) == 1
    assert {p.name for p in paths[1].iterdir()} == {transport.MARKER, FILE}


def test_listing_revalidates_known_packets_after_damage_or_replacement(paths):
    path = paths[1] / FILE
    with transport.open_folder(*paths, init=True) as box:
        box.put("selected", REV, DATA)
        assert box.revisions("selected") == {REV}
        path.write_bytes(DATA[:-1])
        assert box.revisions("other") == set()
        with pytest.raises(Problem, match="folder_incomplete"):
            box.revisions("selected")
        path.write_bytes(DATA)
        assert box.revisions("selected") == {REV}
        original = path.stat()
        path.write_bytes(DATA.replace(b"first", b"other"))
        os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
        with pytest.raises(Problem, match="memory_checksum_mismatch"):
            box.revisions("selected")
        path.write_bytes(memory.encode(memory.make_packet("selected", BRIEF, [REV])))
        with pytest.raises(Problem, match="memory_checksum_mismatch"):
            box.revisions("selected")
        path.write_bytes(memory.encode(memory.make_packet("other", BRIEF, [])))
        with pytest.raises(Problem, match="invalid_memory"):
            box.revisions("selected")
        path.write_bytes(DATA)
        assert box.revisions("selected") == {REV}


def test_polling_only_rereads_changed_packets(paths, monkeypatch):
    reads = []
    read = transport.folder._read

    def record(fd, path, limit):
        if transport.PACKET.fullmatch(path):
            reads.append(path)
        return read(fd, path, limit)

    with transport.open_folder(*paths, init=True) as box:
        box.put("selected", REV, DATA)
        monkeypatch.setattr(transport.folder, "_read", record)
        assert box.revisions("selected") == {REV}
        assert reads == [FILE]
    with transport.open_folder(*paths) as box:
        assert box.revisions("selected") == {REV}
        assert reads == [FILE]
        newer = memory.make_packet("selected", BRIEF, [REV])
        new_file = FILE.replace(REV, newer["revision"])
        (paths[1] / new_file).write_bytes(memory.encode(newer))
        assert box.revisions("selected") == {REV, newer["revision"]}
        assert reads == [FILE, new_file]


def test_partial_delivery_does_not_become_a_valid_frame(paths):
    _, room = paths
    with transport.open_folder(*paths, init=True) as box:
        (room / ("." + FILE + ".a5cdef")).write_bytes(b"partial")
        assert not box.revisions("selected")
        (room / FILE).write_bytes(DATA[:-1])
        with pytest.raises(Problem, match="folder_incomplete"):
            box.read("selected", REV)
        (room / FILE).write_bytes(DATA)
        assert box.read("selected", REV) == DATA
        with pytest.raises(Problem, match="folder_incomplete"):
            box.put("other", REV, DATA[:-1])
        with pytest.raises(Problem, match="folder_too_large"):
            box.put("other", REV, b"x" * transport.LIMIT + b"\n")
        with pytest.raises(Problem, match="folder_invalid_id"):
            box.read("selected", "../outside")


def test_syncthing_staging_is_ignored_until_atomic_delivery(paths):
    _, room = paths
    room.mkdir(mode=0o700)
    marker = room / f".syncthing.{transport.MARKER}.tmp"
    marker.write_bytes(b"0" * 32 + b"\n")
    with pytest.raises(Problem, match="folder_not_initialized"), transport.open_folder(*paths):
        pass
    marker.rename(room / transport.MARKER)
    packet = room / f".syncthing.{FILE}.tmp"
    packet.write_bytes(DATA[:-1])
    with transport.open_folder(*paths) as box:
        assert not box.revisions("selected")
        packet.write_bytes(DATA)
        assert not box.revisions("selected")
        packet.rename(room / FILE)
        assert box.revisions("selected") == {REV}
        assert box.read("selected", REV) == DATA


@pytest.mark.parametrize(
    "filename",
    [
        ".syncthing.notes.json.tmp",
        f".syncthing.{FILE}.tmp.extra",
        f".syncthing.{FILE[:-5]}.sync-conflict-20261229-090000-ABCDEF.json.tmp",
        f"{FILE[:-5]}.sync-conflict-20261229-090000-ABCDEF.json",
        ".stfolder",
    ],
)
def test_syncthing_exceptions_never_cover_other_files_or_conflicts(paths, filename):
    with transport.open_folder(*paths, init=True) as box:
        (paths[1] / filename).write_bytes(DATA)
        with pytest.raises(Problem, match="folder_unexpected_file"):
            box.revisions("selected")


@pytest.mark.parametrize("kind", ["hardlink", "symlink"])
def test_syncthing_staging_names_cannot_hide_links(paths, kind):
    root, room = paths
    target = root / "private"
    target.write_bytes(DATA)
    with transport.open_folder(*paths, init=True) as box:
        temp = room / f".syncthing.{FILE}.tmp"
        if kind == "hardlink":
            os.link(target, temp)
        else:
            temp.symlink_to(target)
        with pytest.raises(Problem, match="folder_unsafe_file"):
            box.revisions("selected")


def test_failed_link_leaves_no_partial_packet(paths, monkeypatch):
    with transport.open_folder(*paths, init=True) as box:

        def fail(*args, **kwargs):
            raise OSError("volume unavailable")

        monkeypatch.setattr(os, "link", fail)
        with pytest.raises(Problem, match="folder_unavailable"):
            box.put("selected", REV, DATA)
        assert [p.name for p in paths[1].iterdir()] == [transport.MARKER]


def test_full_room_still_allows_an_identical_retry(paths, monkeypatch):
    monkeypatch.setattr(transport, "MAX_FILES", 2)
    with transport.open_folder(*paths, init=True) as box:
        assert box.put("selected", REV, DATA)
        assert not box.put("selected", REV, DATA)
        with pytest.raises(Problem, match="folder_full"):
            box.put("other", REV, DATA)


@pytest.mark.parametrize("kind", ["hardlink", "symlink", "pipe", "directory"])
def test_unsafe_packets_are_rejected_before_read_or_publish(paths, kind):
    root, room = paths
    target = root / "private"
    target.write_bytes(DATA)
    with transport.open_folder(*paths, init=True) as box:
        packet = room / FILE
        if kind == "hardlink":
            os.link(target, packet)
        elif kind == "symlink":
            packet.symlink_to(target)
        elif kind == "pipe":
            os.mkfifo(packet)
        else:
            packet.mkdir()
        with pytest.raises(Problem, match="folder_unsafe_file"):
            box.read("selected", REV)
        with pytest.raises(Problem, match="folder_unsafe_file"):
            box.put("selected", REV, DATA)
    assert target.read_bytes() == DATA


def test_room_cannot_move_inside_project_or_replace_channel(paths):
    root, room = paths
    with (
        pytest.raises(Problem, match="folder_inside_project"),
        transport.open_folder(root, root / "nested", init=True),
    ):
        pass
    assert not (root / "nested").exists()
    alias = room.with_name("alias")
    alias.symlink_to(root, target_is_directory=True)
    with pytest.raises(Problem), transport.open_folder(root, alias / "nested", init=True):
        pass
    assert not (root / "nested").exists()
    with transport.open_folder(*paths, init=True) as box:
        (room / transport.MARKER).write_bytes(b"0" * 32 + b"\n")
        with pytest.raises(Problem, match="folder_conflict"):
            box.put("selected", REV, DATA)
    assert not (room / FILE).exists()


def test_unrelated_directory_is_not_converted(paths):
    _, room = paths
    room.mkdir(mode=0o700)
    (room / "notes.txt").write_text("local")
    with (
        pytest.raises(Problem, match="folder_unexpected_file"),
        transport.open_folder(*paths, init=True),
    ):
        pass
    assert not (room / transport.MARKER).exists()
