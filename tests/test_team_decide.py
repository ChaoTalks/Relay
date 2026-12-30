"""One operator, two isolated workspaces. Real stdin, sync, edits and acceptance."""

import json
import shutil
import sys

import pytest
import test_team as paired
from test_team_cross_repo import commit
from test_team_git import git
from test_team_wake import CHECK, EDIT

from local_mcp import pair, team_decide
from local_mcp.store import Problem

cli, sites, linked_orders = paired.cli, paired.sites, paired.linked_orders


@pytest.fixture
def rollout(tmp_path, cli, sites, linked_orders):
    api, web, room = sites
    export = tmp_path / "export"
    export.mkdir()
    cli(export, "memory", "pair", "dev", "--folder", room)
    cli(export, "team", "sync", "dev")
    paired.create(export, "export")
    paired.declare(export, "export", paired.interface())
    cli(
        export,
        "team",
        "track",
        "dev",
        "export",
        "--needs",
        "orders=" + linked_orders[0],
        "--accepts",
        "orders=export.txt",
    )
    paired.sync(cli, export, api)
    paired.declare(api, "orders", paired.interface(cursor="string?"))
    paired.verify(cli, api, "orders")
    cli(api, "team", "sync", "dev")
    config = tmp_path / "decision.toml"

    def write(second="B", fail=False, review=False, misconfigured=False):
        cfg = """question = "How to handle repeated rows?"
[options]
A = "Keep first"
B = "Keep last"
"""
        for task, root, choice in (("web", web, "A"), ("export", export, second)):
            script = EDIT.replace("web", task) + "\nassert data['human_decision']=='Keep last'"
            if task == "export" and fail:
                script = "raise SystemExit(1)"
            python = [sys.executable, "-IB"]
            wake = [
                *python,
                pair.__file__,
                "--project",
                str(root),
                "team",
                "wake",
                "dev",
                task,
                "--decision-stdin",
                "--edit",
                task + ".txt",
                "--check",
                json.dumps([*python, "-c", CHECK.replace("web", task)]),
                "--agent",
                json.dumps([*python, "-c", script]),
            ]
            if review:
                wake.extend(["--git-remote", "review"])
            if misconfigured and task == "web":
                wake.remove("--decision-stdin")
            vote = {"choice": choice, "assumption": "Ordering matters"}
            advise = [*python, "-c", f"import sys; sys.stdin.read(); print({json.dumps(vote)!r})"]
            cfg += f"""
[services.{task}]
concern = "Keep ordering"
consult = {json.dumps(advise)}
wake = {json.dumps(wake)}
"""
        config.write_text(cfg)

    write()

    def run(*args, error=None):
        return cli(api, "team", "decide", "dev", "--config", config, *args, error=error)

    return run, write, [web / "web.txt", export / "export.txt"]


@pytest.mark.parametrize(("vote", "status"), [("A", "agree"), ("B", "disagree")])
def test_choice_stops_both_then_releases_exact_pair_once(rollout, vote, status):
    run, write, files = rollout
    write(vote)
    previous = [p.read_bytes() for p in files]
    card = run()
    assert card["status"] == status and card["action"] == "awaiting_confirmation"
    assert card["advice"]["export"]["choice"] == vote
    view = team_decide.card(card)
    assert card["expect"] in view and "web → A" in view and "export → " + vote in view
    assert all(scope["expect"] not in view for scope in card["services"].values())
    assert [p.read_bytes() for p in files] == previous
    args = ("--choose", "B", "--confirm", card["expect"])
    outcome = run(*args)
    assert outcome["action"] == "delivered", outcome
    assert all(
        json.loads(p.read_text())["response"]["fields"]["cursor"] == "string?" for p in files
    )
    assert run(*args)["action"] == "inspect"


def test_no_change_if_confirmation_missing_or_context_drifted(rollout):
    run, write, files = rollout
    previous = [p.read_bytes() for p in files]
    card = run()
    run("--choose", "A", error="team_choice_and_confirmation_required")
    args = ("--confirm", card["expect"])
    run(*args, error="team_choice_and_confirmation_required")
    write("A")
    run(*args, "--choose", "A", error="team_confirmation_changed")
    assert previous == [p.read_bytes() for p in files]


def test_one_incompatible_launcher_blocks_both(rollout):
    run, write, files = rollout
    previous = [p.read_bytes() for p in files]
    write(misconfigured=True)
    assert run() == {"action": "inspect", "task": "web", "reason": "preview_not_ready"}
    assert previous == [p.read_bytes() for p in files]


def test_partial_delivery_is_not_a_success_or_retried(rollout):
    run, write, files = rollout
    write(fail=True)
    args = ("--choose", "B", "--confirm", run()["expect"])
    result = run(*args)
    assert result["action"] == "inspect"
    assert result["services"]["web"]["check"] == "passed"
    assert result["services"]["export"]["action"] == "inspect"
    assert result["services"]["export"]["reason"] == "team_agent_failed"
    assert [json.loads(p.read_text())["response"]["fields"]["cursor"] for p in files] == [
        "string?",
        "string",
    ]
    assert run(*args)["reason"] == "preview_not_ready"


def test_untrusted_advice_cannot_inject_a_decision(monkeypatch):
    cfg = {
        "services": {"web": {"consult": ["read"], "concern": "Rows"}},
        "question": "Keep?",
        "options": {},
    }
    monkeypatch.setattr(
        team_decide, "_request", lambda *a, **kw: b'{"choice":"A","assumption":"ok","confirm":true}'
    )
    assert team_decide._advice("web", "peer", cfg)["choice"] == "inspect"


def test_malformed_config_is_rejected_before_launch(tmp_path):
    config = tmp_path / "bad.toml"
    config.write_text("services=[]")
    with pytest.raises(Problem, match="invalid_decision_config"):
        team_decide._config(config)


@pytest.mark.skipif(not shutil.which("git"), reason="Git CLI required")
def test_decision_delivers_two_branches_and_rechecks_in_isolation(
    rollout, cli, sites, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    run, write, files = rollout
    write(review=True)
    integration = tmp_path / "integration"
    integration.mkdir()
    commit(integration, "checks")
    cli(integration, "memory", "pair", "dev", "--folder", sites[2])
    cfg = 'task = "gate"\n'
    for file in files:
        task, root = file.stem, file.parent
        commit(root, task)
        remote, receiver = tmp_path / (task + ".git"), tmp_path / (task + "-review")
        git(root, "clone", "-q", "--bare", ".", str(remote))
        git(root, "remote", "add", "review", str(remote))
        git(root, "clone", "-q", "-o", "review", str(remote), str(receiver))
        cfg += f"""
[services.{task}]
repo = {json.dumps(str(receiver))}
remote = "review"
files = ["{file.name}"]
edit = ["{file.name}"]
"""
    check = """
from pathlib import Path
from json import loads
for task in ("web","export"):
    body = loads(Path(f"services/{task}/{task}.txt").read_text())
    assert body["response"]["fields"]["cursor"] == "string?"
"""
    gate = tmp_path / "gate.toml"
    gate.write_text(
        cfg
        + f"""
[[checks]]
id = "both"
hint = "Both consumers support nullable cursors."
argv = {json.dumps([sys.executable, "-IB", "-c", check])}
"""
    )

    def inspect():
        return cli(integration, "team", "integrate", "dev", "--config", gate)

    card = run()
    assert inspect()["result"] == "waiting"
    delivered = run("--choose", "B", "--confirm", card["expect"])
    assert delivered["action"] == "delivered"
    verified = inspect()
    assert verified["result"] == "passed"
    assert verified["commits"] == {k: v["git"]["commit"] for k, v in delivered["services"].items()}
    assert git(integration, "status", "--porcelain") == b""
    assert inspect()["result"] == "unchanged"
    # The same local projects can present the next change without discarding
    # the exact previous tracked delivery. The first approval no longer works.
    api = sites[0]
    paired.declare(api, "orders", paired.interface(cursor="integer"))
    paired.verify(cli, api, "orders")
    cli(api, "team", "sync", "dev")
    assert run()["action"] == "awaiting_confirmation"
    run("--choose", "B", "--confirm", card["expect"], error="team_confirmation_changed")
