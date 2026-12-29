"""Cross-client handoff contracts. All commands and fixtures are chosen by this file."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from local_mcp import memory, memory_pair
from local_mcp.store import content_id

ROOT = Path(__file__).resolve().parents[1]
NOTE = "relay-current"
CLAUDE = ("--client", "claude")
SYNC = ("memory", "sync", NOTE, "--paired")
A = {
    "goal": "Check the export limit",
    "context": "One batch verified",
    "next_step": "Check two full batches",
    "constraints": "Keep the public API",
    "evidence": "First test passed",
}
B = dict(A, context="Two batches verified")
C = dict(A, context="Three batches verified")

# Frozen before sampling. Every event also has content, revision or side-effect checks below.
EXPECTED = {
    "client_scope": [
        "channel_changed",
        "ready",
        "automatic_handoff_disabled",
        "updated",
        "delivered",
    ],
    "imported_evidence": [
        "empty",
        "review_unknown",
        "ready",
        "review_stale",
        "automatic_handoff_review",
        "revision_kept",
    ],
    "guide_ownership": ["created_removed", "empty_kept", "copy_off", "copy_preserved"],
    "uninstall": [
        "instructions_changed",
        "ready",
        "cleanup_required",
        "uninstall_blocked",
        "off",
        "revision_kept",
    ],
    "sync_recovery": ["blocked", "still_blocked", "current", "sent_once", "no_resend"],
    "full_history": [
        "at_limit",
        "unchanged",
        "memory_history_full",
        "memory_version_conflict",
        "revision_kept",
        "delivered",
    ],
}


def _run(project, *argv, body=None, reject=False):
    proc = subprocess.run(
        argv,
        cwd=project,
        input=json.dumps(body) if body is not None else "",
        text=True,
        capture_output=True,
        timeout=45,
        check=False,
    )
    if reject:
        assert proc.returncode == 2 and not proc.stdout, (argv, proc.stdout, proc.stderr)
        return json.loads(proc.stderr)["error"]
    assert proc.returncode == 0 and not proc.stderr, (argv, proc.stdout, proc.stderr)
    return json.loads(proc.stdout)


def _cli(project, *args, **kwargs):
    launcher = project / ".agent-space/relay/relay"
    if launcher.exists():
        return _run(project, launcher, *args, **kwargs)
    return _run(
        project,
        sys.executable,
        "-IB",
        ROOT / "local_mcp/pair.py",
        "--project",
        project,
        *args,
        **kwargs,
    )


def _save(project, pin, brief, *client, reject=False):
    result = _cli(project, "auto", "save", "--expect", pin, *client, body=brief, reject=reject)
    if not reject:
        assert result["revision"] == result["expect"]
        assert result["changed"] is (result["expect"] != pin)
    return result


def _pair(root, source):
    peer = root / "other device"
    peer.mkdir()
    args = ("memory", "pair", NOTE, "--folder", root / "room")
    channel = _cli(source, *args, "--init")["channel"]
    assert _cli(peer, *args)["channel"] == channel
    return peer


def _deliver(source, peer, revision, brief):
    sent = _cli(source, *SYNC)
    received = _cli(peer, *SYNC)
    assert sent["sent"] == received["received"] == 1
    assert sent["sent_bytes"] == received["received_bytes"] > 0
    assert sent["revision"] == received["revision"] == revision
    note = _cli(peer, "continue")
    assert note["revision"] == revision and note["untrusted_brief"] == brief
    return "delivered"


def _client_scope(root, app):
    for client in ((), CLAUDE):
        assert _cli(app, "auto", "on", *client)["enabled"]
    old = _save(app, "new", A)["expect"]
    peer = _pair(root, app)
    stale = _cli(app, "auto", "read")
    assert not stale["enabled"] and "untrusted_brief" not in stale
    assert _cli(app, "auto", "on", "--shared", *CLAUDE)["shared"]
    current = _cli(app, "auto", "read", *CLAUDE)
    assert current["expect"] == old and current["untrusted_brief"] == A
    rejected = _save(app, old, C, reject=True)
    update = _save(app, old, B, *CLAUDE)
    assert update["changed"] and update["expect"] != old
    assert _cli(app, "auto", "read") == stale
    return [
        stale["status"],
        current["status"],
        rejected,
        "updated",
        _deliver(app, peer, update["expect"], B),
    ]


def _imported_evidence(root, app):
    peer = _pair(root, app)
    _cli(peer, "memory", "intelligence", "on")
    _cli(peer, "memory", "intelligence", "on", "--feature", "validity")
    for site in (app, peer):
        _cli(site, "auto", "on", "--shared")
    empty = _cli(peer, "auto", "read")
    assert empty["expect"] == "new"
    revision = _save(app, "new", A)["expect"]
    assert _cli(app, *SYNC)["sent"] == _cli(peer, *SYNC)["received"] == 1

    def review():
        note = _cli(peer, "auto", "read")
        assert note["revision"] == revision
        assert "expect" not in note and "untrusted_brief" not in note
        return note["status"] + "_" + note["validity"]

    unknown = review()
    basis = peer / "contract.txt"
    basis.write_text("43")
    _cli(peer, "memory", "anchor", NOTE, "--expect", revision, "--file", basis.name)
    ready = _cli(peer, "auto", "read")
    assert ready["expect"] == revision and ready["untrusted_brief"] == A
    basis.write_text("47")
    stale = review()
    rejected = _save(peer, revision, B, reject=True)
    assert _cli(peer, "memory", "export", NOTE) == _cli(app, "memory", "export", NOTE)
    return [empty["status"], unknown, ready["status"], stale, rejected, "revision_kept"]


def _guide_ownership(root, app):
    def enable_twice(site):
        assert _cli(site, "auto", "on")["changed"]
        assert not _cli(site, "auto", "on")["changed"]

    guide = app / "AGENTS.md"
    enable_twice(app)
    copy = guide.read_bytes()
    assert b"auto save" in copy
    _cli(app, "auto", "off")
    assert not guide.exists()
    guide.touch()
    enable_twice(app)
    _cli(app, "auto", "off")
    assert guide.read_bytes() == b""
    clone = root / "clone"
    clone.mkdir()
    copied = clone / guide.name
    copied.write_bytes(copy)
    initial = _cli(clone, "auto", "read")
    assert not initial["enabled"]
    enable_twice(clone)
    extra = b"\r\nKeep this policy."
    with copied.open("ab") as f:
        f.write(extra)
    _cli(clone, "auto", "off")
    assert copied.read_bytes() == copy + extra
    return ["created_removed", "empty_kept", "copy_" + initial["status"], "copy_preserved"]


def _uninstall(root, app):
    def install(action, reject=False):
        return _run(
            app,
            sys.executable,
            "-IB",
            ROOT / "install.py",
            action,
            "--project",
            app,
            "--client",
            "both",
            reject=reject,
        )

    assert install("install")["skills"] == ["codex", "claude"]
    for client in ((), CLAUDE):
        _cli(app, "auto", "on", *client)
    revision = _save(app, "new", A)["expect"]
    guide = app / "AGENTS.md"
    edited = guide.read_bytes().replace(b"auto save", b"my edited instruction")
    guide.write_bytes(edited)
    damaged = _cli(app, "auto", "read")
    assert not damaged["enabled"] and "untrusted_brief" not in damaged
    unaffected = _cli(app, "auto", "read", *CLAUDE)
    assert unaffected["expect"] == revision and unaffected["untrusted_brief"] == A
    assert _cli(app, "auto", "off")["cleanup_required"]
    assert "auto off --client claude" in install("uninstall", reject=True)
    assert (app / ".agent-space/relay/relay").is_file()
    _cli(app, "auto", "off", *CLAUDE)
    assert install("uninstall")["ok"]
    assert not (app / ".agent-space/relay").exists()
    assert install("install")["ok"] and guide.read_bytes() == edited
    for client in ((), CLAUDE):
        assert _cli(app, "auto", "read", *client) == {"enabled": False, "status": "off"}
    checkpoint = _cli(app, "continue")
    assert checkpoint["revision"] == revision and checkpoint["untrusted_brief"] == A
    return [
        damaged["status"],
        unaffected["status"],
        "cleanup_required",
        "uninstall_blocked",
        "off",
        "revision_kept",
    ]


def _sync_recovery(root, app):
    _cli(app, "auto", "on")
    revision = _save(app, "new", A)["expect"]
    _pair(root, app)
    for step in ("status", "off"):
        _cli(app, "auto", step)
        error = _cli(app, *SYNC, reject=True)
        assert error == "memory_automatic_local_only"
        report = memory_pair.profile(app, NOTE)
        assert report["state"] == "blocked" and report["reason"] == error
        assert report["revision"] is None and not list((root / "room").glob("*.json"))
    _cli(app, "auto", "on", "--shared")
    sent = _cli(app, *SYNC)
    report = memory_pair.profile(app, NOTE)
    assert report["reason"] is None and report["revision"] == sent["revision"] == revision
    assert sent["sent"] == 1 and sent["sent_bytes"] > 0
    repeat = _cli(app, *SYNC)
    assert repeat["sent"] == repeat["sent_bytes"] == 0 and repeat["revision"] == revision
    assert len(list((root / "room").glob("*.json"))) == 1
    return ["blocked", "still_blocked", report["state"], "sent_once", "no_resend"]


def _full_history(root, app):
    original = memory.make_packet(NOTE, A, [content_id(i) for i in range(255)])
    old = _cli(app, "memory", "import", NOTE, body=original)["revision"]
    _cli(app, "auto", "on")
    pin = _save(app, old, B)["expect"]
    full = _cli(app, "memory", "export", NOTE)
    assert full["parents"] == original["parents"] + [old] and len(full["parents"]) == 256
    assert not _save(app, pin, B)["changed"]
    overflow = _save(app, pin, C, reject=True)
    obsolete = _save(app, old, B, reject=True)
    assert _cli(app, "memory", "export", NOTE) == full
    assert _cli(app, "auto", "read")["expect"] == pin
    peer = _pair(root, app)
    _cli(app, "auto", "on", "--shared")
    return [
        "at_limit",
        "unchanged",
        overflow,
        obsolete,
        "revision_kept",
        _deliver(app, peer, pin, B),
    ]


def observe(name, root):
    """Run one fixed transition sequence in a fresh, empty directory."""
    cases = {
        "client_scope": _client_scope,
        "imported_evidence": _imported_evidence,
        "guide_ownership": _guide_ownership,
        "uninstall": _uninstall,
        "sync_recovery": _sync_recovery,
        "full_history": _full_history,
    }
    app = root / "source"
    app.mkdir()
    return cases[name](root, app)


@pytest.mark.parametrize("name", EXPECTED)
def test_handoff_transitions(tmp_path, name):
    assert observe(name, tmp_path) == EXPECTED[name]
