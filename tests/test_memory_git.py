"""Real Git exchanges between isolated projects, without SSH or a hosted repository."""

import io
import json
import shutil
import sys
from types import SimpleNamespace

import pytest
import test_team as paired
from test_team_git import git

from local_mcp import memory_git, memory_pair, memory_service, memory_sync
from local_mcp.store import Problem

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="Git CLI required")
cli = paired.cli


@pytest.fixture
def sites(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    a, b, room = (tmp_path / name for name in ("laptop", "station", "shared room.git"))
    a.mkdir()
    b.mkdir()
    git(tmp_path, "init", "--bare", "-q", str(room))
    return a, b, room


def test_git_pairing_keeps_automatic_handoffs_local_until_authorized(cli, sites):
    a, b, room = sites
    pair = ("memory", "pair", "relay-current", "--git", room)
    sync = ("memory", "sync", "relay-current", "--paired")
    paired.create(a, "start", "Order limit verified")
    cli(a, "auto", "on")
    first = cli(a, "auto", "save", "--task", "start", "--expect", "new")["revision"]
    profile = cli(a, *pair, "--init")
    assert profile["transport"] == "git"
    cli(a, *sync, error="memory_automatic_local_only")
    assert b"Order limit verified" not in git(room, "log", "--all", "-p")
    cli(a, "auto", "on", "--shared")
    assert cli(a, *sync)["sent"] == 1
    assert cli(b, *pair)["channel"] == profile["channel"]
    assert not cli(b, "memory", "list")["memories"]
    assert cli(b, *sync)["revision"] == first
    cli(b, "auto", "on", "--shared")
    assert cli(b, "auto", "read")["untrusted_brief"]["context"] == "Order limit verified"
    paired.create(b, "reply", "Downstream verified")
    back = cli(b, "auto", "save", "--task", "reply", "--expect", first)["revision"]
    assert cli(b, *sync)["sent"] == 1
    tip = git(room, "rev-parse", "relay-memory")
    assert cli(a, *sync)["revision"] == back
    idle = cli(a, *sync)
    assert idle["sent_bytes"] == idle["received_bytes"] == 0
    assert git(room, "rev-parse", "relay-memory") == tip


def test_git_watch_reconnects_without_repairing(cli, sites, monkeypatch):
    a, b, room = sites
    pair = ("memory", "pair", "progress", "--git", room)
    sync = ("memory", "sync", "progress", "--paired")
    cli(a, *pair, "--init")
    cli(b, *pair)
    offline = room.rename(room.with_name("offline.git"))
    paired.create(a, "draft")
    revision = cli(a, "memory", "save", "progress", "--task", "draft")["revision"]
    now = 0

    def reconnect(delay):
        nonlocal now
        offline.rename(room)
        now += delay

    monkeypatch.setattr(
        memory_sync, "time", SimpleNamespace(monotonic=lambda: now, sleep=reconnect)
    )
    events = cli(a, *sync, "--watch", "1")
    assert [event["status"] for event in events] == ["offline", "current"]
    assert events[-1]["sent"] == 1 and cli(b, *sync)["revision"] == revision


@pytest.mark.parametrize("reason", ["git_required", "git_sync_storage_unavailable"])
@pytest.mark.parametrize("watch", ["0", "1"])
def test_startup_failure_replaces_stale_success_only_for_paired_note(
    cli, sites, monkeypatch, reason, watch
):
    a, _, room = sites
    sync = ("memory", "sync", "progress", "--paired")
    cli(a, "memory", "pair", "progress", "--git", room, "--init")
    paired.create(a, "work")
    revision = cli(a, "memory", "save", "progress", "--task", "work")["revision"]
    assert cli(a, *sync)["revision"] == revision
    before = memory_pair.profile(a, "progress")
    monkeypatch.setattr(memory_service, "manage", lambda *_: {"running": True})
    with monkeypatch.context() as patch:
        if reason == "git_required":
            patch.setenv("PATH", str(a))
        else:

            def no_space(**kwargs):
                raise OSError("private temporary path")

            patch.setattr(memory_git.tempfile, "TemporaryDirectory", no_space)
        cli(a, "team", "sync", "progress", error=reason)
        cli(a, "memory", "sync", "progress", "--git", room, error=reason)
        assert memory_pair.profile(a, "progress") == before
        cli(a, *sync, "--watch", watch, error=reason)
    status = cli(a, "memory", "service", "progress", "status", "--advice")
    report = status["last_sync"]
    assert report["state"] == "blocked" and report["reason"] == reason
    assert status["advice"] == "stop" and report["revision"] is None
    expected = "PATH" if reason == "git_required" else "temporary directory"
    assert expected in status["hint"] and str(room) not in status["hint"]
    assert "hint" not in cli(a, "memory", "service", "progress", "status")
    assert cli(a, *sync)["revision"] == revision
    restored = memory_pair.profile(a, "progress")
    assert restored["state"] == "current" and restored["reason"] is None
    assert "hint" not in cli(a, "memory", "service", "progress", "status", "--advice")


def test_git_conflicting_updates_require_explicit_resolution(cli, sites):
    a, b, room = sites
    sync = ("memory", "sync", "progress", "--git", room)
    paired.create(a, "start", "Initial scope")
    first = cli(a, "memory", "save", "progress", "--task", "start")["revision"]
    assert cli(a, *sync, "--init")["sent"] == 1
    assert cli(b, *sync)["revision"] == first
    for site, task in ((a, "expand"), (b, "defer")):
        paired.create(site, task, task)
        cli(site, "memory", "save", "progress", "--task", task, "--expect", first)
    cli(a, *sync)
    for site in (b, a):
        assert cli(site, *sync, code=1)["status"] == "conflict"
    conflict = cli(a, "memory", "conflicts", "progress")
    tips = {tip["brief"]["context"]: tip["revision"] for tip in conflict["tips"]}
    assert set(tips) == {"expand", "defer"}
    cli(a, "memory", "resolve", "progress", "--expect", conflict["token"], "--take", tips["defer"])
    assert cli(a, *sync)["sent"] == 1
    assert cli(b, *sync)["status"] == "current"
    assert cli(b, "memory", "export", "progress")["brief"]["context"] == "defer"


def test_git_team_sync_only_shares_tracked_tasks(cli, sites):
    a, b, room = sites
    pair = ("memory", "pair", "dev", "--git", room)
    cli(a, *pair, "--init")
    cli(b, *pair)
    paired.create(a, "private", "Never publish this")
    for task in ("orders", "payments"):
        paired.create(a, task, task)
        cli(a, "team", "track", "dev", task)
    assert paired.sync(cli, a, b) == (2, 2)
    assert paired.sync(cli, a, b) == (0, 0)
    for task in ("orders", "payments"):
        assert cli(b, "team", "read", "dev", task)["untrusted"]["context"] == task
    cli(b, "team", "read", "dev", "private", error="team_task_unknown")
    assert not cli(b, "memory", "list")["memories"]
    assert b"Never publish this" not in git(room, "log", "--all", "-p")


@pytest.mark.parametrize(
    "target",
    [
        "http://example.test/room",
        "https://token@example.test/org/room.git",
        "https://host.test/a?token=secret",
        "https://host.test/one/../another",
        "https://host.test/room#main",
        "git@somewhere.test:org/room.git",
        "git@github.com:org/room.git --upload-pack=override",
        "user@github.com:org/room.git",
        "git@github.com:org/../room.git",
        "ext::remote",
        "origin",
        "./room.git",
    ],
)
def test_reject_unsafe_git_addresses(target):
    with pytest.raises(Problem, match="invalid_git_destination"):
        memory_git.destination(SimpleNamespace(git=target))


def test_github_ssh_is_git_only(sites, monkeypatch):
    a, _, _ = sites
    url = "git@github.com:org/room.git"
    opts = SimpleNamespace(git=url, name="review")
    monkeypatch.setenv("GIT_SSH_COMMAND", "untrusted")
    with memory_git.session(a, opts) as repo:
        assert repo.git("remote", "get-url", "room").strip() == url.encode()

        def check(args, *, env, **kwargs):
            assert env["GIT_ALLOW_PROTOCOL"] == "ssh"
            assert "StrictHostKeyChecking=yes" in env["GIT_SSH_COMMAND"]
            assert "ForwardAgent=no" in env["GIT_SSH_COMMAND"]
            assert "BatchMode=yes" in env["GIT_SSH_COMMAND"]
            return SimpleNamespace(stdout=b"")

        monkeypatch.setattr(memory_git.subprocess, "run", check)
        repo.git("ls-remote", "--refs", "room")


def test_https_choice_without_git_login_or_network():
    url = "https://git.example.test:8443/a/context.git"
    assert memory_git.destination(SimpleNamespace(git=url)) == url
    with pytest.raises(Problem, match="invalid_git_options"):
        memory_git.destination(SimpleNamespace(git=url, ssh="worker"))


def test_source_repositories_and_implicit_push_rewrites_are_rejected(cli, sites):
    a, b, room = sites
    pair = ("memory", "pair", "progress", "--git")
    git(b, "init", "-q")
    git(
        b,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.org",
        "commit",
        "-qm",
        "base",
        "--allow-empty",
    )
    cli(a, *pair, b, "--init", error="invalid_git_room")
    git(b, "push", "-q", str(room), "HEAD:refs/heads/main")
    before = git(room, "show-ref")
    cli(a, *pair, room, "--init", error="invalid_git_room")
    assert git(room, "show-ref") == before
    git(a, "config", "--global", "url.https://other.test/push.pushInsteadOf", str(room))
    cli(a, *pair, room, "--init", error="invalid_git_destination")


def test_paired_git_never_follows_replacement_or_publishes_another_name(cli, sites):
    a, b, room = sites
    pair = ("memory", "pair", "progress", "--git", room, "--init")
    cli(a, *pair)
    cli(b, "memory", "pair", "other", "--git", room, error="git_pair_name_mismatch")
    paired.create(a, "work", "Project context")
    cli(a, "memory", "save", "progress", "--task", "work")
    room.rename(room.with_name("old.git"))
    git(b, "init", "--bare", "-q", str(room))
    cli(b, *pair)
    cli(a, "memory", "sync", "progress", "--paired", error="memory_channel_changed")
    assert b"Project context" not in git(room, "log", "--all", "-p")


def test_stale_writer_cannot_overwrite_or_recreate_the_branch(cli, sites):
    a, b, room = sites
    opts = SimpleNamespace(git=str(room), name="progress")
    cli(a, "memory", "pair", "progress", "--git", room, "--init")
    for site, task in ((a, "first"), (b, "second")):
        paired.create(site, task, task)
        cli(site, "memory", "save", "progress", "--task", task)
    with memory_git.open_git(b, opts) as stale:
        cli(a, "memory", "sync", "progress", "--paired")
        tip = git(room, "rev-parse", memory_git.BRANCH)
        with pytest.raises(Problem, match="git_sync_unavailable"):
            memory_sync.sync_once(b, "progress", stale)
        assert git(room, "rev-parse", memory_git.BRANCH) == tip
        assert memory_sync.sync_once(b, "progress", stale.refresh(False))["status"] == "conflict"
    with memory_git.open_git(b, opts) as current:
        git(room, "update-ref", "-d", memory_git.BRANCH)
        with pytest.raises(Problem, match="git_sync_unavailable"):
            current.put("progress", "a" * 64, b"{}\n")
        assert git(room, "for-each-ref") == b""


def test_invalid_remote_tree_blocks_before_publication(cli, sites):
    a, b, room = sites
    cli(a, "memory", "pair", "progress", "--git", room, "--init")
    git(b, "clone", "-q", "-b", "relay-memory", str(room), ".")
    (b / "unexpected").symlink_to(a / ".agent-space")
    git(b, "add", "unexpected")
    git(
        b,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.org",
        "commit",
        "-qm",
        "unexpected",
    )
    git(b, "push", "-q", "origin", "relay-memory")
    cli(a, "memory", "sync", "progress", "--paired", error="invalid_git_room")


def test_git_pair_after_one_shot_sync_never_initializes_an_unrelated_room(cli, sites):
    a, b, room = sites
    paired.create(a, "start")
    cli(a, "memory", "save", "progress", "--task", "start")
    active = cli(a, "memory", "sync", "progress", "--git", room, "--init")
    git(b, "init", "--bare", "-q")
    pair = ("memory", "pair", "progress", "--init", "--git")
    cli(a, *pair, b, error="memory_channel_changed")
    assert git(b, "for-each-ref") == b""
    assert cli(a, *pair, room)["channel"] == active["channel"]


def test_full_wait_returns_a_decision_only_visible_in_next_step(cli, sites, monkeypatch):
    from local_mcp import automatic_handoff

    a, b, room = sites
    note = "relay-current"
    sync = ("memory", "sync", note, "--paired")
    for site, step in ((a, "Check totals"), (b, "Check rounding")):
        cli(site, "memory", "pair", note, "--git", room, *(["--init"] if site == a else []))
        cli(site, "auto", "on", "--shared")
        brief = {"goal": "Review", "context": "Unit tests passed", "next_step": step}
        monkeypatch.setattr(
            sys, "stdin", SimpleNamespace(buffer=io.BytesIO(json.dumps(brief).encode()))
        )
        cli(site, "auto", "save", "--expect", "new")
    cli(a, *sync)
    cli(b, *sync, code=1)
    cli(a, *sync, code=1)
    report = cli(a, "memory", "conflicts", note, "--compare")
    assert report["differences"] == ["next_step"]

    def decide(_):
        cli(a, "memory", "resolve", note, "--expect", report["token"], "--choose", "B")
        cli(a, *sync)
        cli(b, *sync)

    monkeypatch.setattr(
        automatic_handoff, "time", SimpleNamespace(monotonic=lambda: 0, sleep=decide)
    )
    result = cli(b, "auto", "read", "--wait-for-resolution", "5")
    assert result["status"] == "ready"
    assert result["untrusted_brief"]["next_step"] == report["tips"][1]["untrusted"]["next_step"]
    assert "next_step" not in cli(b, "auto", "read", "--facts")["untrusted_brief"]


def test_git_sign_in_hint_for_offline_watcher(cli, sites, monkeypatch):
    a, _, room = sites
    channel = cli(a, "memory", "pair", "progress", "--git", room, "--init")["channel"]
    memory_pair.record(
        a, "progress", channel, {"status": "offline", "reason": "git_https_auth_required"}
    )
    monkeypatch.setattr(memory_service, "manage", lambda *_: {"running": True})
    status = cli(a, "memory", "service", "progress", "status", "--advice")
    assert "HTTPS" in status["hint"] and str(room) not in status["hint"]


def test_one_review_resumes_both_readers_without_leaking_other_fields(cli, sites, monkeypatch):
    from local_mcp import automatic_handoff

    a, b, room = sites
    note = "relay-current"
    pair = ("memory", "pair", note, "--git", room)
    sync = ("memory", "sync", note, "--paired")
    read = ("auto", "read", "--facts", "--compact")
    preview = ("memory", "conflicts", note)
    resolve = ("memory", "resolve", note, "--expect")
    cli(a, *pair, "--init")
    cli(b, *pair)
    for site in (a, b):
        cli(site, "auto", "on", "--shared")
    paired.create(a, "draft", "Shared starting point")
    pin = cli(a, "auto", "save", "--task", "draft", "--expect", "new")["revision"]
    cli(a, *sync)
    cli(b, *sync)
    # Same goal, different conclusions, two offline saves.
    for site, text in ((a, "Keep the receipt"), (b, "Omit the receipt")):
        if site == b:
            paired.create(b, "draft", text)
        else:
            paired.update(a, "draft", text)
        cli(site, "auto", "save", "--task", "draft", "--expect", pin)
    cli(a, *sync)
    for site in (b, a):
        assert cli(site, *sync, code=1)["status"] == "conflict"
        assert cli(site, *read) == {"status": "conflict"}
        assert all(set(t) == {"revision"} for t in cli(site, *preview, "--compact")["tips"])
    report = cli(a, *preview, "--compare")
    assert report == cli(b, *preview, "--compare")
    assert "context" in report["differences"] and "goal" not in report["differences"]
    assert [t["choice"] for t in report["tips"]] == ["A", "B"]
    assert all(set(t["untrusted"]) == set(report["differences"]) for t in report["tips"])
    keep = next(t for t in report["tips"] if t["untrusted"]["context"] == "Keep the receipt")
    choice = ("--choose", keep["choice"])
    cli(a, *resolve, pin, *choice, error="memory_conflict_changed")
    cli(b, *read, "--wait-for-resolution", "-1", error="invalid_resolution_wait")
    cli(b, *read, "--wait-for-resolution", "3601", error="invalid_resolution_wait")
    # A waiting read must release its transaction and never start sync itself.
    now = 0

    def delay(seconds):
        nonlocal now
        now += seconds

    monkeypatch.setattr(
        automatic_handoff, "time", SimpleNamespace(monotonic=lambda: now, sleep=delay)
    )
    assert cli(b, *read, "--wait-for-resolution", "2") == {"status": "conflict"}
    assert now == 2

    def resolve_during_wait(seconds):
        delay(seconds)
        result = cli(a, *resolve, report["token"], *choice)
        assert result["chosen"] == keep["revision"]
        assert cli(a, *sync)["sent"] == 1
        assert cli(b, *sync)["revision"] == result["revision"]

    automatic_handoff.time.sleep = resolve_during_wait
    resumed = cli(b, *read, "--wait-for-resolution", "2")
    assert resumed == cli(a, *read)
    assert resumed["status"] == "ready"
    assert cli(b, "auto", "read")["untrusted_brief"]["context"] == "Keep the receipt"
    cli(b, *resolve, report["token"], *choice, error="memory_conflict_changed")
    assert cli(b, *preview, "--compare")["tips"] == []
    paired.create(b, "followup", "Receipt verified")
    new = cli(b, "auto", "save", "--task", "followup", "--expect", resumed["expect"])
    cli(b, *sync)
    assert cli(a, *sync)["revision"] == new["revision"]


def test_new_project_grant_stops_before_overwriting_existing_progress(cli, sites):
    a, b, room = sites
    note = "relay-current"
    grant = ("auto", "on", "--shared", "--if-empty")
    cli(a, "auto", "on", "--if-empty", error="if_empty_requires_shared")
    cli(a, *grant, error="memory_not_paired")
    cli(a, "memory", "pair", note, "--git", room, "--init")
    assert cli(a, *grant)["shared"]
    assert not cli(a, *grant)["changed"]
    cli(b, "auto", "on")
    paired.create(b, "private", "Keep this local")
    pin = cli(b, "auto", "save", "--task", "private", "--expect", "new")["revision"]
    guide = (b / "AGENTS.md").read_bytes()
    cli(b, "memory", "pair", note, "--git", room)
    cli(b, *grant, error="memory_shared_confirmation_required")
    assert (b / "AGENTS.md").read_bytes() == guide
    assert not cli(b, "auto", "status")["enabled"]
    cli(b, "memory", "sync", note, "--paired", error="memory_automatic_local_only")
    assert b"Keep this local" not in git(room, "log", "--all", "-p")
    assert cli(b, "auto", "on", "--shared")["shared"]
    assert cli(b, "auto", "read")["expect"] == pin


def test_one_approved_brief_reconciles_both_histories_without_an_intermediate_choice(
    cli, sites, monkeypatch
):
    a, b, room = sites
    note = "relay-current"
    sync = ("memory", "sync", note, "--paired")
    preview = ("memory", "conflicts", note, "--compare")
    for s, task in ((a, "new"), (b, "existing")):
        cli(s, "memory", "pair", note, "--git", room, *(["--init"] if s == a else []))
        cli(s, "auto", "on", "--shared", "--if-empty")
        paired.create(s, task, task)
        cli(s, "auto", "save", "--expect", "new", "--task", task)
    cli(a, *sync)
    cli(b, *sync, code=1)
    cli(a, *sync, code=1)
    report = cli(a, *preview)
    resolve = ("memory", "resolve", note, "--reviewed-brief", "--expect")
    brief = {
        "goal": "Onboarding",
        "context": "Confirm existing notes separately",
        "constraints": "Private only",
        "evidence": "Owner reviewed both proposals",
        "next_step": "Check both guides",
    }

    def submit(data, token=report["token"], error=None):
        monkeypatch.setattr(
            sys, "stdin", SimpleNamespace(buffer=io.BytesIO(json.dumps(data).encode()))
        )
        return cli(a, *resolve, token, error=error)

    submit(brief, "0" * 64, error="memory_conflict_changed")
    submit(None, error="invalid_memory")
    submit({"context": "incomplete"}, error="invalid_memory")
    submit(dict(brief, context="/private/key"), error="invalid_memory_field")
    assert cli(a, *preview) == report
    start = git(room, "rev-list", "--count", "relay-memory")
    result = submit(brief)
    assert result["chosen"] is None
    assert cli(a, *sync)["sent"] == 1
    assert int(git(room, "rev-list", "--count", "relay-memory")) == int(start) + 1
    assert cli(b, *sync)["status"] == "current"
    for site in a, b:
        packet = cli(site, "memory", "export", note)
        assert packet["brief"] == brief and packet["revision"] == result["revision"]
        assert set(packet["parents"]) == {tip["revision"] for tip in report["tips"]}
        assert not cli(site, *preview)["tips"]
    submit(brief, error="memory_conflict_changed")
