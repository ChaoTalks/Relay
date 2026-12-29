"""A supplied conclusion uses the same revision, disclosure and consent checks as a brief."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from local_mcp.memory_folder import open_folder
from local_mcp.memory_sync import sync_once

PROGRAM = Path(__file__).resolve().parents[1] / "local_mcp/pair.py"
NOTE = "relay-current"
SAVE = ("auto", "save", "--conclusion", "--expect")
EXPORT = ("memory", "export", NOTE)


def cli(root, *args, data=b"", reject=False):
    result = subprocess.run(
        [sys.executable, "-IB", PROGRAM, "--project", root, *args],
        cwd=root,
        input=data.encode() if isinstance(data, str) else data,
        capture_output=True,
        timeout=15,
        check=False,
    )
    if reject:
        assert result.returncode == 2 and not result.stdout
        assert b"Traceback" not in result.stderr and b"do-not-echo" not in result.stderr
        return
    assert result.returncode == 0 and not result.stderr, result.stderr
    return json.loads(result.stdout)


def test_conclusion_is_pinned_idempotent_and_round_trips_as_a_brief(tmp_path):
    cli(tmp_path, "auto", "on")
    text = "用例 A  已通过，B 尚未复核。"
    pin = cli(tmp_path, *SAVE, "new", data=f" \t{text}\r\n")["expect"]
    original = cli(tmp_path, *EXPORT)
    assert original["format"] == "relay-memory-v1" and original["revision"] == pin
    brief = original["brief"]
    assert set(brief) == {"goal", "context", "evidence", "constraints", "next_step"}
    assert brief["context"] == text and brief["evidence"] == ""
    assert text not in brief["goal"] and text not in str(cli(tmp_path, "memory", "list"))
    assert cli(tmp_path, "continue")["untrusted_brief"] == brief
    assert cli(tmp_path, "auto", "read")["untrusted_brief"] == brief
    facts = cli(tmp_path, "auto", "read", "--facts")
    assert facts["untrusted_brief"] == {"context": text, "evidence": ""}
    same = cli(tmp_path, *SAVE, facts["expect"], data=text)
    assert not same["changed"] and same["expect"] == pin
    cli(tmp_path, *SAVE, "new", data="Do not replace", reject=True)
    assert cli(tmp_path, *EXPORT) == original
    update = cli(tmp_path, *SAVE, pin, data="已" * 2400)
    cli(tmp_path, *SAVE, pin, data="Stale writer", reject=True)
    current = cli(tmp_path, *EXPORT)
    assert current["revision"] == update["expect"] != pin and current["parents"] == [pin]
    assert current["brief"]["context"] == "已" * 2400 and text not in str(current)


def test_conclusion_rejects_invalid_input_without_leaking_or_truncating(tmp_path):
    cli(tmp_path, "auto", "on")
    pin = cli(tmp_path, *SAVE, "new", data="Previously checked")["expect"]
    for data in (
        b"",
        " \t\n",
        "字" * 2401,
        b"do-not-echo".ljust(65537),
        b"do-not-echo\xff",
        b"do-not-echo\x00",
        "password=do-not-echo",
        "do-not-echo/private",
        '{"goal":"do-not-echo","context":"old","next_step":"old"}',
    ):
        cli(tmp_path, *SAVE, pin, data=data, reject=True)
    assert cli(tmp_path, *EXPORT)["revision"] == pin


@pytest.mark.parametrize("task", [False, True])
def test_conclusion_never_flattens_existing_brief_or_task(tmp_path, task):
    cli(tmp_path, "auto", "on")
    brief = {"goal": "Review export", "context": "First pass", "next_step": "Check retry"}
    if task:
        cli(tmp_path, "create", data=json.dumps(dict(brief, task="review")))
        args = ("--task", "review")
        cli(tmp_path, *SAVE, "new", *args, data="New finding", reject=True)
        cli(tmp_path, "auto", "save", "--expect", "new", *args)
    else:
        cli(tmp_path, "pause", data=json.dumps(brief))
    before = cli(tmp_path, *EXPORT)
    cli(tmp_path, *SAVE, before["revision"], data="New finding", reject=True)
    assert cli(tmp_path, *EXPORT) == before


def test_conclusion_requires_client_consent_and_cannot_undo_forgetting(tmp_path):
    cli(tmp_path, *SAVE, "new", data="No consent", reject=True)
    cli(tmp_path, "auto", "on")
    cli(tmp_path, *SAVE, "new", "--client", "claude", data="Wrong client", reject=True)
    pin = cli(tmp_path, *SAVE, "new", data="Local result")["expect"]
    cli(tmp_path, "memory", "forget", NOTE, "--expect", pin)
    cli(tmp_path, *SAVE, "new", data="Do not recreate", reject=True)
    assert cli(tmp_path, "auto", "read") == {"status": "forgotten"}


def test_conclusion_rechecks_evidence_and_does_not_inherit_an_old_anchor(tmp_path):
    cli(tmp_path, "auto", "on")
    cli(tmp_path, "memory", "intelligence", "on")
    cli(tmp_path, "memory", "intelligence", "on", "--feature", "validity")
    pin = cli(tmp_path, *SAVE, "new", data="First result")["expect"]
    basis = tmp_path / "basis.txt"
    basis.write_text("original")
    cli(tmp_path, "memory", "anchor", NOTE, "--expect", pin, "--file", basis.name)
    assert cli(tmp_path, "auto", "read")["expect"] == pin
    basis.write_text("changed")
    cli(tmp_path, *SAVE, pin, data="Outdated result", reject=True)
    assert cli(tmp_path, "auto", "read")["validity"] == "stale"
    basis.write_text("original")
    new = cli(tmp_path, *SAVE, pin, data="New result")["expect"]
    check = cli(tmp_path, "auto", "read", "--facts")
    assert check["revision"] == new and check["validity"] == "unknown"
    assert check["status"] == "review" and "untrusted_brief" not in check


def test_conclusion_cannot_overwrite_a_conflicting_shared_note(tmp_path):
    room = tmp_path / "room"
    for name in ("first", "second"):
        root = tmp_path / name
        root.mkdir()
        init = ["--init"] if name == "first" else []
        cli(root, "memory", "pair", NOTE, "--folder", str(room), *init)
        cli(root, "auto", "on", "--shared")
        pin = cli(root, *SAVE, "new", data=name)["expect"]
        with open_folder(root, room) as box:
            state = sync_once(root, NOTE, box)
    assert state["status"] == "conflict"
    cli(root, *SAVE, pin, data="Do not select a branch", reject=True)
    assert cli(root, "auto", "read") == {"status": "conflict"}
    assert cli(root, *EXPORT)["revision"] == pin
