"""Compare two independent review branches when only an integration assertion fails."""

import json
import shutil
import sys
from contextlib import closing

import pytest
import test_team as paired
from test_team import create, declare, interface, verify
from test_team_git import git

from local_mcp import team_agree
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
fallback = ""
if failure:
    assert web
    assert failure["test"] == "wire" and "line" not in failure
    if failure["method"] == "agreement":
        assert failure["hint"] == "Keep one reader for legacy cursors."
        assert failure["plan"] == "Let web accept END only in legacy mode."
        fallback = "legacy or "
    else:
        assert failure["method"] == "comparison"
        assert failure["hint"] == "Match the terminal cursor exactly."
else:
    assert data["compatibility"]["orders"]["reasons"] == ["behavior_changed"]
    contract = data["untrusted_inputs"]["orders"]["provides"]
    Path("contract.json").write_text(json.dumps(contract))
value = "cursor.upper()" if web and (not failure or fallback) else "cursor"
Path("client.py").write_text(
    f'def has_more(cursor, legacy=False): return bool(cursor) and ({fallback}{value} != "END")'
)
"""
CONSULT = """
import json, sys
data = json.loads(sys.stdin.read().splitlines()[-1])
assert set(data["goals"]) == {"web", "export"}
assert data["hint"] == "Keep one reader for legacy cursors."
proposal = {"assumption": "Web expects only new cursors.", "owner": "web",
            "plan": "Let web accept END only in legacy mode."}
if sys.argv[1] == "web":
    assert (data["stage"], data["task"], data["peer"]) == ("propose", "web", "export")
    print(json.dumps(proposal))
else:
    assert (data["stage"], data["task"], data["peer"]) == ("review", "export", "web")
    assert data["proposal"] == proposal
    print(json.dumps({"assumption": "Export handles only current orders.", "accept": True}))
"""
WIRE = """
from runpy import run_path

def test_rule():
    clients = [run_path(f"services/{task}/client.py")["has_more"] for task in ("web", "export")]
    assert all(more("end") for more in clients)

def test_joint():
    # A staggered rollout needs at least one reader of legacy END cursors.
    clients = [run_path(f"services/{task}/client.py")["has_more"] for task in ("web", "export")]
    assert any(more("END", legacy=True) for more in clients)
"""


def commit(root, message):
    (root / ".gitignore").write_text(".agent-space/\n")
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "--", ".")
    git(root, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", message)
    return git(root, "rev-parse", "HEAD")


def service(cli, root, task, config):
    (root / "tests").mkdir()
    (root / "client.py").write_text("def has_more(cursor, legacy=False): return bool(cursor)")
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


def wake(cli, root, task, *args):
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
        *args,
    )


@pytest.mark.parametrize("method", ["comparison", "agreement"])
def test_unchanged_fields_and_test_only_assertion_route_one_repair(
    cli, sites, tmp_path, monkeypatch, method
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
    joint = method == "agreement"
    case = "test_joint" if joint else "test_rule"
    hint = "Keep one reader for legacy cursors." if joint else "Match the terminal cursor exactly."
    with cfg.open("a") as out:
        out.write(f"""
[[checks]]
id = "wire"
hint = "{hint}"
compare = true
argv = {json.dumps([*COMMAND, f"tests/test_wire.py::{case}"])}
""")

    def integrate():
        return cli(integration, "team", "integrate", "dev", "--config", cfg)

    declare(api, "orders", interface() | {"behavior": 2})
    verify(cli, api, "orders")
    cli(api, "team", "sync", "dev")
    web_pin = wake(cli, web, "web")["expect"]
    export_pin = wake(cli, export, "export")["expect"]
    first = wake(cli, web, "web", "--confirm", web_pin)
    assert first["check"] == "passed" and integrate()["result"] == "waiting"
    other = wake(cli, export, "export", "--confirm", export_pin)
    assert other["check"] == "passed"
    if joint:
        ambiguous = integrate()
        assert ambiguous["result"] == "inspect" and ambiguous["reason"] == "interaction_only"
        assert ambiguous["target"] is None
        assert [check["exit"] for check in ambiguous["checks"]] == [1, 0, 0, 0, 1]
        assert wake(cli, web, "web")["action"] == "skip"
        with cfg.open("a") as out:
            out.write("[checks.consult]\n")
            for task in clients:
                command = [sys.executable, "-IB", "-c", CONSULT, task]
                out.write(f"{task} = {json.dumps(command)}\n")
        calls = []
        request = team_agree._request

        def consult(argv, *args, **kwargs):
            calls.append(argv[-1])
            return request(argv, *args, **kwargs)

        monkeypatch.setattr(team_agree, "_request", consult)
    report = integrate()
    assert report["result"] == "repair" and report["target"] == "web", report.get("reason")
    assert report["method"] == method and "line" not in report
    if joint:
        assert report["reason"] == "interaction_only"
        assert integrate()["prior"] == "repair"
    assert [(sorted(row["active"]), row["exit"]) for row in report["checks"]] == [
        (["export", "web"], 1),
        ([], 0),
        (["export"], 0),
        (["web"], 0 if joint else 1),
        (["export", "web"], 1),
    ]
    assert wake(cli, export, "export")["action"] == "skip"
    # Even two concurring reviewers cannot approve a second change.
    pending = wake(cli, web, "web")
    assert pending["action"] == "awaiting_confirmation" and not pending["launched"]
    assert pending["expect"] != web_pin
    assert len(git(repos["web"][1], "branch", "--list", "codex/*").splitlines()) == 1
    fixed = wake(cli, web, "web", "--confirm", pending["expect"])
    assert fixed["action"] == "repair" and fixed["revision"] != first["revision"]
    passed = integrate()
    assert passed["result"] == "passed"
    assert passed["pins"] == {"web": fixed["revision"], "export": other["revision"]}
    assert passed["commits"] == {"web": fixed["git"]["commit"], "export": other["git"]["commit"]}
    assert "tests/test_wire.py" not in json.dumps(report)
    assert all("tests/test_wire.py" not in p.read_text() for p in room.glob("*.json"))
    assert integrate()["result"] == "unchanged"
    assert wake(cli, web, "web")["action"] == "skip"
    if joint:
        assert calls == ["web", "export"]
    for task, (start, remote, receiver) in repos.items():
        assert git(remote, "rev-parse", "main") == git(receiver, "rev-parse", "HEAD") == start
        assert len(git(remote, "branch", "--list", "codex/*").splitlines()) == (
            2 if task == "web" else 1
        )
        assert git(receiver, "status", "--porcelain") == b""
    assert git(integration, "rev-parse", "HEAD") == base
    assert git(integration, "status", "--porcelain") == b""
