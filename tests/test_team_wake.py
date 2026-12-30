"""The production wake CLI with two paired folders, local child processes and bare Git."""

import json
import shutil
import sys
from contextlib import closing

import pytest
import test_team as paired
from test_team import declare, interface, sync, verify
from test_team_git import git

from local_mcp import verification
from local_mcp.server import invoke
from local_mcp.store import Board

cli, sites, linked_orders = paired.cli, paired.sites, paired.linked_orders

EDIT = """
import sys, json
from pathlib import Path
prompt = sys.stdin.read()
data = json.loads(prompt.splitlines()[-1])
assert data['task'] == 'web' and data['editable'] == ['web.txt']
assert data['compatibility']['orders']['status'] == 'breaking'
source = data['untrusted_inputs']['orders']['provides']
Path('web.txt').write_text(json.dumps(source))
"""
CHECK = """
import json
from pathlib import Path
assert json.loads(Path('web.txt').read_text())['response']['fields']['cursor'] == 'string?'
"""
FAIL = "raise SystemExit(1)"


def wake(cli, root, *args, agent=EDIT, check=CHECK, error=None):
    def argv(script):
        return json.dumps([sys.executable, "-IB", "-c", script])

    return cli(
        root,
        "team",
        "wake",
        "dev",
        "web",
        "--edit",
        "web.txt",
        "--agent",
        argv(agent),
        "--check",
        argv(check),
        *args,
        error=error,
    )


def approved_wake(cli, root, *args, error=None, **options):
    preview = wake(cli, root, *args, **options)
    assert preview["action"] == "awaiting_confirmation" and not preview["launched"]
    return wake(cli, root, *args, "--confirm", preview["expect"], error=error, **options)


@pytest.fixture
def changed(cli, sites, linked_orders):
    api, client, _ = sites
    declare(api, "orders", interface(cursor="string?"))
    verify(cli, api, "orders")
    cli(api, "team", "sync", "dev")
    return api, client


def test_wake_requires_confirmation_of_the_same_command_and_upstream(cli, changed):
    api, client = changed
    original = (client / "web.txt").read_bytes()
    version = cli(client, "read", "web")["version"]
    preview = wake(cli, client)
    assert preview["action"] == "awaiting_confirmation" and not preview["launched"]
    pin = preview["expect"]
    assert len(pin) == 64 and pin == wake(cli, client)["expect"]

    def stale(digest, **options):
        wake(
            cli,
            client,
            "--confirm",
            digest,
            error="team_confirmation_changed",
            **options,
        )

    stale("0" * 64)
    stale(pin, agent=FAIL)
    stale(pin, check=FAIL)
    declare(api, "orders", interface(cursor="string?", total="integer"))
    verify(cli, api, "orders")
    cli(api, "team", "sync", "dev")
    stale(pin)
    assert cli(client, "read", "web")["version"] == version
    assert (client / "web.txt").read_bytes() == original


@pytest.mark.skipif(not shutil.which("git"), reason="Git CLI required")
@pytest.mark.parametrize("reject", [False, True])
def test_wake_delivers_before_reporting_done(cli, changed, sites, tmp_path, monkeypatch, reject):
    api, client = changed
    monkeypatch.setenv("HOME", str(tmp_path))
    peer = tmp_path / "review.git"
    git(client, "init", "-q", "-b", "main")
    (client / ".gitignore").write_text(".agent-space/\n")
    git(client, "add", "--", "web.txt", "release.txt", ".gitignore")
    git(
        client, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "base"
    )
    git(client, "clone", "-q", "--bare", ".", str(peer))
    git(client, "remote", "add", "review", str(peer))
    if reject:
        git(peer, "config", "receive.hideRefs", "refs/heads/codex/")
        approved_wake(cli, client, "--git-remote", "review", error="git_push_failed")
        sync(cli, client, api)
        assert cli(api, "team", "read", "dev", "web")["phase"] == "blocked"
        assert git(peer, "branch", "--list", "codex/*") == b""
        return

    result = approved_wake(cli, client, "--git-remote", "review")
    assert result["launched"] and result["sync"] == "current"
    cli(api, "team", "sync", "dev")
    received = cli(api, "team", "read", "dev", "web", "--expect", result["revision"])
    assert received["phase"] == "reported_done"
    assert received["untrusted"]["check"]["input_digest"] == result["input_digest"]
    branch = "codex/relay-" + received["revision"]
    assert result["git"]["branch"] == branch
    assert git(peer, "rev-parse", branch).decode().strip() == result["git"]["commit"]
    assert git(peer, "show", branch + ":web.txt") == (client / "web.txt").read_bytes()
    assert git(client, "rev-parse", "HEAD") == git(peer, "rev-parse", "main")
    assert wake(cli, client, "--git-remote", "review", agent=FAIL)["action"] == "skip"
    reviewer = tmp_path / "reviewer"
    git(client, "clone", "-q", "--single-branch", str(peer), str(reviewer))
    cli(reviewer, "memory", "pair", "dev", "--folder", sites[2])
    command = ("team", "receive", "dev", "web", "--git-remote", "origin", "--expect")
    cli(reviewer, *command, "b" * 64, "--files", "web.txt", error="team_revision_changed")
    imported = cli(reviewer, *command, result["revision"], "--files", "web.txt")
    assert imported["git"] == result["git"]
    assert imported["input_digest"] == result["input_digest"]
    assert git(reviewer, "rev-parse", "HEAD") == git(peer, "rev-parse", "main")
    assert git(reviewer, "status", "--porcelain") == b""


def test_swapped_acceptance_command_cannot_complete(cli, changed, monkeypatch):
    api, client = changed
    run = verification.run_check

    def replace(board, task, command, **kwargs):
        result = run(board, task, command, **kwargs)
        run(board, task, [sys.executable, "-IB", "-c", "pass"])
        return result

    monkeypatch.setattr(verification, "run_check", replace)
    approved_wake(cli, client, error="team_check_changed")
    sync(cli, client, api)
    assert cli(api, "team", "read", "dev", "web")["phase"] == "blocked"


@pytest.mark.parametrize(
    ("shape", "action"),
    [(interface(total="integer"), "skip"), (interface(semantics="v2"), "inspect_contract")],
)
def test_compatible_or_uncertain_input_never_launches(cli, sites, linked_orders, shape, action):
    api, client, _ = sites
    declare(api, "orders", shape)
    verify(cli, api, "orders")
    cli(api, "team", "sync", "dev")
    result = wake(cli, client, agent=FAIL, check=FAIL)
    assert not result["launched"] and result["action"] == action


def test_explicit_retry_uses_new_local_proof(cli, changed):
    _, client = changed
    agent = EDIT + "\nif 'acceptance check failed' not in prompt: Path('web.txt').write_text('{}')"
    result = approved_wake(cli, client, "--attempts", "2", agent=agent)
    assert [a["status"] for a in result["attempts"]] == ["failed", "passed"]
    assert result["phase"] == "reported_done" and "git" not in result


def test_new_upstream_after_a_passing_check_invalidates_delivery(cli, changed, monkeypatch):
    api, client = changed
    check = verification.run_check

    def change_before_delivery(board, task, command, **opts):
        receipt = check(board, task, command, **opts)
        assert receipt["status"] == "passed"
        declare(api, "orders", interface(semantics="v2"))
        cli(api, "team", "sync", "dev")
        return receipt

    monkeypatch.setattr(verification, "run_check", change_before_delivery)
    approved_wake(cli, client, error="team_dependency_changed")
    sync(cli, client, api)
    reported = cli(api, "team", "read", "dev", "web")
    assert reported["phase"] == "needs_rebase" and "untrusted" not in reported


@pytest.mark.parametrize(
    ("agent", "check", "error"),
    [
        (FAIL, CHECK, "team_agent_failed"),
        ("import time; time.sleep(10)", CHECK, "team_wake_timeout"),
        (EDIT, FAIL, "team_check_failed"),
        (EDIT, CHECK + "\nPath('web.txt').write_text('changed')", "team_inputs_changed"),
    ],
)
def test_failed_run_withholds_result_and_does_not_relaunch(cli, changed, agent, check, error):
    api, client = changed
    approved_wake(cli, client, "--timeout", "1", agent=agent, check=check, error=error)
    assert cli(client, "read", "web")["state"] == "open"
    assert wake(cli, client, agent=FAIL)["action"] == "inspect"
    sync(cli, client, api)
    assert cli(api, "team", "read", "dev", "web")["phase"] == "blocked"


def test_registered_check_file_outside_edit_scope(cli, changed):
    _, client = changed
    (client / "checks.txt").write_text("original")
    with closing(Board(client, "owner")) as board:
        version = board._get("web")["version"]
        invoke(board, "work_claim", {"task": "web", "version": version})
        invoke(
            board,
            "work_update",
            {
                "task": "web",
                "version": version + 1,
                "state": "open",
                "next_step": "Review",
                "context": "Registered checks",
                "files": ["web.txt", "checks.txt"],
            },
        )
    agent = EDIT + "\nPath('checks.txt').write_text('changed')"
    pin = wake(cli, client, agent=agent, check=FAIL)["expect"]
    wake(
        cli,
        client,
        "--edit",
        "checks.txt",
        "--confirm",
        pin,
        agent=agent,
        check=FAIL,
        error="team_confirmation_changed",
    )
    approved_wake(cli, client, agent=agent, check=FAIL, error="invalid_wake_edits")
