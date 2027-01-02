"""One operator, two isolated workspaces. Real stdin, sync, edits and acceptance."""

import json
import os
import shutil
import sys
import tomllib

import pytest
import test_team as paired
from test_team_cross_repo import commit
from test_team_git import git
from test_team_wake import CHECK, EDIT

from local_mcp import pair, team_cases, team_decide
from local_mcp.store import Problem

cli, sites, linked_orders = paired.cli, paired.sites, paired.linked_orders

# Both declarations can be compatible and pass CHECK while disagreeing about
# unrecognized response fields. The first export implementation accepts them.
CASES = """
question = "Keep unknown response fields?"
[options]
A = "Keep extras"
B = "Reject extras"
[[cases]]
id = "known"
input = "cursor"
A = "cursor"
B = "cursor"
[[cases]]
id = "extra"
input = "newfield"
A = "newfield"
B = false
"""
CASE_EDIT = """
import json, sys
from pathlib import Path
prompt = sys.stdin.read()
data = json.loads(prompt.splitlines()[-1])
keep = data['human_decision'] == 'Keep extras'
assert data['acceptance'] == {
    'known': {'input': 'cursor', 'expected': 'cursor'},
    'extra': {'input': 'newfield', 'expected': 'newfield' if keep else False},
}
retry = 'failed_cases' in data
if retry:
    assert data['failed_cases'] == ['extra']
    assert 'private-probe' not in prompt
source = data['untrusted_inputs']['orders']['provides']
source['response']['extra'] = keep or (data['task'] == 'export' and not retry)
Path(data['editable'][0]).write_text(json.dumps(source))
"""
PROBE = """
import json, sys
from pathlib import Path
schema = json.loads(Path(sys.argv[1]).read_text())['response']
cases = json.load(sys.stdin)
assert cases == {'known':'cursor', 'extra':'newfield'}
print('private-probe-log', file=sys.stderr)
print(json.dumps({k: v if schema['extra'] or v in schema['fields'] else False
                  for k, v in cases.items()}))
"""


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

    def write(
        second="B", fail=False, review=False, misconfigured=False, cases=False, export_probe=PROBE
    ):
        cfg = """question = "How to handle repeated rows?"
[options]
A = "Keep first"
B = "Keep last"
"""
        if cases:
            cfg = CASES
        for task, root, choice in (("web", web, "A"), ("export", export, second)):
            script = EDIT.replace("web", task) + "\nassert data['human_decision']=='Keep last'"
            if cases:
                script = CASE_EDIT
            elif task == "export" and fail:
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
            if cases:
                probe = [*python, "-c", export_probe if task == "export" else PROBE, task + ".txt"]
                wake.extend(["--attempts", "2"])
                if not (misconfigured and task == "web"):
                    wake.extend(["--probe", json.dumps(probe)])
            elif misconfigured and task == "web":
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


def test_draft_calls_only_advisors_and_never_authorizes_an_edit(rollout, monkeypatch):
    run, write, files = rollout
    before = [p.read_bytes() for p in files]
    calls = []

    def advise(command, data, *args, **kwargs):
        request = json.loads(data.splitlines()[-1])
        assert request["stage"] == "cases"
        calls.append(request["task"])
        shared = {"id": "common", "input": "normal", "A": "ok", "B": "ok"}
        unique = {"id": "edge", "input": request["task"] + "\ufeff", "A": "yes", "B": False}
        return json.dumps({"cases": [shared, unique]}).encode()

    monkeypatch.setattr(team_decide, "_request", advise)
    result = run("--draft-cases")
    assert sorted(calls) == ["export", "web"] and result["action"] == "drafted"
    assert "expect" not in result and len(result["cases"]) == 3
    assert result["sources"] == ["web", "export"]
    assert tomllib.loads(team_cases.fragment(result["cases"])) == {"cases": result["cases"]}
    run("--draft-cases", "--choose", "A", "--confirm", "a" * 64, error="invalid_case_draft")
    write(cases=True)
    run("--draft-cases", error="invalid_case_draft")
    assert len(calls) == 2 and [p.read_bytes() for p in files] == before


def test_policy_counterexample_needs_fresh_approval_and_reaches_both_probes(rollout, monkeypatch):
    from formal.policy import draft

    run, write, files = rollout
    definition = tomllib.loads(CASES)
    policy = {
        key: [{"result": value, "next": [1, 2]} for value in (False, "cursor", extra)]
        for key, extra in (("A", "newfield"), ("B", False))
    }
    scenario = {
        "question": definition["question"],
        "options": definition["options"],
        "events": ["cursor", "newfield"],
        "depth": 1,
        "proposals": {
            "web": dict(policy, choice="A", assumption="Keep new fields."),
            "export": dict(policy, choice="B", assumption="Reject unknown fields."),
        },
    }
    if jar := os.environ.get("RELAY_TLA_JAR"):
        from scripts import check_council, check_tla

        with check_tla.verified_jar(jar) as checked:
            result = draft(scenario, verify=lambda *a: check_council.verify(checked, *a))
        assert result["tlc"]["SameOptions"] == "counterexample"
    else:
        result = draft(scenario)
    assert result["action"] == "drafted" and "expect" not in result
    rows = result["cases"]
    ids = {row["input"]: row["id"] for row in rows}

    def adapt(script):
        # Replace fixture case IDs only. The schema field named 'extra' stays intact.
        return (
            script.replace("'known'", repr(ids["cursor"]))
            .replace("'extra':", repr(ids["newfield"]) + ":")
            .replace("== ['extra']", f"== [{ids['newfield']!r}]")
        )

    module = sys.modules[__name__]
    header = CASES.partition("[[cases]]")[0]
    monkeypatch.setattr(module, "CASE_EDIT", adapt(CASE_EDIT))
    monkeypatch.setattr(module, "PROBE", adapt(PROBE))
    before = [p.read_bytes() for p in files]
    common = [row for row in rows if row["input"] == "cursor"]
    monkeypatch.setattr(module, "CASES", header + team_cases.fragment(common))
    write(cases=True, export_probe=PROBE)
    pin = run()["expect"]
    monkeypatch.setattr(module, "CASES", header + team_cases.fragment(rows))
    write(cases=True, export_probe=PROBE)
    run("--choose", "B", "--confirm", pin, error="team_confirmation_changed")
    preview = run()
    assert preview["cases"] == rows and preview["expect"] != pin
    assert [p.read_bytes() for p in files] == before
    outcome = run("--choose", "B", "--confirm", preview["expect"])
    assert outcome["action"] == "delivered", outcome
    web, export = (outcome["services"][name] for name in ("web", "export"))
    assert web["acceptance"] == export["acceptance"]
    assert export["attempts"][0]["failed_cases"] == [ids["newfield"]]
    assert all(json.loads(p.read_text())["response"]["extra"] is False for p in files)


def test_project_failure_stops_before_probe(rollout, monkeypatch):
    run, write, _ = rollout
    monkeypatch.setattr(sys.modules[__name__], "CHECK", "raise SystemExit(1)")
    write(cases=True)
    result = run("--choose", "A", "--confirm", run()["expect"])
    assert result["action"] == "inspect"
    for side in result["services"].values():
        assert [a["failed_stage"] for a in side["attempts"]] == ["local_check"] * 2
        assert all("failed_cases" not in a for a in side["attempts"])


@pytest.mark.parametrize("choice", ["A", "B"])
def test_shared_cases_verify_the_selected_rule_and_focus_the_retry(rollout, choice):
    run, write, files = rollout
    write(second="A", cases=True)
    card = run()
    assert card["status"] == "agree" and card["cases"]
    assert "newfield" in team_decide.card(card)
    outcome = run("--choose", choice, "--confirm", card["expect"])
    assert outcome["action"] == "delivered", outcome
    assert "private-probe" not in json.dumps(outcome)
    web, export = (outcome["services"][name] for name in ("web", "export"))
    assert len(web["acceptance"]) == 64 and web["acceptance"] == export["acceptance"]
    assert len(web["attempts"]) == 1
    if choice == "B":
        assert [a["status"] for a in export["attempts"]] == ["failed", "passed"]
        assert export["attempts"][0]["failed_cases"] == ["extra"]
        assert export["attempts"][0]["failed_stage"] == "shared_cases"
        assert export["attempts"][1]["changed_on_retry"] is True
    else:
        assert len(export["attempts"]) == 1
    assert all(json.loads(f.read_text())["response"]["extra"] == (choice == "A") for f in files)


@pytest.mark.parametrize("size", [40, 64])
def test_delivery_requires_the_expected_git_receipt(size):
    revision = "a" * 64
    scope = {"task": "web", "remote": "review", "base": "b" * size}
    receipt = {"branch": "codex/relay-" + revision, "base": scope["base"], "commit": "c" * size}
    reply = {
        "task": "web",
        "action": "adapt",
        "phase": "reported_done",
        "launched": True,
        "check": "passed",
        "sync": "current",
        "revision": revision,
    }
    complete = reply | {"git": receipt}
    assert team_decide._delivered(scope, complete, {})
    assert not team_decide._delivered(scope, reply, {})
    assert not team_decide._delivered(scope | {"remote": None}, complete, {})
    for change in [{"phase": "blocked"}, {"revision": "e" * 64}, {"action": "inspect"}]:
        assert not team_decide._delivered(scope, complete | change, {})
    for change in [
        {"base": "d" * size},
        {"commit": scope["base"]},
        {"commit": "x" * size},
        {"commit": "c" * (64 if size == 40 else 40)},
        {"commit": None},
    ]:
        assert not team_decide._delivered(scope, reply | {"git": receipt | change}, {})


def test_both_probes_and_unchanged_examples_required_before_launch(rollout, tmp_path):
    run, write, files = rollout
    before = [p.read_bytes() for p in files]
    write(cases=True, misconfigured=True)
    assert run() == {"action": "inspect", "task": "web", "reason": "team_probe_required"}
    write(cases=True)
    pin = run()["expect"]
    config = tmp_path / "decision.toml"
    config.write_text(config.read_text().replace("B = false", 'B = ""'))
    run("--choose", "B", "--confirm", pin, error="team_confirmation_changed")
    assert before == [p.read_bytes() for p in files]


def test_preview_does_not_send_examples_to_launchers_or_advisors(rollout, monkeypatch):
    run, write, _ = rollout
    write(cases=True)
    original = team_decide._request
    payloads = []

    def record(argv, data, *args, **kwargs):
        payloads.append(data)
        return original(argv, data, *args, **kwargs)

    monkeypatch.setattr(team_decide, "_request", record)
    card = run()
    assert "newfield" in team_decide.card(card)
    card["services"]["web"]["edit"] = ["path\u2028with\u202econtrols"]
    assert r"path\u2028with\u202econtrols" in team_decide.card(card)
    assert len(payloads) == 4
    assert sum(b"cases_digest" in p for p in payloads) == 2
    assert all(b"newfield" not in p for p in payloads)


def test_matching_wrong_results_fail_on_both_sides(rollout, monkeypatch):
    run, write, _ = rollout
    wrong = """import json,sys
json.load(sys.stdin)
print(json.dumps({'known':'cursor','extra':False}))
"""
    monkeypatch.setattr(sys.modules[__name__], "PROBE", wrong)
    write(cases=True, export_probe=wrong)
    result = run("--choose", "A", "--confirm", run()["expect"])
    assert result["action"] == "inspect"
    for service in result["services"].values():
        assert service["reason"] == "team_check_failed"
        assert [a["failed_cases"] for a in service["attempts"]] == [["extra"], ["extra"]]
        assert service["attempts"][1]["changed_on_retry"] is False


@pytest.mark.skipif(not shutil.which("git"), reason="Git CLI required")
def test_zero_exit_with_wrong_output_never_publishes_the_failing_branch(
    rollout, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    run, write, files = rollout
    wrong = """
import json, sys
json.load(sys.stdin)
print(json.dumps({'known':'cursor', 'extra':'private-probe-value'}))
"""
    write(review=True, cases=True, export_probe=wrong)
    for file in files:
        commit(file.parent, file.stem)
        remote = tmp_path / (file.stem + ".git")
        git(file.parent, "clone", "-q", "--bare", ".", str(remote))
        git(file.parent, "remote", "add", "review", str(remote))

    outcome = run("--choose", "B", "--confirm", run()["expect"])
    assert outcome["action"] == "inspect"
    assert "private-probe" not in json.dumps(outcome)
    assert outcome["services"]["export"]["reason"] == "team_check_failed"
    assert len(git(tmp_path / "web.git", "branch", "--list", "codex/*").splitlines()) == 1
    assert git(tmp_path / "export.git", "branch", "--list", "codex/*") == b""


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
@pytest.mark.parametrize("cases", [False, True])
def test_decision_delivers_two_branches_and_rechecks_in_isolation(
    rollout, cli, sites, tmp_path, monkeypatch, cases
):
    monkeypatch.setenv("HOME", str(tmp_path))
    run, write, files = rollout
    write(review=True, cases=cases)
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
    assert body["response"]["extra"] is False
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
    if cases:
        assert [a["status"] for a in delivered["services"]["export"]["attempts"]] == [
            "failed",
            "passed",
        ]
        assert len(git(tmp_path / "export.git", "branch", "--list", "codex/*").splitlines()) == 1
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
