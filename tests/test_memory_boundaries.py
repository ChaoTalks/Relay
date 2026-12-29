"""Owner CLI and offline transport contracts. Only these fixtures choose operations and files."""

import base64
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from local_mcp import memory, memory_folder, memory_ssh, memory_sync
from local_mcp.server import invoke
from local_mcp.store import Board, Problem

PROGRAM = Path(__file__).resolve().parents[1] / "local_mcp/pair.py"
NOTE = "limits"
QUERY = ("memory", "recall", "--query", "export limit", "--limit", "1")

# Frozen independently of model completions. Verify the underlying state as well as the labels.
EXPECTED = {
    "replay_evidence": ["unchanged", "current", "memory_diverged", "revision_kept", "unknown"],
    "privacy_order": [
        "private_task",
        "muse_sensitive_text",
        "muse_source_not_ready",
        "private_task",
    ],
    "merge_evidence": [
        "memory_conflict_changed",
        "memory_conflict_changed",
        "revision_changed",
        "unknown",
        "all_tips",
    ],
    "wire_retry": [
        "created",
        "deduplicated",
        "folder_conflict",
        "invalid_memory_transport",
        "memory_channel_changed",
    ],
    "gate_recovery": ["ambiguous", "bravo", "memory_inactive", "no_current_match", "loaded"],
    "sibling_isolation": [
        "one",
        "memory_checksum_mismatch",
        "one",
        "one",
        "folder_unexpected_file",
    ],
}


def _cli(app, *args, packet=None, reject=False):
    proc = subprocess.run(
        [sys.executable, "-IB", PROGRAM, "--project", app, *args],
        cwd=app,
        input=json.dumps(packet) if packet else "",
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )
    if reject:
        assert proc.returncode == 2 and not proc.stdout, (args, proc.stdout, proc.stderr)
        return json.loads(proc.stderr)
    assert proc.returncode == 0 and not proc.stderr, (args, proc.stdout, proc.stderr)
    return json.loads(proc.stdout)


def _packet(context, *ancestors, name=NOTE):
    brief = {
        "goal": "Check export limit",
        "context": context,
        "next_step": "Review batch size",
        "constraints": "",
        "evidence": "",
    }
    return memory.make_packet(name, brief, [p["revision"] for p in ancestors])


def _enable(app, *features):
    _cli(app, "memory", "intelligence", "on")
    for feature in features:
        _cli(app, "memory", "intelligence", "on", "--feature", feature)


def _import(app, packet, prior=None, *, reject=False):
    guard = ("--expect", prior["revision"]) if prior else ()
    return _cli(app, "memory", "import", packet["name"], *guard, packet=packet, reject=reject)


def _bind(app, packet):
    path = app / (packet["name"] + ".txt")
    path.write_text("reviewed")
    result = _cli(
        app, "memory", "anchor", packet["name"], "--expect", packet["revision"], "--file", path.name
    )
    assert result["validity"] == "current" and result["revision"] == packet["revision"]
    return path


def _validity(app, packet):
    (hit,) = _cli(app, *QUERY)["matches"]
    assert hit["name"] == packet["name"] and hit["revision"] == packet["revision"]
    return hit["validity"]


def _replay_evidence(app):
    a = _packet("First")
    b = _packet("Second", a)
    _import(app, a)
    _import(app, b, a)
    _enable(app, "validity")
    _bind(app, b)
    retry = _import(app, b, a)
    assert retry["revision"] == b["revision"] and retry["changed"] is False
    first = _validity(app, b)
    rejected = _import(app, _packet("Incomplete history", b), b, reject=True)
    assert _cli(app, "memory", "export", NOTE) == b and _validity(app, b) == "current"
    d = _packet("Complete history", a, b)
    assert _import(app, d, b)["changed"] is True
    assert _cli(app, "memory", "export", NOTE) == d
    return ["unchanged", first, rejected["error"], "revision_kept", _validity(app, d)]


def _privacy_order(app):
    spec = app / "contract.txt"
    spec.write_text("initial")
    _enable(app)
    with closing(Board(app, "owner")) as board:
        common = {"goal": "Check export limit", "context": "Ready", "next_step": "Review"}
        invoke(board, "work_create", {**common, "task": "spec", "files": [spec.name]})
        for task in ("internal", "public"):
            invoke(
                board,
                "work_create",
                {**common, "task": task, "depends_on": ["spec"], "context": "Check CONTRACT.TXT"},
            )
    job = _cli(app, "queue", "add", "internal", "--intent", "private")
    assert job["status"] == "private" and job["device"] is None

    def denied(task):
        error = _cli(app, "memory", "recall", "--task", task, reject=True)
        allowed = {"field": "context"} if error["error"] == "muse_sensitive_text" else {}
        assert error == {"error": error["error"], **allowed}
        return error["error"]

    before = [denied("internal"), denied("public")]
    spec.write_text("revised")
    return before + [denied("public"), denied("internal")]


def _merge_evidence(app):
    base = _packet("Common")
    left, right, third = [_packet(text, base) for text in ("Local", "Remote", "Later")]
    _import(app, left)
    _enable(app, "validity")
    binding = _bind(app, left)
    rev = left["revision"]
    with memory_folder.open_folder(app, app.parent / "room", init=True) as box:

        def receive(packet):
            assert box.put(NOTE, packet["revision"], memory.encode(packet))
            result = memory_sync.sync_once(app, NOTE, box)
            assert result["status"] == "conflict" and result["received"] == 1
            assert result["revision"] == rev
            return _cli(app, "memory", "conflicts", NOTE)

        first = receive(right)
        anchor = _cli(
            app, "memory", "anchor", NOTE, "--expect", rev, "--file", binding.name, reject=True
        )
        second = receive(third)
        assert first["token"] != second["token"] and len(second["tips"]) == 3
        resolve = ("memory", "resolve", NOTE, "--take", rev, "--expect")
        obsolete = _cli(app, *resolve, first["token"], reject=True)
        assert _cli(app, "memory", "conflicts", NOTE) == second
        chosen = _cli(app, *resolve, second["token"])
        merged = _cli(app, "memory", "export", NOTE)
        assert merged["revision"] == chosen["revision"] != rev
        assert merged["brief"] == left["brief"] and chosen["chosen"] == rev
        assert merged["parents"][0] == base["revision"]
        assert set(merged["parents"][1:]) == {rev, right["revision"], third["revision"]}
        assert memory_sync.sync_once(app, NOTE, box)["sent"] == 1
        assert box.read(NOTE, merged["revision"]) == memory.encode(merged)
    return [
        anchor["error"],
        obsolete["error"],
        "revision_changed",
        _validity(app, merged),
        "all_tips",
    ]


def _error(operation, *args):
    with pytest.raises(Problem) as exc:
        operation(*args)
    return exc.value.details["error"]


def _wire_retry(app):
    room = app.parent / "room"
    packet = _packet("Initial")
    rev = packet["revision"]
    raw = memory.encode(packet)

    def serve(pin, op, *args):
        return memory_ssh._serve(json.dumps([str(room), pin, op, *args]).encode())

    pin, _ = serve(None, "init")

    def put(data):
        return serve(pin, "put", NOTE, rev, base64.b64encode(data).decode())

    assert put(raw) == [pin, True]
    assert put(raw) == [pin, False]
    compact = json.dumps(packet, separators=(",", ":")).encode() + b"\n"
    assert compact != raw and json.loads(compact) == packet
    different = _error(put, compact)
    incomplete = _error(put, raw[:-1])
    assert base64.b64decode(serve(pin, "read", NOTE, rev)[1]) == raw
    room.rename(app.parent / "previous")
    fresh, _ = serve(None, "init")
    assert fresh != pin
    changed = _error(put, raw)
    assert serve(fresh, "revisions", NOTE) == [fresh, []]
    return ["created", "deduplicated", different, incomplete, changed]


def _gate_recovery(app):
    _enable(app, "validity", "gate", "lazy")
    alpha = _packet("First", name="alpha")
    bravo = _packet("Second", name="bravo")
    for packet in (alpha, bravo):
        _import(app, packet)
        _bind(app, packet)
    first = _cli(app, *QUERY)["activation"]
    updated = _packet("Revised", alpha, name="alpha")
    _import(app, updated, alpha)
    result = _cli(app, *QUERY)
    (hit,) = result["matches"]
    assert hit["revision"] == bravo["revision"] and hit["validity"] == "current"
    load = (*QUERY, "--field", "context", "--load")
    denied = _cli(app, *load, "alpha", "--expect", updated["revision"], reject=True)
    path = app / "bravo.txt"
    path.write_text("changed")
    inactive = _cli(app, *QUERY)["activation"]
    assert not inactive["active"]
    path.write_text("reviewed")
    loaded = _cli(app, *load, "bravo", "--expect", bravo["revision"])
    assert loaded == {
        "name": "bravo",
        "field": "context",
        "revision": bravo["revision"],
        "untrusted_text": "Second",
    }
    return [
        first["reason"],
        result["activation"]["name"],
        denied["error"],
        inactive["reason"],
        "loaded",
    ]


def _sibling_isolation(app):
    room = app.parent / "room"
    with memory_folder.open_folder(app, room, init=True) as box:
        alpha = _packet("First", name="alpha")
        bravo = _packet("Second", name="bravo")
        for packet in (alpha, bravo):
            assert box.put(packet["name"], packet["revision"], memory.encode(packet))
            assert box.revisions(packet["name"]) == {packet["revision"]}

        def check(packet):
            assert box.revisions(packet["name"]) == {packet["revision"]}
            return "one"

        path = room / memory_folder._filename("bravo", bravo["revision"])
        path.write_bytes(memory.encode(bravo | {"brief": dict(bravo["brief"], context="Altered")}))
        events = [check(alpha), _error(box.revisions, "bravo")]
        path.write_bytes(memory.encode(bravo))
        events.append(check(bravo))
        (room / ".DS_Store").write_text("metadata")
        events.append(check(alpha))
        (room / "notes.md").write_text("unrelated")
        events.append(_error(box.revisions, "alpha"))
        assert path.read_bytes() == memory.encode(bravo)
        return events


def observe(name, root):
    """Run a preselected scenario in a fresh root. No network or model output is used."""
    cases = {
        "replay_evidence": _replay_evidence,
        "privacy_order": _privacy_order,
        "merge_evidence": _merge_evidence,
        "wire_retry": _wire_retry,
        "gate_recovery": _gate_recovery,
        "sibling_isolation": _sibling_isolation,
    }
    app = root / "source"
    app.mkdir()
    return cases[name](app)


@pytest.mark.parametrize("name", EXPECTED)
def test_memory_boundaries(tmp_path, name):
    assert observe(name, tmp_path) == EXPECTED[name]
