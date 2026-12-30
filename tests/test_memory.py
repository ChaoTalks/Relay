"""Portable working memory across independent projects and short-lived CLI processes."""

import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from local_mcp.server import invoke
from local_mcp.store import Board, Problem

PROGRAM = Path(__file__).resolve().parents[1] / "local_mcp/pair.py"
BRIEF = {
    "goal": "复核发布说明",
    "context": "Repeated on two machines",
    "constraints": "Report measurements only",
    "evidence": "Both runs passed",
    "next_step": "Check timing boundaries",
}


def cli(root, *args, packet=None, fail=False):
    proc = subprocess.run(
        [sys.executable, "-IB", str(PROGRAM), "--project", str(root), *args],
        cwd=root,
        input=json.dumps(packet, ensure_ascii=False) if packet is not None else "",
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if fail:
        assert proc.returncode and not proc.stdout and "Traceback" not in proc.stderr
        return proc.stderr
    assert proc.returncode == 0, proc.stderr
    if args[:2] == ("memory", "compare"):
        assert not proc.stderr
    return json.loads(proc.stdout)


def create(root, task="source", **changes):
    with closing(Board(root, "owner")) as board:
        return invoke(board, "work_create", {"task": task, **BRIEF, **changes})


@pytest.fixture
def pair(tmp_path):
    home, peer = tmp_path / "home machine", tmp_path / "另一台"
    home.mkdir()
    peer.mkdir()
    create(home)
    saved = cli(home, "memory", "save", "release", "--task", "source")
    packet = cli(home, "memory", "export", "release")
    assert saved["changed"] and packet["revision"] == saved["revision"]
    assert packet["format"] == "relay-memory-v1" and packet["brief"] == BRIEF
    assert packet["parents"] == []
    assert cli(peer, "memory", "import", "release", packet=packet)["changed"]
    return home, peer, packet


def test_memory_list_compact(pair):
    home, _, original = pair
    create(home, task="followup", context="Straße")
    saved = cli(home, "memory", "save", "archive", "--task", "followup")
    archive = {"name": "archive", "revision": saved["revision"]}
    release = {"name": "release", "revision": original["revision"]}

    assert cli(home, "memory", "list", "--compact") == {"memories": [archive, release]}
    assert cli(home, "memory", "list") == {
        "memories": [item | {"goal": BRIEF["goal"]} for item in (archive, release)]
    }
    for query, matches in (("STRASSE", [archive]), ("RELEASE", [release]), ("missing", [])):
        assert cli(home, "memory", "list", "--compact", "--search", query) == {"memories": matches}
    assert "unrecognized arguments: --names-only" in cli(
        home, "memory", "list", "--names-only", fail=True
    )


def test_round_trip_replay_freshness_and_local_forget(pair):
    home, peer, original = pair
    rev = original["revision"]
    assert not cli(peer, "memory", "import", "release", packet=original)["changed"]
    assert cli(peer, "memory", "list", "--search", "发布")["memories"][0]["revision"] == rev
    assert not cli(peer, "memory", "list", "--search", "unrelated")["memories"]
    with closing(Board(peer, "reader")) as board:
        assert not invoke(board, "workspace_brief", {})["tasks"]
    cli(peer, "memory", "resume", "release", "--task", "review", "--expect", rev)
    cli(peer, "memory", "resume", "release", "--task", "review", fail=True)
    with closing(Board(peer, "reviewer")) as board:
        task = invoke(board, "work_read", {"task": "review"})
        assert {k: task[k] for k in BRIEF} == BRIEF
        assert task["state"] == "open" and task["owner"] is None and task["version"] == 1
        assert not task["files"] and not task["dependencies"] and task["receipt"] is None
        invoke(board, "work_claim", {"task": "review", "version": 1})
        invoke(
            board,
            "work_update",
            {"task": "review", "version": 2, "context": "Timing checked", "next_step": "Approve"},
        )
    cli(peer, "memory", "save", "release", "--task", "review", "--expect", rev)
    updated = cli(peer, "memory", "export", "release")
    assert updated["parents"] == [rev] and updated["brief"]["context"] == "Timing checked"
    assert BRIEF["context"] not in str(updated)
    cli(home, "memory", "import", "release", packet=updated, fail=True)
    cli(home, "memory", "import", "release", "--expect", rev, packet=updated)
    retry = cli(home, "memory", "import", "release", "--expect", rev, packet=updated)
    assert not retry["changed"]
    new = updated["revision"]
    cli(home, "memory", "export", "release", "--expect", rev, fail=True)
    assert cli(home, "memory", "export", "release", "--expect", new) == updated
    cli(home, "memory", "import", "release", "--expect", new, packet=original, fail=True)
    cli(home, "memory", "resume", "release", "--task", "old", "--expect", rev, fail=True)
    cli(home, "memory", "forget", "release", "--expect", rev, fail=True)
    assert cli(home, "memory", "export", "release") == updated
    cli(home, "memory", "forget", "release", "--expect", new)
    assert not cli(home, "memory", "list")["memories"]
    assert cli(home, "read", "source")["context"] == BRIEF["context"]
    assert cli(peer, "memory", "export", "release") == updated
    assert cli(home, "memory", "import", "release", packet=updated)["revision"] == new


def test_compare_unchanged_discloses_only_metadata_and_rejects_stale_revision(pair):
    home, _, original = pair
    rev = original["revision"]
    args = ("memory", "compare", "release", "--task", "source", "--expect", rev)
    assert cli(home, *args) == {"name": "release", "revision": rev, "changed_fields": []}
    create(home, "edit", context="do-not-echo")
    cli(home, "memory", "save", "release", "--task", "edit", "--expect", rev)
    assert json.loads(cli(home, *args, fail=True)) == {"error": "memory_version_conflict"}


@pytest.mark.parametrize(
    "private, expected",
    [
        (True, {"error": "private_task"}),
        (False, {"error": "muse_sensitive_text", "field": "evidence"}),
    ],
)
def test_compare_rejects_unshareable_tasks_without_echoing_text(pair, private, expected):
    home, _, original = pair
    create(home, "edit", evidence="do-not-echo" if private else "password=do-not-echo")
    if private:
        cli(home, "queue", "add", "edit", "--intent", "private")
    error = cli(home, "memory", "compare", "release", "--task", "edit", fail=True)
    assert json.loads(error) == expected
    assert cli(home, "memory", "export", "release") == original


def test_compare_needs_no_history_slot_and_leaves_memory_unchanged(tmp_path):
    from local_mcp.memory import MAX_PARENTS, make_packet

    packet = make_packet("release", BRIEF, [f"{i:064x}" for i in range(MAX_PARENTS)])
    cli(tmp_path, "memory", "import", "release", packet=packet)
    create(tmp_path, context="do-not-echo")
    result = cli(tmp_path, "memory", "compare", "release", "--task", "source")
    assert result == {
        "name": "release",
        "revision": packet["revision"],
        "changed_fields": ["context"],
    }
    assert cli(tmp_path, "memory", "export", "release") == packet


def test_divergent_edits_cannot_overwrite_a_checked_revision(pair):
    home, peer, original = pair
    for root, note in ((home, "local changes"), (peer, "independent edits")):
        create(root, "edit", context=note)
        cli(root, "memory", "save", "release", "--task", "edit", fail=True)
        cli(root, "memory", "save", "release", "--task", "edit", "--expect", original["revision"])
    a = cli(home, "memory", "export", "release")
    b = cli(peer, "memory", "export", "release")
    cli(home, "memory", "import", "release", "--expect", a["revision"], packet=b, fail=True)
    assert cli(home, "memory", "export", "release") == a


def test_optional_fields_stay_empty_when_resuming_a_minimal_brief(tmp_path):
    with closing(Board(tmp_path, "owner")) as board:
        fields = {k: BRIEF[k] for k in ("goal", "context", "next_step")}
        invoke(board, "work_create", {"task": "minimal", **fields})
    cli(tmp_path, "memory", "save", "short", "--task", "minimal")
    cli(tmp_path, "memory", "resume", "short", "--task", "copy")
    result = cli(tmp_path, "read", "copy")
    assert not result["evidence"] and not result["constraints"]
    assert {k: result[k] for k in fields} == fields


def test_export_omits_file_data_history_other_tasks_and_assignments(tmp_path):
    (tmp_path / "internal.txt").write_text("private bytes")
    create(tmp_path, context="retired decision", files=["internal.txt"])
    create(tmp_path, "other", context="unrelated notes")
    with closing(Board(tmp_path, "editor")) as board:
        invoke(board, "work_claim", {"task": "source", "version": 1})
        invoke(
            board,
            "work_handoff",
            {
                "task": "source",
                "version": 2,
                "to": "receiver",
                "context": BRIEF["context"],
                "evidence": BRIEF["evidence"],
                "next_step": BRIEF["next_step"],
            },
        )
    cli(tmp_path, "memory", "save", "release", "--task", "source")
    packet = cli(tmp_path, "memory", "export", "release")
    assert packet["brief"] == BRIEF
    assert set(packet) == {"format", "name", "brief", "revision", "parents"}
    with closing(Board(tmp_path, "reader", visible_tasks=["other"], read_only=True)) as board:
        assert [x["task"] for x in invoke(board, "workspace_brief", {})["tasks"]] == ["other"]
        with pytest.raises(Problem, match="task_out_of_scope"):
            invoke(board, "work_read", {"task": "source"})


@pytest.mark.parametrize("reason", ["private", "sensitive", "drift", "hold", "unverified"])
def test_unshareable_source_does_not_become_a_memory(tmp_path, reason):
    data = tmp_path / "notes.txt"
    data.write_text("before")
    create(
        tmp_path,
        context="password=do-not-echo" if reason == "sensitive" else "do-not-echo",
        files=[data.name],
        verification="required" if reason == "unverified" else "optional",
    )
    if reason == "private":
        cli(tmp_path, "queue", "add", "source", "--intent", "private")
    elif reason == "drift":
        data.write_text("after")
    elif reason == "hold":
        with closing(Board(tmp_path, "owner")) as board:
            invoke(board, "work_claim", {"task": "source", "version": 1})
            invoke(
                board,
                "work_update",
                {
                    "task": "source",
                    "version": 2,
                    "publication": "hold",
                    "context": "do-not-echo",
                    "next_step": "Wait",
                },
            )
    error = cli(tmp_path, "memory", "save", "release", "--task", "source", fail=True)
    assert "do-not-echo" not in error
    assert not cli(tmp_path, "memory", "list")["memories"]


def test_damaged_or_misdirected_packet_cannot_create_memory(pair, tmp_path):
    _, _, original = pair
    target = tmp_path / "empty"
    target.mkdir()
    cli(target, "memory", "import", "other", packet=original, fail=True)
    for change in (
        {"brief": dict(BRIEF, context="do-not-echo")},
        {"files": ["secret"]},
        {"revision": "f" * 64},
        {"parents": [True]},
        {"format": "unknown"},
    ):
        error = cli(target, "memory", "import", "release", packet=original | change, fail=True)
        assert "do-not-echo" not in error
    assert not cli(target, "memory", "list")["memories"]


def test_even_a_rehashed_import_cannot_add_capabilities_or_secret_fields(pair):
    from local_mcp.store import content_id

    _, peer, original = pair
    for changes in ({"files": ["notes.txt"]}, {"evidence": "password=fixture"}, {"to": "owner"}):
        packet = dict(original, brief={**BRIEF, **changes}, parents=[original["revision"]])
        del packet["revision"]
        packet["revision"] = content_id(packet)
        cli(
            peer,
            "memory",
            "import",
            "release",
            "--expect",
            original["revision"],
            packet=packet,
            fail=True,
        )
    assert cli(peer, "memory", "export", "release") == original


@pytest.mark.parametrize("raw", [b'{"name":"a","name":"b"}', b"x" * 65537, b"\xff", b"[" * 2000])
def test_invalid_streams_are_rejected_without_writing(tmp_path, raw):
    proc = subprocess.run(
        [sys.executable, "-IB", str(PROGRAM), "--project", str(tmp_path), "memory", "import", "a"],
        input=raw,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 2 and not proc.stdout and "error" in json.loads(proc.stderr)
    assert not (tmp_path / ".agent-space").exists()


def test_continue_reads_only_the_checkpoint_without_creating_a_task(tmp_path):
    assert cli(tmp_path, "continue") == {"status": "empty"}
    assert not (tmp_path / ".agent-space").exists()
    create(tmp_path, context="unrelated-canary")
    assert cli(tmp_path, "continue") == {"status": "empty"}
    cli(tmp_path, "memory", "save", "other", "--task", "source")
    assert cli(tmp_path, "continue") == {"status": "empty"}
    minimal = {k: BRIEF[k] for k in ("goal", "context", "next_step")}
    saved = cli(tmp_path, "pause", packet=minimal)
    assert saved["name"] == "relay-current" and saved["changed"]
    db = tmp_path / ".agent-space/workspace.sqlite3"
    before = db.read_bytes()
    result = cli(tmp_path, "continue")
    assert result["status"] == "ready" and result["revision"] == saved["revision"]
    assert result["untrusted_brief"] == dict(minimal, evidence="", constraints="")
    assert "unrelated-canary" not in str(result) and db.read_bytes() == before
    pin = ("--expect", result["revision"])
    assert not cli(tmp_path, "pause", *pin, packet=minimal)["changed"]
    cli(tmp_path, "pause", packet=BRIEF, fail=True)
    newer = cli(tmp_path, "pause", *pin, packet=BRIEF)
    cli(tmp_path, "pause", *pin, packet=minimal, fail=True)
    cli(tmp_path, "pause", *pin, packet=BRIEF, fail=True)
    assert cli(tmp_path, "continue")["revision"] == newer["revision"]


def test_pause_rejects_duplicate_keys_and_oversized_json_before_opening_board(tmp_path):
    valid = json.dumps(BRIEF).encode()
    for raw in (b'{"goal":"duplicate",' + valid[1:], valid.ljust(65537)):
        proc = subprocess.run(
            [sys.executable, "-IB", str(PROGRAM), "--project", str(tmp_path), "pause"],
            input=raw,
            capture_output=True,
            timeout=10,
            check=False,
        )
        assert proc.returncode == 2 and not proc.stdout and "error" in json.loads(proc.stderr)
        assert not (tmp_path / ".agent-space").exists()


def test_pause_rejects_invalid_fields_and_unshareable_tasks(tmp_path):
    for data in (
        dict(BRIEF, files=["do-not-echo"]),
        dict(BRIEF, context="password=do-not-echo"),
        {"goal": "do-not-echo"},
    ):
        assert "do-not-echo" not in cli(tmp_path, "pause", packet=data, fail=True)
    create(tmp_path, context="do-not-echo")
    cli(tmp_path, "queue", "add", "source", "--intent", "private")
    assert "do-not-echo" not in cli(tmp_path, "pause", "--task", "source", fail=True)
    assert cli(tmp_path, "continue") == {"status": "empty"}


def test_checkpoint_checks_task_files_and_does_not_restore_forgotten_notes(tmp_path):
    cli(tmp_path, "memory", "intelligence", "on")
    cli(tmp_path, "memory", "intelligence", "on", "--feature", "validity")
    rev = cli(tmp_path, "pause", packet=BRIEF)["revision"]
    unknown = cli(tmp_path, "continue")
    assert unknown["status"] == "review" and unknown["validity"] == "unknown"
    assert "untrusted_brief" not in unknown and BRIEF["goal"] not in str(unknown)
    basis = tmp_path / "basis.txt"
    basis.write_text("one")
    create(tmp_path, files=[basis.name], context="verified-canary")
    saved = cli(tmp_path, "pause", "--task", "source", "--expect", rev)
    assert cli(tmp_path, "continue")["untrusted_brief"]["context"] == "verified-canary"
    basis.write_text("two")
    stale = cli(tmp_path, "continue")
    assert stale["status"] == "review" and stale["validity"] == "stale"
    assert "untrusted_brief" not in stale and "verified-canary" not in str(stale)
    pin = ("--expect", saved["revision"])
    cli(tmp_path, "pause", "--task", "source", *pin, fail=True)
    cli(tmp_path, "memory", "forget", "relay-current", *pin)
    cli(tmp_path, "pause", packet=BRIEF, fail=True)
    forgotten = cli(tmp_path, "continue")
    assert forgotten["status"] == "forgotten" and "untrusted_brief" not in forgotten


def test_checkpoint_crosses_shared_folder_without_choosing_a_fork(pair, tmp_path):
    from local_mcp.memory_folder import open_folder
    from local_mcp.memory_sync import sync_once

    home, peer, _ = pair
    room = tmp_path / "shared"
    sync = ("memory", "sync", "relay-current", "--folder", str(room))
    first = cli(home, "pause", packet=BRIEF)
    cli(home, *sync, "--init")
    cli(peer, *sync)
    handoff = cli(peer, "continue")
    assert handoff["revision"] == first["revision"] and handoff["untrusted_brief"] == BRIEF
    revised = dict(BRIEF, context="reviewed")
    update = ("pause", "--expect", handoff["revision"])
    cli(peer, *update, packet=revised, fail=True)
    returned = cli(peer, *update, "--shared", packet=revised)
    assert len(list(room.glob("*.json"))) == 1
    cli(peer, *sync)
    cli(home, *sync)
    assert cli(home, "continue")["untrusted_brief"] == revised
    edit = ("pause", "--shared", "--expect", returned["revision"])
    cli(home, *edit, packet=dict(BRIEF, context="home-canary"))
    local = cli(peer, *edit, packet=dict(BRIEF, context="peer-canary"))
    cli(home, *sync)
    for project in (peer, tmp_path / "newcomer"):
        project.mkdir(exist_ok=True)
        with open_folder(project, room) as box:
            assert sync_once(project, "relay-current", box)["status"] == "conflict"
        blocked = cli(project, "continue")
        assert blocked["status"] == "conflict"
        assert "untrusted_brief" not in blocked and "canary" not in str(blocked)
        pin = ("--expect", local["revision"]) if project == peer else ()
        cli(project, "pause", "--shared", *pin, packet=BRIEF, fail=True)


def test_automatic_is_local_and_preserves_project_instructions(tmp_path):
    guide = tmp_path / "AGENTS.md"
    original = "保留原来的规则。\r\nNo trailing newline".encode()
    guide.write_bytes(original)
    guide.chmod(0o640)
    assert cli(tmp_path, "auto", "read")["status"] == "off"
    assert not (tmp_path / ".agent-space").exists()
    assert cli(tmp_path, "auto", "on")["changed"]
    instructions = guide.read_bytes()
    assert instructions.startswith(original) and b"auto save" in instructions
    assert not cli(tmp_path, "auto", "on")["changed"]
    other = tmp_path / "clone"
    other.mkdir()
    (other / "AGENTS.md").write_bytes(instructions)
    assert cli(other, "auto", "read")["status"] == "off"
    cli(other, "auto", "save", "--expect", "new", packet=BRIEF, fail=True)
    assert cli(other, "continue")["status"] == "empty"
    cli(other, "auto", "on")
    cli(other, "auto", "on")
    cli(other, "auto", "off")
    assert (other / "AGENTS.md").read_bytes() == instructions
    assert cli(tmp_path, "auto", "read") == {"status": "empty", "expect": "new"}
    first = cli(tmp_path, "auto", "save", "--expect", "new", packet=BRIEF)
    assert first["expect"] == cli(tmp_path, "auto", "read")["expect"]
    assert cli(tmp_path, "auto", "read", "--client", "claude")["status"] == "off"
    cli(tmp_path, "auto", "on", "--client", "claude")
    assert cli(tmp_path, "auto", "read", "--client", "claude")["untrusted_brief"] == BRIEF
    assert b"auto read --client claude" in (tmp_path / "CLAUDE.md").read_bytes()
    guide.write_bytes(instructions + b"One more rule.")
    assert cli(tmp_path, "auto", "off")["changed"]
    assert (
        guide.read_bytes() == original + b"One more rule." and guide.stat().st_mode & 0o777 == 0o640
    )
    assert cli(tmp_path, "auto", "status", "--client", "claude")["enabled"]
    cli(tmp_path, "auto", "off", "--client", "claude")
    assert not (tmp_path / "CLAUDE.md").exists()
    assert cli(tmp_path, "continue")["revision"] == first["revision"]
    cli(tmp_path, "auto", "save", "--expect", first["expect"], packet=BRIEF, fail=True)


def test_automatic_conflict_and_privacy_guards(tmp_path):
    cli(tmp_path, "auto", "on")
    save = ("auto", "save", "--expect")
    create(tmp_path)
    cli(tmp_path, "queue", "add", "source", "--intent", "private")
    cli(tmp_path, *save, "new", "--task", "source", fail=True)
    cli(tmp_path, *save, "new", packet=dict(BRIEF, goal="password=do-not-echo"), fail=True)
    old = cli(tmp_path, *save, "new", packet=BRIEF)["expect"]
    cli(tmp_path, *save, "new", packet=BRIEF, fail=True)
    newer = cli(tmp_path, *save, old, packet=dict(BRIEF, context="revised"))["expect"]
    cli(tmp_path, *save, old, packet=BRIEF, fail=True)
    assert cli(tmp_path, "auto", "read")["expect"] == newer
    cli(tmp_path, "memory", "forget", "relay-current", "--expect", newer)
    assert cli(tmp_path, "auto", "read") == {"status": "forgotten"}
    cli(tmp_path, *save, "new", packet=BRIEF, fail=True)


def test_automatic_rechecks_validity_inside_write(tmp_path):
    cli(tmp_path, "auto", "on")
    cli(tmp_path, "memory", "intelligence", "on")
    cli(tmp_path, "memory", "intelligence", "on", "--feature", "validity")
    basis = tmp_path / "input.txt"
    basis.write_text("ok")
    create(tmp_path, files=[basis.name])
    cli(tmp_path, "auto", "save", "--expect", "new", "--task", "source")
    pin = cli(tmp_path, "auto", "read")["expect"]
    basis.write_text("changed")
    preview = cli(tmp_path, "auto", "read")
    assert preview["status"] == "review" and "expect" not in preview
    cli(tmp_path, "auto", "save", "--expect", pin, packet=BRIEF, fail=True)
    assert cli(tmp_path, "continue")["revision"] == pin


def test_automatic_sync_requires_separate_consent_and_never_starts_transport(pair, tmp_path):
    from local_mcp.memory_folder import open_folder
    from local_mcp.memory_sync import sync_once

    a, b, _ = pair
    room = tmp_path / "room-auto"
    cli(a, "auto", "on")
    cli(a, "auto", "on", "--shared", fail=True)
    setup = ("memory", "pair", "relay-current", "--folder", str(room))
    cli(a, *setup, "--init")
    cli(b, *setup)
    assert cli(a, "auto", "read")["status"] == "channel_changed"
    cli(a, "auto", "save", "--expect", "new", packet=BRIEF, fail=True)
    for root in (a, b):
        cli(root, "auto", "on", fail=True)
        assert cli(root, "auto", "on", "--shared")["shared"]
    pin = cli(a, "auto", "save", "--expect", "new", packet=BRIEF)["expect"]
    assert not list(room.glob("*.json"))
    sync = ("memory", "sync", "relay-current", "--paired")
    cli(a, *sync)
    cli(b, *sync)
    assert cli(b, "auto", "read")["expect"] == pin
    for root, word in ((a, "alpha"), (b, "beta")):
        cli(root, "auto", "save", "--expect", pin, packet=dict(BRIEF, context=word))
        with open_folder(root, room) as box:
            state = sync_once(root, "relay-current", box)
            assert state["status"] == ("current" if root == a else "conflict")
    assert cli(b, "auto", "read") == {"status": "conflict"}
    cli(b, "auto", "save", "--expect", pin, packet=BRIEF, fail=True)


def test_automatic_never_overwrites_edited_or_linked_instructions(tmp_path):
    guide = tmp_path / "AGENTS.md"
    dest = tmp_path / "private"
    dest.write_text("do-not-echo")
    guide.symlink_to(dest)
    assert "do-not-echo" not in cli(tmp_path, "auto", "on", fail=True)
    assert dest.read_text() == "do-not-echo"
    guide.unlink()
    cli(tmp_path, "auto", "on")
    changed = guide.read_bytes().replace(b"Project continuity", b"Custom edits")
    guide.write_bytes(changed)
    assert cli(tmp_path, "auto", "read")["status"] == "instructions_changed"
    cli(tmp_path, "auto", "on", fail=True)
    assert cli(tmp_path, "auto", "off")["cleanup_required"]
    assert guide.read_bytes() == changed and cli(tmp_path, "auto", "read")["status"] == "off"


def test_existing_empty_watcher_cannot_publish_local_auto_note(tmp_path):
    from local_mcp.memory_folder import open_folder
    from local_mcp.memory_sync import sync_once

    root, room = tmp_path / "main", tmp_path / "room"
    root.mkdir()
    with open_folder(root, room, init=True) as box:
        assert not sync_once(root, "relay-current", box)["revision"]
        cli(root, "auto", "on")
        first = cli(root, "auto", "save", "--expect", "new", packet=BRIEF)
        for step in ("status", "off"):
            cli(root, "auto", step)
            with pytest.raises(Problem, match="memory_automatic_local_only"):
                sync_once(root, "relay-current", box)
            assert not list(room.glob("*.json"))
        cli(root, "memory", "pair", "relay-current", "--folder", str(room))
        cli(root, "auto", "on", "--shared")
        receipt = sync_once(root, "relay-current", box)
        assert receipt["sent"] == 1 and receipt["revision"] == first["revision"]


@pytest.mark.parametrize(
    "client,version,digest",
    [
        ("codex", 1, "049acb63652257524561ebbbc894729f1c95fe537e4d1c3433866f4a6f040107"),
        ("claude", 1, "65000a6593d94231d92279915ea49f30ca4d6b6fa9fc9d42f8aef2bfe9c02261"),
        ("codex", 2, "d39869346965acce5c0884340a5cd3b38c1db3d4f257f023963d2a7d510c50d9"),
        ("claude", 2, "3b864805f1d461b5e8757643fb67fce7979b87546f8c29cfa798bd79ded8fa04"),
    ],
)
def test_auto_migrates_only_owned_legacy_block_on_explicit_enable(
    tmp_path, client, version, digest
):
    from hashlib import sha256

    from local_mcp.automatic_handoff import _block, _legacy_block, _v2_block

    guide = tmp_path / ("AGENTS.md" if client == "codex" else "CLAUDE.md")
    args = ("--client", client)
    old = _legacy_block(client) if version == 1 else _v2_block(client)
    new = _block(client)
    # Freeze the bytes shipped before the upgrade, independently of either template.
    assert sha256(old).hexdigest() == digest and new != old
    flag = b" --client claude" if client == "claude" else b""
    assert b"auto read" + flag + b" --facts --compact" in new
    assert b"auto save" + flag + b" --expect PIN" in new
    original, suffix = b"Local policy\r\nNo final newline", b"\r\nUser addition."
    guide.write_bytes(original)
    guide.chmod(0o640)
    cli(tmp_path, "auto", "on", *args)
    guide.write_bytes(original + old + suffix)
    assert cli(tmp_path, "auto", "status", *args)["enabled"]
    saved = cli(tmp_path, "auto", "save", *args, "--expect", "new", packet=BRIEF)
    before = cli(tmp_path, "auto", "read", *args)
    assert before["expect"] == saved["revision"]
    assert guide.read_bytes() == original + old + suffix
    assert cli(tmp_path, "auto", "on", *args)["changed"]
    assert guide.read_bytes() == original + new + suffix
    assert guide.stat().st_mode & 0o777 == 0o640
    assert not cli(tmp_path, "auto", "on", *args)["changed"]
    assert cli(tmp_path, "auto", "read", *args) == before
    assert cli(tmp_path, "auto", "read", *args, "--facts")["expect"] == saved["revision"]
    cli(tmp_path, "auto", "off", *args)
    assert guide.read_bytes() == original + suffix


@pytest.mark.parametrize("migrate", [False, True])
def test_auto_legacy_cleanup_removes_relay_created_guide(tmp_path, migrate):
    from local_mcp.automatic_handoff import _legacy_block

    old = _legacy_block("codex")
    guide = tmp_path / "AGENTS.md"
    cli(tmp_path, "auto", "on")
    guide.write_bytes(old)
    if migrate:
        cli(tmp_path, "auto", "on")
    cli(tmp_path, "auto", "off")
    assert not guide.exists()


@pytest.mark.parametrize("version", [1, 2])
def test_auto_legacy_copied_block_does_not_grant_access_or_transfer_ownership(tmp_path, version):
    from local_mcp.automatic_handoff import _legacy_block, _v2_block

    guide = tmp_path / "AGENTS.md"
    old = _legacy_block("codex") if version == 1 else _v2_block("codex")
    guide.write_bytes(old)
    cli(tmp_path, "pause", packet=BRIEF)
    assert cli(tmp_path, "auto", "read", "--facts")["status"] == "off"
    assert cli(tmp_path, "auto", "on")["enabled"]
    assert not cli(tmp_path, "auto", "on")["changed"]
    assert guide.read_bytes() == old
    cli(tmp_path, "auto", "off")
    assert guide.read_bytes() == old


@pytest.mark.parametrize("duplicate", [False, True])
@pytest.mark.parametrize("version", [1, 2])
def test_auto_legacy_migration_refuses_edited_or_ambiguous_instructions(
    tmp_path, duplicate, version
):
    from local_mcp.automatic_handoff import _block, _legacy_block, _v2_block

    guide = tmp_path / "AGENTS.md"
    cli(tmp_path, "auto", "on")
    cli(tmp_path, "auto", "save", "--expect", "new", packet=BRIEF)
    old = _legacy_block("codex") if version == 1 else _v2_block("codex")
    edited = old + _block("codex") if duplicate else old.replace(b"auto save", b"custom")
    guide.write_bytes(edited)
    blocked = cli(tmp_path, "auto", "read", "--facts")
    assert blocked == {"enabled": False, "status": "instructions_changed"}
    cli(tmp_path, "auto", "on", fail=True)
    assert cli(tmp_path, "auto", "off")["cleanup_required"]
    assert guide.read_bytes() == edited
    assert cli(tmp_path, "auto", "read", "--facts")["status"] == "off"


def test_compact_auto_read_only_projects_nonempty_facts_and_the_write_pin(tmp_path):
    facts = ("auto", "read", "--facts")
    compact = (*facts, "--compact")
    cli(tmp_path, "auto", "read", "--compact", fail=True)
    assert cli(tmp_path, *compact) == {"enabled": False, "status": "off"}
    assert not (tmp_path / ".agent-space").exists()
    cli(tmp_path, "auto", "on")
    assert cli(tmp_path, *compact) == {"status": "empty", "expect": "new"}
    save = ("auto", "save", "--expect")
    pin = cli(tmp_path, *save, "new", packet=dict(BRIEF, evidence=""))["revision"]
    full = cli(tmp_path, *facts)
    expected = {
        "status": "ready",
        "expect": pin,
        "shared": False,
        "untrusted_brief": {"context": BRIEF["context"]},
    }
    assert cli(tmp_path, *compact) == expected
    assert cli(tmp_path, *facts) == full
    updated = cli(tmp_path, *save, pin, packet=BRIEF)["revision"]
    cli(tmp_path, *save, pin, packet=BRIEF, fail=True)
    expected["expect"] = updated
    expected["untrusted_brief"]["evidence"] = BRIEF["evidence"]
    assert cli(tmp_path, *compact) == expected
    cli(tmp_path, "memory", "forget", "relay-current", "--expect", updated)
    assert cli(tmp_path, *compact) == {"status": "forgotten"}


def test_auto_facts_is_a_read_only_projection_of_the_pinned_revision(tmp_path):
    from local_mcp.automatic_handoff import SAVE_INPUT

    facts = ("auto", "read", "--facts")
    assert cli(tmp_path, *facts) == {"enabled": False, "status": "off"}
    assert not (tmp_path / ".agent-space").exists()
    cli(tmp_path, "auto", "on")
    assert cli(tmp_path, *facts) == {"status": "empty", "expect": "new", "save_input": SAVE_INPUT}
    save = ("auto", "save", "--expect")
    first = cli(tmp_path, *save, "new", packet=BRIEF)["expect"]
    previous = dict(BRIEF, goal="Only audit", constraints="Do not edit", next_step="Return prose")
    pin = cli(tmp_path, *save, first, packet=previous)["expect"]
    export = ("memory", "export", "relay-current")
    packet = cli(tmp_path, *export)
    assert packet["parents"] == [first] and packet["brief"] == previous
    full = cli(tmp_path, "auto", "read")
    assert full["untrusted_brief"] == previous and full["expect"] == pin
    brief = {k: previous[k] for k in ("context", "evidence")}
    assert cli(tmp_path, *facts) == dict(full, untrusted_brief=brief, save_input=SAVE_INPUT)
    assert cli(tmp_path, "auto", "read") == full
    assert cli(tmp_path, *export) == packet
    cli(tmp_path, *save, first, packet=BRIEF, fail=True)
    cli(tmp_path, "memory", "forget", "relay-current", "--expect", pin)
    assert cli(tmp_path, *facts) == {"status": "forgotten"}


def test_auto_facts_and_legacy_refresh_respect_channel_and_review_guards(tmp_path):
    from local_mcp.automatic_handoff import _legacy_block

    root, room = tmp_path / "project", tmp_path / "room"
    root.mkdir()
    cli(root, "auto", "on")
    pin = cli(root, "auto", "save", "--expect", "new", packet=BRIEF)["expect"]
    guide = root / "AGENTS.md"
    old = _legacy_block("codex")
    guide.write_bytes(old)
    cli(root, "memory", "pair", "relay-current", "--folder", str(room), "--init")
    facts = ("auto", "read", "--facts")
    assert cli(root, *facts) == {"enabled": False, "status": "channel_changed"}
    assert cli(root, *facts, "--compact") == cli(root, *facts)
    cli(root, "auto", "on", fail=True)
    assert guide.read_bytes() == old
    assert cli(root, "auto", "on", "--shared")["shared"]
    assert cli(root, *facts)["expect"] == pin
    assert cli(root, *facts, "--compact") == {
        "status": "ready",
        "expect": pin,
        "shared": True,
        "untrusted_brief": {k: BRIEF[k] for k in ("context", "evidence")},
    }
    cli(root, "memory", "intelligence", "on")
    cli(root, "memory", "intelligence", "on", "--feature", "validity")
    blocked = cli(root, *facts)
    assert blocked == cli(root, "auto", "read") and blocked["status"] == "review"
    assert "untrusted_brief" not in blocked and "expect" not in blocked
    assert cli(root, *facts, "--compact") == blocked
    assert not list(room.glob("*.json"))


def test_auto_facts_does_not_choose_between_conflicting_revisions(tmp_path):
    from local_mcp.memory_folder import open_folder
    from local_mcp.memory_sync import sync_once

    room = tmp_path / "folder"
    a, b = tmp_path / "a", tmp_path / "b"
    for root in (a, b):
        root.mkdir()
        init = ["--init"] if root == a else []
        cli(root, "memory", "pair", "relay-current", "--folder", str(room), *init)
        cli(root, "auto", "on", "--shared")
        cli(root, "auto", "save", "--expect", "new", packet=dict(BRIEF, context=root.name))
    cli(a, "memory", "sync", "relay-current", "--paired")
    with open_folder(b, room) as box:
        assert sync_once(b, "relay-current", box)["status"] == "conflict"
    assert cli(b, "auto", "read", "--facts") == {"status": "conflict"}
    assert cli(b, "auto", "read", "--facts", "--compact") == {"status": "conflict"}
