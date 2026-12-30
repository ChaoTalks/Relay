"""Compare two independent review branches when only an integration assertion fails."""

import json
import shutil
import sys
from contextlib import closing

import pytest
import test_team as paired
from test_team import create, declare, interface, verify
from test_team_git import git

from local_mcp.server import invoke
from local_mcp.store import Board

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="Git CLI required")
cli, sites = paired.cli, paired.sites

FILES = ["client.py", "contract.json", "tests/test_client.py"]
COMMAND = [
    sys.executable,
    "-IB",
    "-m",
    "pytest",
    "-v",
    "--tb=line",
    "--color=no",
    "-p",
    "no:cacheprovider",
]
# Both services learn that END terminates pagination. The local suites miss
# the case where a valid lowercase cursor happens to spell the same word.
UNIT = """
from runpy import run_path

def test_stop():
    more = run_path("client.py")["has_more"]
    assert not more("") and not more("END") and more("abc")
"""
AGENT = """
import json, sys
from pathlib import Path
data = json.loads(sys.stdin.read().splitlines()[-1])
web = data["task"] == "web"
failure = data.get("integration_failure")
if failure:
    assert web
    assert failure["method"] == "comparison" and "line" not in failure
    assert failure["test"] == "wire" and failure["hint"] == "Match the terminal cursor exactly."
else:
    assert data["compatibility"]["orders"]["reasons"] == ["behavior_changed"]
    contract = data["untrusted_inputs"]["orders"]["provides"]
    Path("contract.json").write_text(json.dumps(contract))
value = "cursor.upper()" if web and not failure else "cursor"
Path("client.py").write_text(f'def has_more(cursor): return bool(cursor) and {value} != "END"')
"""
WIRE = """
from runpy import run_path

def test_rule():
    clients = [run_path(f"services/{task}/client.py")["has_more"] for task in ("web", "export")]
    assert all(more("end") for more in clients)

def test_joint():
    # A staggered rollout needs at least one reader of legacy END cursors.
    clients = [run_path(f"services/{task}/client.py")["has_more"] for task in ("web", "export")]
    assert any(more("END") for more in clients)
"""


def commit(root, message):
    (root / ".gitignore").write_text(".agent-space/\n")
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "--", ".")
    git(root, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", message)
    return git(root, "rev-parse", "HEAD")


def service(cli, root, task, config):
    (root / "tests").mkdir()
    (root / "client.py").write_text("def has_more(cursor): return bool(cursor)")
    (root / "contract.json").write_text(json.dumps(interface() | {"behavior": 1}))
    (root / FILES[-1]).write_text(UNIT)
    base = commit(root, task)
    remote = root.parent / f"{task}.git"
    receiver = root.parent / f"{task} reviewer"
    git(root, "clone", "-q", "--bare", ".", str(remote))
    git(root, "remote", "add", "review", str(remote))
    git(root, "clone", "-q", "-o", "review", str(remote), str(receiver))
    with closing(Board(root, "author")) as board:
        invoke(
            board,
            "work_create",
            {
                "task": task,
                "goal": "Read pages",
                "context": "Follow the terminal cursor rule",
                "next_step": "Verify pagination",
                "files": FILES,
            },
        )
    cli(root, "team", "sync", "dev")
    binding = cli(root, "team", "discover", "dev", task, "--apply")
    assert binding["applied"] and binding["compatibility"] == {"orders": "compatible"}
    with config.open("a") as out:
        out.write(f"""
[services.{task}]
repo = {json.dumps(str(receiver))}
remote = "review"
files = {json.dumps(FILES)}
edit = {json.dumps(FILES[:2])}
""")
    return base, remote, receiver


def wake(cli, root, task):
    return cli(
        root,
        "team",
        "wake",
        "dev",
        task,
        "--git-remote",
        "review",
        "--repair-from",
        "gate",
        "--edit",
        FILES[0],
        "--edit",
        FILES[1],
        "--agent",
        json.dumps([sys.executable, "-IB", "-c", AGENT]),
        "--check",
        json.dumps([*COMMAND, FILES[-1]]),
    )


def test_unchanged_fields_and_test_only_assertion_identify_one_repo(
    cli, sites, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    api, web, room = sites
    create(api, "orders")
    declare(api, "orders", interface() | {"behavior": 1})
    verify(cli, api, "orders")
    cli(api, "team", "track", "dev", "orders", "--provides", "orders.txt")
    cli(api, "team", "sync", "dev")
    integration, export = tmp_path / "integration", tmp_path / "export"
    for root in (integration, export):
        root.mkdir()
        cli(root, "memory", "pair", "dev", "--folder", room)
    (integration / "tests").mkdir()
    (integration / "tests/test_wire.py").write_text(WIRE)
    base = commit(integration, "integration")
    cfg = tmp_path / "gate.toml"
    cfg.write_text('task = "gate"\n')
    clients = {"web": web, "export": export}
    repos = {name: service(cli, root, name, cfg) for name, root in clients.items()}
    assert len({base, repos["web"][0], repos["export"][0]}) == 3
    with cfg.open("a") as out:
        out.write(f"""
[[checks]]
id = "wire"
hint = "Match the terminal cursor exactly."
compare = true
argv = {json.dumps([*COMMAND, "tests/test_wire.py::test_rule"])}
""")

    def integrate():
        return cli(integration, "team", "integrate", "dev", "--config", cfg)

    declare(api, "orders", interface() | {"behavior": 2})
    verify(cli, api, "orders")
    cli(api, "team", "sync", "dev")
    first = wake(cli, web, "web")
    assert first["check"] == "passed" and integrate()["result"] == "waiting"
    other = wake(cli, export, "export")
    assert other["check"] == "passed"
    joint = tmp_path / "staggered.toml"
    joint.write_text(
        cfg.read_text().replace('"gate"', '"joint"').replace("::test_rule", "::test_joint")
    )
    ambiguous = cli(integration, "team", "integrate", "dev", "--config", joint)
    assert ambiguous["result"] == "inspect" and ambiguous["reason"] == "interaction_only"
    assert ambiguous["target"] is None
    assert [check["exit"] for check in ambiguous["checks"]] == [1, 0, 0, 0, 1]
    report = integrate()
    assert report["result"] == "repair" and report["target"] == "web", report.get("reason")
    assert report["method"] == "comparison" and "line" not in report
    assert [(sorted(row["active"]), row["exit"]) for row in report["checks"]] == [
        (["export", "web"], 1),
        ([], 0),
        (["export"], 0),
        (["web"], 1),
        (["export", "web"], 1),
    ]
    assert not wake(cli, export, "export")["launched"]
    fixed = wake(cli, web, "web")
    assert fixed["action"] == "repair" and fixed["revision"] != first["revision"]
    passed = integrate()
    assert passed["result"] == "passed"
    assert passed["pins"] == {"web": fixed["revision"], "export": other["revision"]}
    assert passed["commits"] == {"web": fixed["git"]["commit"], "export": other["git"]["commit"]}
    assert "tests/test_wire.py" not in json.dumps(report)
    assert all("tests/test_wire.py" not in p.read_text() for p in room.glob("*.json"))
    assert integrate()["result"] == "unchanged"
    assert not wake(cli, web, "web")["launched"]
    for task, (start, remote, receiver) in repos.items():
        assert git(remote, "rev-parse", "main") == git(receiver, "rev-parse", "HEAD") == start
        assert len(git(remote, "branch", "--list", "codex/*").splitlines()) == (
            2 if task == "web" else 1
        )
        assert git(receiver, "status", "--porcelain") == b""
    assert git(integration, "rev-parse", "HEAD") == base
    assert git(integration, "status", "--porcelain") == b""
