"""Local integration round trips use real CLI calls, paired folders and a bare Git remote."""

import json
import shutil
import sys

import pytest
import test_team_wake as paired
from test_team_git import git
from test_team_wake import approved_wake, wake

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="Git CLI required")
cli, sites, linked_orders = paired.cli, paired.sites, paired.linked_orders
changed = paired.changed

# The client understands nullable fields. A line-oriented reader also needs
# a terminator, which is invisible to the client's JSON and schema checks.
AGENT = """
import json, sys
from pathlib import Path
prompt = sys.stdin.read()
data = json.loads(prompt.splitlines()[-1])
assert data['task'] == 'web' and data['editable'] == ['web.txt']
assert 'local diagnostic' not in prompt
file = Path('web.txt')
if 'integration_failure' in data:
    assert data['integration_failure'] == {
        'test': 'wire', 'line': 5, 'hint': 'Recheck text convention.'
    }
    assert json.loads(file.read_text())['response']['fields']['cursor'] == 'string?'
    file.write_text(file.read_text() + '\\n')
else:
    source = data['untrusted_inputs']['orders']['provides']
    file.write_text(json.dumps(source))
"""
WIRE = """
import json
from pathlib import Path
text = Path('web.txt').read_text()
if json.loads(text)['response']['fields']['cursor'] == 'string?' and not text.endswith('\\n'):
    print('web.txt:5: ValueError: local diagnostic')
    raise SystemExit(1)
"""
WATCH = ("--git-remote", "review", "--repair-from", "gate")


@pytest.fixture
def gate(cli, sites, changed, tmp_path, monkeypatch):
    _, client = changed
    monkeypatch.setenv("HOME", str(tmp_path))
    peer, reviewer = tmp_path / "review.git", tmp_path / "reviewer"
    git(client, "init", "-q", "-b", "main")
    (client / ".gitignore").write_text(".agent-space/\n")
    git(client, "add", "--", "web.txt", "release.txt", ".gitignore")
    git(
        client, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "base"
    )
    git(client, "clone", "-q", "--bare", ".", str(peer))
    git(client, "remote", "add", "review", str(peer))
    git(client, "clone", "-q", "-o", "review", str(peer), str(reviewer))
    cli(reviewer, "memory", "pair", "dev", "--folder", sites[2])
    config = tmp_path / "gate.toml"
    command = json.dumps([sys.executable, "-IB", "-c", WIRE])
    config.write_text(f"""
task = 'gate'
remote = 'review'

[services.web]
files = ['web.txt']
edit = ['web.txt']

[[checks]]
id = 'wire'
argv = {command}
hint = 'Recheck text convention.'
""")

    def integrate():
        return cli(reviewer, "team", "integrate", "dev", "--config", config)

    return client, reviewer, peer, integrate


def test_local_pass_integrated_failure_repair_and_recheck(cli, gate, sites):
    client, reviewer, peer, integrate = gate
    base = git(peer, "rev-parse", "main")
    assert integrate()["result"] == "waiting"
    first = approved_wake(cli, client, *WATCH, agent=AGENT)
    assert first["phase"] == "reported_done"
    notice = integrate()
    assert notice["result"] == "repair" and notice["target"] == "web"
    assert "local diagnostic" not in json.dumps(notice)
    assert all("local diagnostic" not in p.read_text() for p in sites[2].glob("*.json"))
    assert integrate()["result"] == "unchanged"

    fixed = approved_wake(cli, client, *WATCH, agent=AGENT)
    assert fixed["phase"] == "reported_done" and fixed["revision"] != first["revision"]
    initial, final = (r["git"]["commit"] for r in (first, fixed))
    assert git(peer, "rev-parse", initial + "^") == git(peer, "rev-parse", final + "^") == base
    assert git(peer, "show", final + ":web.txt") == git(peer, "show", initial + ":web.txt") + b"\n"
    assert wake(cli, client, *WATCH, agent=paired.FAIL)["action"] == "skip"
    assert integrate()["result"] == "passed"
    assert integrate()["result"] == "unchanged"
    idle = wake(cli, client, *WATCH, "--listen", "--watch", "1", agent=paired.FAIL)
    assert idle and all(not event["launched"] and event["action"] == "skip" for event in idle)
    assert len(git(peer, "branch", "--list", "codex/*").splitlines()) == 2
    assert git(reviewer, "rev-parse", "HEAD") == git(peer, "rev-parse", "main") == base
    assert git(reviewer, "status", "--porcelain") == b""


def test_repair_never_overwrites_an_unrelated_local_edit(cli, gate):
    client, _, peer, integrate = gate
    first = approved_wake(cli, client, *WATCH, agent=AGENT)
    assert integrate()["result"] == "repair"
    preview = wake(cli, client, *WATCH, agent=AGENT)
    draft = client / "local notes"
    draft.write_text("unfinished work")
    wake(
        cli, client, *WATCH, "--confirm", preview["expect"], agent=AGENT, error="git_checkout_dirty"
    )
    assert draft.read_text() == "unfinished work"
    assert (client / "web.txt").read_bytes() == git(
        peer, "show", first["git"]["commit"] + ":web.txt"
    )
    assert len(git(peer, "branch", "--list", "codex/*").splitlines()) == 1


def test_failed_repair_requires_human_review(cli, gate):
    client, _, peer, integrate = gate
    # Another valid JSON edit passes local checks, but still lacks a terminator.
    ineffective = AGENT.replace("+ '\\n'", "+ ' '")
    first = approved_wake(cli, client, *WATCH, agent=ineffective)
    assert integrate()["result"] == "repair"
    second = approved_wake(cli, client, *WATCH, agent=ineffective)
    assert first["revision"] != second["revision"]
    assert integrate()["result"] == "inspect"
    assert wake(cli, client, *WATCH, agent=paired.FAIL)["action"] == "skip"
    assert len(git(peer, "branch", "--list", "codex/*").splitlines()) == 2


def test_listener_stops_for_confirmation_and_delivers_once(cli, gate):
    client, _, peer, _ = gate
    args = (*WATCH, "--listen", "--watch", "1")
    (preview,) = wake(cli, client, *args, agent=AGENT)
    assert preview["action"] == "awaiting_confirmation" and not preview["launched"]
    assert git(peer, "branch", "--list", "codex/*") == b""
    (delivery,) = wake(cli, client, *args, "--confirm", preview["expect"], agent=AGENT)
    assert delivery["launched"] and delivery["phase"] == "reported_done"
    assert len(git(peer, "branch", "--list", "codex/*").splitlines()) == 1


def test_wake_confirmation_does_not_follow_a_redirected_remote(cli, gate, tmp_path):
    client, _, peer, _ = gate
    pin = wake(cli, client, *WATCH, agent=AGENT)["expect"]
    other = tmp_path / "other.git"
    git(client, "clone", "-q", "--bare", ".", str(other))
    git(client, "remote", "set-url", "review", str(other))
    wake(cli, client, *WATCH, "--confirm", pin, agent=AGENT, error="team_confirmation_changed")
    assert git(client, "status", "--porcelain") == b""
    for remote in (peer, other):
        assert git(remote, "branch", "--list", "codex/*") == b""


def test_local_retry_gets_only_the_allowed_failure_site(cli, changed):
    _, client = changed
    edit = (
        paired.EDIT
        + """
if "local_failure" in data:
    assert data["local_failure"] == {"file":"web.txt","line":7}
    assert "local diagnostic" not in prompt
else:
    Path("web.txt").write_text("{}")
"""
    )
    check = (
        """
from pathlib import Path
if Path('web.txt').read_text() == '{}':
    print('web.txt:7: ValueError: local diagnostic')
    raise SystemExit(1)
"""
        + paired.CHECK
    )
    result = approved_wake(cli, client, "--attempts", "2", agent=edit, check=check)
    assert [a["status"] for a in result["attempts"]] == ["failed", "passed"]


def test_repair_requires_separate_gate_and_delivery(cli, changed):
    _, client = changed
    wake(cli, client, "--repair-from", "gate", error="invalid_repair_source")
    wake(
        cli, client, "--repair-from", "web", "--git-remote", "review", error="invalid_repair_source"
    )
