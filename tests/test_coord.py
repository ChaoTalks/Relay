"""Session workflows in private, disposable projects with no host or network dependency."""

import argparse
import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from local_mcp import coord
from local_mcp.store import Problem, content_id

PROOF = ("Checked totals", "4/4 locally, no live customers", "Add boundary cases", "Independent")


@pytest.fixture
def cli(tmp_path, monkeypatch):
    parser = argparse.ArgumentParser()
    coord.add_parser(parser.add_subparsers())
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)

    def invoke(session, *words):
        if session is None:
            monkeypatch.delenv("RELAY_SESSION_ID", raising=False)
        else:
            monkeypatch.setenv("RELAY_SESSION_ID", f"test-session-{session}")
        args = parser.parse_args(["coord", *map(str, words)])
        return coord.run(tmp_path, args)

    return invoke


@pytest.fixture
def team(cli):
    cli("lead", "init", "--member", "api", "--member", "web", "--continuous")
    cli("a", "join", "api")
    cli("b", "join", "web")
    return cli


def sent(team, event):
    claim = team("lead", "take", event)
    receipt = team("lead", "sent", event, claim["receipt"])
    assert receipt["sent"] == event
    return claim


def test_session_bindings_and_no_implicit_project(cli, tmp_path, monkeypatch):
    with pytest.raises(Problem, match="coord_session_required"):
        cli(None, "status")
    with pytest.raises(Problem, match="coord_not_initialized"):
        cli("x", "scan")
    assert list(tmp_path.iterdir()) == []
    monkeypatch.setenv("CODEX_THREAD_ID", "host-thread-example")
    for bad in ("api", "coordinator", "../x", "API", "x" * 33):
        with pytest.raises(Problem, match="coord_invalid"):
            cli(None, "init", "--member", "api", "--member", bad)
    cli(None, "init", "--member", "api", "--member", "web")
    with pytest.raises(Problem, match="coord_already_initialized"):
        cli("b", "init", "--member", "api", "--member", "web")
    with pytest.raises(Problem, match="coord_join_required"):
        cli("a", "status")
    cli("a", "join", "api")
    for user, name in (("a", "web"), ("b", "api"), (None, "web"), ("b", "db")):
        with pytest.raises(Problem, match="coord_role_unavailable"):
            cli(user, "join", name)
    with pytest.raises(Problem, match="coord_peer_not_joined"):
        cli("a", "propose", "case", "web", "Why?", "Because")
    view = cli(None, "status")
    assert view["role"] == "coordinator" and view["joined"] == ["api"]
    assert view["revision"] == 2 and "bindings" not in view
    assert "delivery" not in view and not view["continuous"]
    data = (tmp_path / ".agent-space/workspace.sqlite3").read_bytes()
    assert b"host-thread-example" not in data and b"test-session-" not in data


def test_replies_and_private_resources(team):
    team("a", "post", "First run")
    team("a", "post", "Second run")
    assert team("b", "scan")["events"][0]["text"] == "Second run"
    with pytest.raises(Problem, match="coord_invalid_post"):
        team("b", "ack", "api", 1, "Old")
    team("b", "ack", "api", 2, "Seen")
    assert team("b", "scan")["events"] == []
    assert team("a", "status")["replies"]["api"]["web"]["text"] == "Seen"
    assert team("lead", "scan")["events"] == []
    team("b", "reserve", "runner", "Benchmark")
    with pytest.raises(Problem, match="coord_busy"):
        team("a", "reserve", "runner", "Test")
    for user, version in (("a", 1), ("b", 3)):
        with pytest.raises(Problem, match="coord_not_current_owner"):
            team(user, "release", "runner", version, "Free")
    team("b", "release", "runner", 1, "Free")
    assert team("a", "reserve", "runner", "Testing")["update"]["version"] == 3
    assert team("lead", "scan")["events"] == []


def test_reports_separate_from_updates_and_decisions(team):
    team("a", "finish", "unit", *PROOF)
    team("b", "finish", "unit", *PROOF, "--complete")
    team("a", "finish", "unit", *PROOF)
    with pytest.raises(Problem, match="coord_report_exists"):
        team("a", "finish", "unit", "Changed", *PROOF[1:])
    with pytest.raises(Problem, match="coord_report_exists"):
        team("a", "finish", "unit", *PROOF, "--blocked")
    with pytest.raises(Problem, match="coord_member_required"):
        team("lead", "finish", "unit", *PROOF)
    assert [i["event"] for i in team("lead", "scan")["events"]] == [
        "report:web:unit",
        "report:api:unit",
    ]
    sent(team, "report:web:unit")
    assert sent(team, "report:api:unit")["report"]["evidence"] == PROOF[1]
    assert team("lead", "scan")["events"][0]["kind"] == "continue"
    sent(team, "continue:api:unit")
    assert team("lead", "scan")["events"] == []
    team("a", "next", "unit", "started")
    assert team("a", "status")["reports"][1]["continuation"] == "started"


def test_no_reminders_for_outdated_manual_blocked_or_active_plans(team):
    team("lead", "mode", "manual")
    team("a", "finish", "first", *PROOF)
    sent(team, "report:api:first")
    team("lead", "mode", "continuous")
    assert team("lead", "scan")["events"] == []
    team("a", "finish", "second", *PROOF)
    sent(team, "report:api:second")
    team("a", "finish", "third", *PROOF, "--blocked")
    sent(team, "report:api:third")
    assert team("lead", "scan")["events"] == []
    with pytest.raises(Problem, match="coord_not_current_plan"):
        team("a", "next", "second", "started")
    team("a", "next", "third", "ready")
    item = team("lead", "scan")["events"][0]
    assert item["event"] == "continue:api:third:2"
    team("a", "next", "third", "started")
    with pytest.raises(Problem, match="coord_event_not_pending"):
        team("lead", "take", item["event"])


def test_mode_changes_keep_report_reminder_and_decision_leases(team, monkeypatch):
    clock = [10_000]
    monkeypatch.setattr(coord.time, "time", lambda: clock[0])
    team("a", "finish", "unit", *PROOF, "--complete")
    team("a", "propose", "check", "web", "Which runner?", "Local")
    team("a", "propose", "release", "web", "When?", "Tomorrow", "--approval")
    team("b", "agree", "release", 1, "Tests passed")
    clock[0] += 300
    events = ("report:api:unit", "remind:check:1:web", "decision:release:2")
    leases = {event: team("lead", "take", event)["receipt"] for event in events}
    for mode in ("continuous", "manual", "manual", "continuous"):
        team("lead", "mode", mode)
        assert team("lead", "scan")["events"] == []
    for event, receipt in leases.items():
        assert team("lead", "sent", event, receipt)["sent"] == event
    assert team("lead", "scan")["waiting"] == ["decision:release:2"]


def test_reenabling_continuous_does_not_revive_old_plans(team):
    team("a", "finish", "unit", *PROOF)
    sent(team, "report:api:unit")
    event = "continue:api:unit"
    receipt = team("lead", "take", event)["receipt"]
    team("lead", "mode", "manual")
    team("b", "finish", "review", *PROOF, "--blocked")
    sent(team, "report:web:review")
    plan = team("b", "next", "review", "ready")["report"]
    assert plan["continuation"] == "manual"
    team("lead", "mode", "continuous")
    assert team("lead", "scan")["events"] == []
    with pytest.raises(Problem, match="coord_event_not_pending"):
        team("lead", "sent", event, receipt)
    # Fresh unblocks still prompt once. Reapplying the current mode keeps the lease.
    team("b", "next", "review", "blocked")
    team("b", "next", "review", "ready")
    fresh = "continue:web:review:3"
    receipt = team("lead", "take", fresh)["receipt"]
    team("lead", "mode", "continuous")
    assert team("lead", "scan")["events"] == []
    team("lead", "sent", fresh, receipt)


def test_lease_interruption_recovery_and_dedup(team, monkeypatch):
    clock = [10_000]
    monkeypatch.setattr(coord.time, "time", lambda: clock[0])
    event = "report:api:work"
    team("a", "finish", "work", *PROOF, "--complete")
    with pytest.raises(Problem, match="coord_coordinator_required"):
        team("b", "take", event)
    old = team("lead", "take", event)["receipt"]
    with pytest.raises(Problem, match="coord_claimed"):
        team("lead", "take", event)
    assert not team("lead", "scan")["events"]
    assert old not in json.dumps(team("lead", "status"))
    clock[0] += 120
    assert team("lead", "scan")["events"][0]["event"] == event
    new = team("lead", "take", event)["receipt"]
    assert old != new
    with pytest.raises(Problem, match="coord_invalid_receipt"):
        team("lead", "sent", event, old)
    team("lead", "sent", event, new)
    with pytest.raises(Problem, match="coord_event_not_pending"):
        team("lead", "take", event)
    assert not team("lead", "scan")["events"]


def test_two_hosts_cannot_both_claim_one_event(team, tmp_path):
    team("a", "finish", "final", *PROOF)
    barrier = Barrier(2)

    def take(_):
        args = argparse.Namespace(action="take", event="report:api:final")
        barrier.wait(timeout=5)
        try:
            coord._call(tmp_path, args, content_id(["coord", "test-session-lead"]))
            return "claimed"
        except Problem as exc:
            return exc.details["error"]

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(take, range(2))) == ["claimed", "coord_claimed"]


def test_escalation_requires_participation_and_receipts(team, monkeypatch):
    clock = [1_000]
    monkeypatch.setattr(coord.time, "time", lambda: clock[0])
    team("a", "finish", "first", *PROOF)
    sent(team, "report:api:first")
    team("a", "propose", "round", "web", "Where to round?", "At checkout")
    assert team("lead", "scan")["events"] == []
    assert team("b", "scan")["events"][0]["kind"] == "respond"
    clock[0] += 300
    sent(team, "remind:round:1:web")
    assert team("lead", "scan")["events"] == []
    team("b", "counter", "round", 1, "Per line")
    assert team("lead", "scan")["events"] == []
    team("a", "escalate", "round", 2, "Totals differ")
    event = "decision:round:3"
    assert sent(team, event)["case"]["state"] == "needs_user"
    assert team("lead", "scan")["waiting"] == [event]
    assert not team("lead", "scan")["events"]
    with pytest.raises(Problem, match="coord_human_decision_required"):
        team("a", "decide", "round", 3, "Per order", "--human")
    team("lead", "decide", "round", 3, "Per order", "--human")
    team("b", "confirm", "round", 4)
    with pytest.raises(Problem, match="coord_stale_case"):
        team("a", "confirm", "round", 4)
    assert team("a", "confirm", "round", 5)["case"]["state"] == "closed"
    assert team("lead", "scan")["events"][0]["kind"] == "continue"
    assert team("lead", "scan")["waiting"] == []


def test_superseded_decision_cannot_be_sent(team):
    team("a", "propose", "deploy", "web", "Publish?", "Yes", "--approval")
    team("b", "agree", "deploy", 1, "Checks passed")
    event = "decision:deploy:2"
    receipt = team("lead", "take", event)["receipt"]
    team("a", "withdraw", "deploy", 2, "New failure")
    with pytest.raises(Problem, match="coord_event_not_pending"):
        team("lead", "sent", event, receipt)
    assert team("lead", "scan")["events"] == []


def test_pause_invalidates_lease_and_allows_resource_cleanup(team):
    team("a", "reserve", "runner", "Testing")
    team("b", "finish", "unit", *PROOF)
    event = "report:web:unit"
    receipt = team("lead", "take", event)["receipt"]
    with pytest.raises(Problem, match="coord_coordinator_required"):
        team("b", "pause")
    team("lead", "pause")
    assert not team("lead", "scan", "--wait", 300)["events"]
    with pytest.raises(Problem, match="coord_paused"):
        team("a", "post", "hello")
    team("a", "release", "runner", 1, "Free")
    team("lead", "resume")
    with pytest.raises(Problem, match="coord_invalid_receipt"):
        team("lead", "sent", event, receipt)
    sent(team, event)


def test_approval_added_by_peer_and_no_duplicate_confirmation_prompt(team, monkeypatch):
    clock = [15_000]
    monkeypatch.setattr(coord.time, "time", lambda: clock[0])
    team("a", "propose", "rollout", "web", "When?", "Tomorrow")
    team("b", "agree", "rollout", 1, "Needs approval", "--approval")
    sent(team, "decision:rollout:2")
    team("lead", "decide", "rollout", 2, "Defer", "--human")
    clock[0] += 300
    for target in ("api", "web"):
        claim = sent(team, f"remind:rollout:3:{target}")
        assert claim["target"] == target and claim["role"] == "coordinator"
    team("a", "confirm", "rollout", 3)
    clock[0] += 300
    assert team("lead", "scan")["events"] == []


def test_blocked_plan_can_resume_once_per_round(team):
    team("a", "finish", "unit", *PROOF)
    sent(team, "report:api:unit")
    sent(team, "continue:api:unit")
    team("a", "next", "unit", "blocked")
    assert team("lead", "scan")["events"] == []
    team("a", "next", "unit", "ready")
    sent(team, "continue:api:unit:2")
    assert team("lead", "scan")["events"] == []


def test_demo_and_private_export(cli, tmp_path):
    output = tmp_path / "sample.html"
    cli(None, "demo", "--lang", "zh", "--output", output)
    assert list(tmp_path.iterdir()) == [output]
    assert "多出来的 1 美分" in output.read_text()
    assert "会话协作 · 示例" in output.read_text()
    assert output.stat().st_mode & 0o777 == 0o600
    cli("lead", "init", "--member", "api", "--member", "web")
    with pytest.raises(Problem, match="coord_output_exists"):
        cli("lead", "board", "--output", output)
    second = tmp_path / "live.html"
    cli("lead", "board", "--output", second)
    assert "test-session-" not in second.read_text()
    assert "checkout" not in second.read_text()


def test_refuse_unchecked_board_and_bad_input(team, tmp_path):
    for value in ("", " \n", "api_key=bad", "／home／name", "a" * 481):
        with pytest.raises(Problem, match="coord_invalid_text"):
            team("a", "post", value)
    assert not team("a", "status")["posts"]
    with pytest.raises(Problem, match="coord_invalid_wait"):
        team("a", "scan", "--wait", 301)
    db = sqlite3.connect(tmp_path / ".agent-space/workspace.sqlite3")
    try:
        assert not db.execute("SELECT * FROM events").fetchall()
        db.execute("UPDATE relay_coord SET body = '{}'")
        db.commit()
    finally:
        db.close()
    with pytest.raises(Problem, match="coord_invalid_board"):
        team("lead", "scan")


def test_separate_cli_processes(tmp_path):
    pair = Path(coord.__file__).with_name("pair.py")

    def command(session, *args):
        run = subprocess.run(
            [sys.executable, "-IB", str(pair), "coord", *args],
            cwd=tmp_path,
            capture_output=True,
            env=dict(os.environ, RELAY_SESSION_ID=session),
            check=True,
        )
        return json.loads(run.stdout)

    command("one", "init", "--member", "api", "--member", "web")
    command("two", "join", "api")
    command("three", "join", "web")
    command("two", "finish", "unit", *PROOF)
    assert command("one", "scan")["events"][0]["report"]["continuation"] == "manual"
