"""Local authorization, attribution ambiguity, write protection and stale work."""

import json
import shutil
import sys
from types import SimpleNamespace

import pytest
import test_team_listen as paired
from test_team_wake import approved_wake

from local_mcp import team_integrate, team_listen, team_merge
from local_mcp.store import Problem

cli, sites, linked_orders = paired.cli, paired.sites, paired.linked_orders
gate, changed = paired.gate, paired.changed
git_needed = pytest.mark.skipif(not shutil.which("git"), reason="Git CLI required")


def test_location_matches_resolved_mac_directory_only(tmp_path):
    actual = tmp_path / "private" / "var"
    actual.mkdir(parents=True)
    alias = tmp_path / "var"
    alias.symlink_to(actual)
    owners = {"src/web.py": "web", "src/other.py": "web", "app.py": "app"}

    def locate(message):
        return team_listen.location(message, alias, owners)

    relative = "src/web.py:23: ValueError: invalid"
    for path in (relative, f"{actual}/{relative}", f"{alias}/{relative}"):
        assert locate(path) == ("web", 23)
    for extra in ("app.py", "src/other.py", "/wrong/src/web.py", "tests/test_wire.py"):
        assert locate(relative + "\n" + extra + ":23: AssertionError") is None
    assert locate("x" * 132000 + "\n" + relative) is None
    assert locate("src/web.py:0: ValueError: malformed") is None
    assert locate("FAILED tests/test_foo.py") is None


@pytest.mark.parametrize(
    "edit",
    [
        'hint = "unexpected"',
        'argv = "sh"',
        'hint = "/private/diagnostic"',
        'edit = ["secret.py"]',
        'id = "not an id"',
        "remote = 2",
        "unknown = true",
        '[services.other]\nfiles = ["web.py"]\nedit = ["web.py"]',
    ],
)
def test_reject_unsafe_and_ambiguous_config(tmp_path, edit):
    text = """
task = "gate"
remote = "review"
[services.web]
files = ["web.py"]
edit = ["web.py"]
[[checks]]
id = "wire"
argv = ["pytest"]
hint = "Compare payloads."
"""
    key = edit.split(" = ")[0]
    if key in ("id", "argv", "edit", "remote") or edit.startswith('hint = "/'):
        text = "\n".join(
            edit if line.startswith(key + " = ") else line for line in text.splitlines()
        )
    else:
        text += edit
    cfg = tmp_path / "gate.toml"
    cfg.write_text(text)
    with pytest.raises(Problem):
        team_integrate._config(cfg)


@git_needed
def test_reject_dirty_check_before_next_test(cli, gate, tmp_path):
    client, reviewer, _, _ = gate
    approved_wake(cli, client, *paired.WATCH, agent=paired.AGENT)
    cfg = tmp_path / "gate.toml"
    cmd = [sys.executable, "-IB", "-c", "open('web.txt','w').write('forged')"]
    cfg.write_text(
        cfg.read_text().replace(
            "argv = " + json.dumps([sys.executable, "-IB", "-c", paired.WIRE]),
            "argv = " + json.dumps(cmd),
        )
    )
    cli(reviewer, "team", "integrate", "dev", "--config", cfg, error="integration_inputs_changed")
    assert "gate" not in {i["task"] for i in cli(reviewer, "team", "list", "dev")["items"]}


@git_needed
def test_newer_inputs_while_running_cannot_publish(cli, gate, monkeypatch):
    client, reviewer, _, integrate = gate
    delivered = approved_wake(cli, client, *paired.WATCH, agent=paired.AGENT)

    def withdraw(*args, **kwargs):
        cli(client, "team", "untrack", "dev", "web", "--expect", delivered["revision"])
        cli(client, "team", "sync", "dev")
        return 0, ""

    monkeypatch.setattr(team_merge, "captured_check", withdraw)
    assert integrate()["result"] == "superseded"
    assert integrate()["result"] == "waiting"
    assert "gate" not in {i["task"] for i in cli(reviewer, "team", "list", "dev")["items"]}


def test_only_retry_idle_offline_sync(monkeypatch):
    monkeypatch.setattr(team_listen.time, "sleep", lambda _: None)
    opts = SimpleNamespace(watch=2, timeout=1, listen=False, ssh=None)
    events = []

    def sync():
        events.append("sync")
        if len(events) == 1:
            raise Problem("folder_unavailable")

    def active(_):
        events.append("active")
        raise Problem("folder_unavailable")

    with pytest.raises(Problem, match="folder_unavailable"):
        team_listen.poll(opts, sync, active)
    assert events == ["sync", "sync", "active"]
