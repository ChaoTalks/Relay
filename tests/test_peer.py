"""Exercise the real MCP peer as a child process in an independent working directory."""

import hashlib
import json
import select
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from local_mcp import exchange, folder
from local_mcp import peer as peer_module
from local_mcp.peer import Peer
from local_mcp.server import invoke
from local_mcp.store import Board, Problem

PROGRAM = [sys.executable, "-IB", str(ROOT / "local_mcp" / "pair.py")]


def cli(project, directory, task):
    result = subprocess.run(
        [*PROGRAM, "--project", str(project), "folder", "--folder", str(directory), "--task", task],
        cwd=project,
        capture_output=True,
        check=True,
        text=True,
        timeout=10,
    )
    return json.loads(result.stdout)


@pytest.fixture
def two_devices(tmp_path):
    source = tmp_path / "Sending project"
    target = tmp_path / "Receiving Mac"
    source.mkdir()
    target.mkdir()
    box = tmp_path / "Outgoing"
    mirror = target / "Incoming"
    # Exchange only frames, with no project database, credentials or hidden context.
    with closing(Board(source, "sender")) as host:
        for name in ("primary", "second"):
            invoke(
                host,
                "work_create",
                {
                    "task": name,
                    "goal": "Check scope",
                    "context": "details-" + name,
                    "next_step": "Verify local evidence",
                },
            )
        keys = [cli(source, box, name)["id"] for name in ("primary", "second")]
        shutil.copytree(box, mirror)
        yield host, box, mirror, keys
        assert not (target / ".agent-space").exists()
        assert not (mirror / ".agent-space").exists()


class Wire:
    def __init__(self, process):
        self.process = process
        self.count = 0

    def request(self, method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            self.count += 1
            msg["id"] = self.count
        self.process.stdin.write(json.dumps(msg) + "\n")
        self.process.stdin.flush()
        if notify:
            return None
        assert select.select([self.process.stdout], [], [], 5)[0], "peer response timeout"
        reply = json.loads(self.process.stdout.readline())
        assert reply["jsonrpc"] == "2.0" and reply["id"] == self.count
        return reply

    def call(self, name, *, failure=None, **args):
        result = self.request("tools/call", {"name": name, "arguments": args})["result"]
        assert len(result["content"]) == 1 and result["content"][0]["type"] == "text"
        payload = json.loads(result["content"][0]["text"])
        assert result["isError"] is (failure is not None), payload
        if failure:
            assert payload == {"error": failure}
        return payload


@contextmanager
def peer(mirror, *flags):
    process = subprocess.Popen(
        [*PROGRAM, "peer", "--folder", str(mirror), *flags],
        cwd=mirror.parent,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        wire = Wire(process)
        assert wire.request("tools/list")["error"]["code"] == -32002
        init = wire.request(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "relay-peer-test", "version": "1"},
            },
        )["result"]
        assert init["serverInfo"]["name"] == "relay_peer"
        assert init["protocolVersion"] == "2025-06-18"
        wire.request("notifications/initialized", notify=True)
        wire.schemas = {t["name"]: t for t in wire.request("tools/list")["result"]["tools"]}
        yield wire
    finally:
        process.stdin.close()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise
        with process.stdout, process.stderr:
            assert process.returncode == 0, process.stderr.read()
            assert not process.stdout.read() and not process.stderr.read()


def test_local_peers_contend_for_one_remaining_slot(two_devices, monkeypatch):
    _, _, mirror, keys = two_devices
    monkeypatch.setattr(folder, "MAX_FILES", 4)  # marker, two offers, one reply
    gate = threading.Barrier(2, timeout=5)

    def reply(key):
        client = Peer(mirror, key, True, changes=key == keys[0])
        client.call("relay_read", {"id": key})
        gate.wait()
        try:
            assert client.call("relay_reply", {"id": key, "answer": "OK"})["created"]
        except Problem as exc:
            assert exc.details["error"] == "folder_full"
            return key
        return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = [key for key in pool.map(reply, keys) if key]
    assert len(pending) == 1
    assert folder.pending(mirror) == pending


def test_scoped_discovery_never_opens_another_brief(two_devices, monkeypatch):
    _, _, mirror, (key, other) = two_devices
    opened = []
    read = folder._read

    def tracked_read(fd, filename, limit):
        opened.append(filename)
        return read(fd, filename, limit)

    monkeypatch.setattr(folder, "_read", tracked_read)
    scoped = Peer(mirror, key, False)
    assert scoped.call("relay_list", {}) == {"ids": [key]}
    assert set(opened) == {folder.MARKER, key + ".brief.json"}

    # Another pending offer must not be hydrated even if this offer is no longer pending.
    folder.send_reply(mirror, key, "Reviewed.")
    opened.clear()
    assert scoped.call("relay_list", {}) == {"ids": []}
    assert set(opened) == {folder.MARKER}
    assert folder.pending(mirror) == [other]


def test_single_scope_is_read_only_and_cannot_enumerate_other_offers(two_devices):
    _, _, mirror, (key, other) = two_devices
    with peer(mirror, "--id", key) as p:
        assert set(p.schemas) == {"relay_list", "relay_read"}
        p.call("relay_changes", failure="unknown_tool")
        p.call("relay_read_delta", base_id=key, id=key, failure="unknown_tool")
        assert all(t["annotations"]["readOnlyHint"] for t in p.schemas.values())
        assert p.call("relay_list") == {"ids": [key]}
        result = p.call("relay_read", id=key)
        assert result["id"] == key and "details-primary" in result["brief"]
        for forbidden in (
            other,
            "details-second",
            str(mirror),
            ".agent-space",
            "workspace.sqlite3",
        ):
            assert forbidden not in str(result)
        p.call("relay_read", id=other, failure="out_of_scope")
        p.call("relay_read", id="0" * 32, failure="out_of_scope")
        p.call("relay_read", id="../outside", failure="out_of_scope")
        p.call("relay_read", id=key, folder="/tmp", failure="invalid_arguments")
        p.call("relay_reply", id=key, answer="unauthorized", failure="read_only")
        p.call("work_handoff", id=key, failure="unknown_tool")
        assert list(mirror.glob("*.reply.json")) == []


def test_inbox_mcp_response_only_imported_after_directory_transfer(two_devices):
    host, box, mirror, (key, other) = two_devices
    with peer(mirror, "--inbox", "--allow-reply") as p:
        assert set(p.schemas) == {"relay_list", "relay_read", "relay_reply"}
        assert not p.schemas["relay_reply"]["annotations"]["readOnlyHint"]
        assert p.schemas["relay_reply"]["inputSchema"]["additionalProperties"] is False
        assert p.call("relay_list") == {"ids": sorted([key, other])}
        p.call("relay_reply", id=key, answer="not read", failure="read_first")
        p.call("relay_read", id=key)
        p.call("relay_reply", id=other, answer="not read", failure="read_first")
        first = p.call("relay_reply", id=key, answer="A review from the mirror")
        assert first == {"id": key, "created": True}
        assert p.call("relay_list") == {"ids": [other]}
        again = p.call("relay_reply", id=key, answer="A review from the mirror")
        assert again == {**first, "created": False}
        p.call("relay_reply", id=key, answer="Do not overwrite", failure="folder_conflict")
        assert exchange.status(host, "primary")["status"] == "open"
        assert folder.pending(box) == sorted([key, other])
    filename = key + ".reply.json"
    shutil.copyfile(mirror / filename, box / filename)
    received = cli(host.root, box, "primary")
    assert received["status"] == "answered" and received["created"]
    assert exchange.status(host, "primary")["review"] == received["task"]
    assert exchange.status(host, "second")["status"] == "open"
    assert invoke(host, "work_read", {"task": received["task"]})["context"].endswith(
        "A review from the mirror"
    )
    assert invoke(host, "work_read", {"task": "primary"})["version"] == 1
    assert cli(host.root, box, "primary") == {**received, "created": False}


def test_pinned_brief_cannot_change_between_mcp_calls(two_devices):
    _, _, mirror, (key, other) = two_devices
    file = mirror / (key + ".brief.json")
    old = file.read_bytes()
    with peer(mirror, "--id", key, "--allow-reply") as p:
        p.call("relay_read", id=key)
        p.call("relay_reply", id=other, answer="different scope", failure="out_of_scope")
        file.write_bytes(old.replace(b"details-primary", b"new details"))
        p.call("relay_reply", id=key, answer="I checked the original", failure="folder_conflict")
        file.write_bytes(old[:-1])
        p.call("relay_read", id=key, failure="folder_incomplete")
        assert p.call("relay_list") == {"ids": []}
        file.write_bytes(old)
        assert p.call("relay_list") == {"ids": [key]}
        assert list(mirror.glob("*.reply.json")) == []


def test_peer_rejects_sensitive_and_invalid_answers_without_consuming_offer(two_devices):
    _, _, mirror, (key, _) = two_devices
    with peer(mirror, "--id", key, "--allow-reply") as p:
        p.call("relay_read", id=key)
        for item in ("password=demo", "api_key=test", "/private/notes", "Bearer fake"):
            p.call("relay_reply", id=key, answer=item, failure="folder_invalid_answer")
        for item in (None, "", [], True, "字" * 1801, "\x00", "\ud800"):
            p.call("relay_reply", id=key, answer=item, failure="invalid_arguments")
        p.call("relay_reply", id=key, answer="ok", command="echo", failure="invalid_arguments")
        assert p.call("relay_list") == {"ids": [key]}
    with peer(mirror, "--id", key, "--allow-reply") as restarted:
        restarted.call("relay_reply", id=key, answer="not read", failure="read_first")
        restarted.call("relay_read", id=key)
        assert restarted.call("relay_reply", id=key, answer="好" * 1800)["created"]


@pytest.mark.parametrize("change", ["revoke", "claim"])
def test_offline_reply_cannot_bypass_host_revocation_or_version_change(two_devices, change):
    host, box, mirror, (key, _) = two_devices
    with peer(mirror, "--id", key, "--allow-reply") as p:
        p.call("relay_read", id=key)
        if change == "revoke":
            exchange.revoke(host.root, "primary")
        else:
            invoke(host, "work_claim", {"task": "primary", "version": 1})
        # An offline reader cannot know what happened on the host.
        assert p.call("relay_reply", id=key, answer="Late")["created"]
    filename = key + ".reply.json"
    shutil.copyfile(mirror / filename, box / filename)
    expected = "exchange_not_active" if change == "revoke" else "workspace_changed"
    with pytest.raises(Problem, match=expected):
        exchange.reply(host.root, "primary", key, "Late")
    assert len(invoke(host, "workspace_brief", {})["tasks"]) == 2
    current = cli(host.root, box, "primary")
    assert current["id"] != key and current["status"] == "open"
    assert exchange.status(host, "primary")["review"] is None
    assert len(invoke(host, "workspace_brief", {})["tasks"]) == 2


EMPTY = {"initial": False, "added": [], "removed": []}


def test_incremental_stdio_discovery_never_grants_reply_permission(two_devices):
    _, box, mirror, (key, other) = two_devices
    arriving = mirror / (other + ".brief.json")
    staged = arriving.rename(mirror.parent / "not yet synced")
    with peer(mirror, "--inbox", "--changes", "--allow-reply") as p:
        tool = p.schemas["relay_changes"]
        assert tool["inputSchema"]["required"] == []
        assert tool["inputSchema"]["additionalProperties"] is False
        assert tool["annotations"]["readOnlyHint"] is True
        assert tool["annotations"]["idempotentHint"] is False
        assert p.call("relay_list") == {"ids": [key]}
        assert p.call("relay_changes", wait_ms=2000) == {**EMPTY, "initial": True, "added": [key]}
        assert p.call("relay_changes") == EMPTY
        p.call("relay_reply", id=key, answer="Not yet read", failure="read_first")
        arriving.write_bytes(staged.read_bytes()[:-1])
        assert p.call("relay_changes") == EMPTY
        shutil.copyfile(box / arriving.name, arriving)
        assert p.call("relay_list") == {"ids": sorted([key, other])}
        assert p.call("relay_read", id=key)["id"] == key
        assert p.call("relay_reply", id=key, answer="Reviewed")["created"]
        assert p.call("relay_changes") == {**EMPTY, "added": [other], "removed": [key]}
        assert p.call("relay_changes") == EMPTY
    # The cursor is per process. No sidecar or user database travels with the inbox.
    with peer(mirror, "--inbox", "--changes") as restarted:
        assert restarted.call("relay_changes") == {**EMPTY, "initial": True, "added": [other]}
        assert restarted.call("relay_changes") == EMPTY
    assert {f.name for f in mirror.iterdir()} == {f.name for f in box.iterdir()} | {
        key + ".reply.json"
    }


def test_changes_validates_optional_wait_and_never_accepts_paths(two_devices):
    _, _, mirror, (key, other) = two_devices
    with peer(mirror, "--id", key, "--changes") as p:
        assert set(p.schemas) == {"relay_changes", "relay_read_delta", "relay_list", "relay_read"}
        for wait in (-1, 2001, 1.5, True, "5", None):
            p.call("relay_changes", wait_ms=wait, failure="invalid_arguments")
        for extra in ({"id": other}, {"folder": str(mirror.parent)}, {"command": "run"}):
            p.call("relay_changes", failure="invalid_arguments", **extra)
        assert p.call("relay_changes", wait_ms=0) == {**EMPTY, "initial": True, "added": [key]}
        p.call("relay_read", id=other, failure="out_of_scope")
        p.call("relay_reply", id=key, answer="No writes", failure="read_only")


def test_scoped_wait_skips_other_briefs_and_reuses_unchanged_checks(two_devices, monkeypatch):
    _, _, mirror, (key, other) = two_devices
    original = mirror / (key + ".brief.json")
    staged = original.rename(mirror.parent / "staged")
    clock = [0.0]
    reads = []
    read = folder._read

    def tracked(fd, name, limit):
        reads.append(name)
        return read(fd, name, limit)

    def sleep(seconds):
        assert 0 < seconds <= 0.25
        clock[0] += seconds
        assert clock[0] <= 2.25
        if staged.exists():
            staged.rename(original)

    monkeypatch.setattr(folder, "_read", tracked)
    monkeypatch.setattr(
        peer_module, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=sleep)
    )
    client = Peer(mirror, key, False, changes=True)
    assert client.call("relay_changes", {"wait_ms": 2000}) == {**EMPTY, "initial": True}
    assert clock[0] == 0
    assert client.call("relay_changes", {"wait_ms": 2000}) == {**EMPTY, "added": [key]}
    assert clock[0] == 0.25
    assert client.call("relay_changes", {"wait_ms": 2000}) == EMPTY
    assert clock[0] == 2.25
    assert reads.count(original.name) == 1
    assert other + ".brief.json" not in reads


def test_changes_rejects_same_id_replacement_even_after_disappearance(two_devices):
    _, _, mirror, (key, _) = two_devices
    path = mirror / (key + ".brief.json")
    data = path.read_bytes()
    with peer(mirror, "--id", key, "--changes", "--allow-reply") as p:
        assert p.call("relay_changes")["added"] == [key]
        p.call("relay_read", id=key)
        staged = path.rename(mirror.parent / "staged")
        assert p.call("relay_changes") == {**EMPTY, "removed": [key]}
        path.write_bytes(data.replace(b"details-primary", b"details-changed"))
        p.call("relay_changes", failure="folder_conflict")
        p.call("relay_list", failure="folder_conflict")
        p.call("relay_read", id=key, failure="folder_conflict")
        p.call("relay_reply", id=key, answer="No", failure="folder_conflict")
        assert not list(mirror.glob("*.reply.json"))
        staged.replace(path)
        assert p.call("relay_changes") == {**EMPTY, "added": [key]}
        path.write_bytes(data[:-1])
        p.call("relay_changes", failure="folder_incomplete")
        path.write_bytes(data)
        assert p.call("relay_changes") == EMPTY


def test_changes_fail_closed_on_conflict_and_directory_swap(two_devices):
    _, box, mirror, (key, other) = two_devices
    with peer(mirror, "--inbox", "--changes", "--allow-reply") as p:
        assert p.call("relay_changes")["added"] == sorted([key, other])
        p.call("relay_read", id=key)
        conflict = mirror / (key + ".brief (conflict).json")
        (mirror / (other + ".brief.json")).rename(conflict)
        p.call("relay_changes", failure="folder_unexpected_file")
        conflict.rename(mirror.parent / "inspect me")
        assert p.call("relay_changes") == {**EMPTY, "removed": [other]}
        mirror.rename(mirror.parent / "original")
        shutil.copytree(box, mirror)
        p.call("relay_changes", failure="folder_conflict")
        p.call("relay_read", id=key, failure="folder_conflict")
        p.call("relay_reply", id=key, answer="No", failure="folder_conflict")
        assert not list(mirror.glob("*.reply.json"))


def reconstruct(base, delta):
    assert delta["base_id"] == base["id"]
    assert ("brief" in delta) != ("replace" in delta)
    if "brief" in delta:
        text = delta["brief"]
    else:
        start, end, replacement = delta["replace"]
        assert 0 <= start <= end <= len(base["brief"])
        text = base["brief"][:start] + replacement + base["brief"][end:]
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == delta["sha256"]
    return text


def test_stdio_delta_from_real_task_versions_can_be_reviewed_and_imported(two_devices):
    host, box, mirror, (old, _) = two_devices
    with peer(mirror, "--inbox", "--changes", "--allow-reply") as p:
        assert p.schemas["relay_read_delta"]["annotations"]["readOnlyHint"] is True
        base = p.call("relay_read", id=old)
        invoke(host, "work_claim", {"task": "primary", "version": 1})
        invoke(
            host,
            "work_update",
            {
                "task": "primary",
                "version": 2,
                "state": "open",
                "context": "新增中文结论 ✅",
                "next_step": "Verify local evidence",
            },
        )
        new = cli(host.root, box, "primary")["id"]
        assert new != old
        filename = new + ".brief.json"
        shutil.copyfile(box / filename, mirror / filename)
        delta = p.call("relay_read_delta", base_id=old, id=new)
        assert set(delta) == {"id", "base_id", "version", "sha256", "replace"}
        assert delta["id"] == new and delta["version"] == 3
        assert reconstruct(base, delta) == folder.get_brief(box, new)["brief"]
        assert p.call("relay_reply", id=new, answer="已复核新结论。")["created"]
    filename = new + ".reply.json"
    shutil.copyfile(mirror / filename, box / filename)
    imported = cli(host.root, box, "primary")
    assert imported["status"] == "answered"
    assert invoke(host, "work_read", {"task": imported["task"]})["context"].endswith(
        "已复核新结论。"
    )


@pytest.mark.parametrize(
    "before,after", [("待定", "通过😊"), ("待定", ""), ("", "补充"), ("🚀", "🌻")]
)
def test_delta_uses_unicode_code_points_and_preserves_exact_text(two_devices, before, after):
    _, _, mirror, (old, new) = two_devices
    prefix = "进度🚀e\u0301👩‍💻\n"
    suffix = "\n末尾不变，保留这段文字。\n"
    for key, middle in ((old, before), (new, after)):
        item = {"id": key, "version": 1, "brief": prefix + middle + suffix}
        (mirror / (key + ".brief.json")).write_bytes(folder._encode(item))
    client = Peer(mirror, None, False, changes=True)
    base = client.call("relay_read", {"id": old})
    delta = client.call("relay_read_delta", {"base_id": old, "id": new})
    assert delta["replace"] == [len(prefix), len(prefix) + len(before), after]
    assert reconstruct(base, delta) == prefix + after + suffix
    with pytest.raises(Problem, match="read_only"):
        client.call("relay_reply", {"id": new, "answer": "No writes"})


def test_delta_falls_back_to_full_text_and_session_does_not_infer_a_base(two_devices):
    _, _, mirror, (old, new) = two_devices
    for key, text in ((old, "短"), (new, "新")):
        frame = {"id": key, "version": 1, "brief": text}
        (mirror / (key + ".brief.json")).write_bytes(folder._encode(frame))
    with peer(mirror, "--inbox", "--changes", "--allow-reply") as p:
        assert p.call("relay_changes")["added"] == sorted([old, new])
        p.call("relay_read_delta", id=new, failure="invalid_arguments")
        p.call("relay_read_delta", id=new, base_id=old, path="other", failure="invalid_arguments")
        p.call("relay_read_delta", id=new, base_id=old, failure="read_first")
        p.call("relay_reply", id=new, answer="Not read", failure="read_first")
        base = p.call("relay_read", id=old)
        delta = p.call("relay_read_delta", base_id=old, id=new)
        assert delta["brief"] == reconstruct(base, delta) == "新"
        assert p.call("relay_reply", id=new, answer="已读")["created"]
    with peer(mirror, "--inbox", "--changes") as restarted:
        restarted.call("relay_read_delta", base_id=old, id=new, failure="read_first")


def test_delta_validates_both_ids_before_file_access(two_devices, monkeypatch):
    _, _, mirror, (old, new) = two_devices
    client = Peer(mirror, old, False, changes=True)
    client.call("relay_read", {"id": old})
    monkeypatch.setattr(folder, "_brief", lambda *_: pytest.fail("attempted out-of-scope access"))
    for base, target in ((old, new), (new, old), ("../escape", old), (old, None)):
        with pytest.raises(Problem, match="out_of_scope"):
            client.call("relay_read_delta", {"base_id": base, "id": target})


def test_delta_rejects_missing_or_changed_base_and_changed_target(two_devices):
    _, _, mirror, (old, new) = two_devices
    source = mirror / (old + ".brief.json")
    target = mirror / (new + ".brief.json")
    with peer(mirror, "--inbox", "--changes", "--allow-reply") as p:
        p.call("relay_changes")
        base = p.call("relay_read", id=old)
        original = source.rename(mirror.parent / "offline")
        p.call("relay_read_delta", base_id=old, id=new, failure="folder_unavailable")
        source.write_bytes(original.read_bytes().replace(b"details-primary", b"changed"))
        p.call("relay_read_delta", base_id=old, id=new, failure="folder_conflict")
        original.replace(source)
        saved = target.read_bytes()
        target.write_bytes(saved.replace(b"details-second", b"replacement"))
        p.call("relay_read_delta", base_id=old, id=new, failure="folder_conflict")
        p.call("relay_reply", id=new, answer="Do not publish", failure="read_first")
        target.write_bytes(saved)
        delta = p.call("relay_read_delta", base_id=old, id=new)
        assert reconstruct(base, delta) == folder.get_brief(mirror, new)["brief"]
        target.write_bytes(saved.replace(b"details-second", b"newer"))
        p.call("relay_reply", id=new, answer="Not the version read", failure="folder_conflict")
        assert not list(mirror.glob("*.reply.json"))


def test_delta_checks_base_again_if_sync_replaces_it_during_read(two_devices, monkeypatch):
    _, _, mirror, (old, new) = two_devices
    client = Peer(mirror, None, True, changes=True)
    client.call("relay_read", {"id": old})
    read = folder._brief

    def replacing_read(fd, key):
        result = read(fd, key)
        if key == new:
            source = mirror / (old + ".brief.json")
            source.write_bytes(source.read_bytes().replace(b"details-primary", b"changed"))
        return result

    monkeypatch.setattr(folder, "_brief", replacing_read)
    with pytest.raises(Problem, match="folder_conflict"):
        client.call("relay_read_delta", {"base_id": old, "id": new})
    with pytest.raises(Problem, match="read_first"):
        client.call("relay_reply", {"id": new, "answer": "Not accepted"})
