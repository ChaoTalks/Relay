"""Offline advisor fixtures. Set RELAY_TLA_JAR to repeat the checks with TLC."""

import json
import os
import subprocess
import sys
import tomllib
from types import SimpleNamespace

import pytest

from formal import policy
from local_mcp import team_cases
from local_mcp.store import Problem
from scripts import check_council as council
from scripts import check_tla

EXAMPLE = council.ROOT / "formal/orders.json"


@pytest.fixture
def orders():
    return json.loads(EXAMPLE.read_text())


def checked(data):
    plain = policy.draft(data)
    if jar := os.environ.get("RELAY_TLA_JAR"):
        with check_tla.verified_jar(jar) as verified:
            result = policy.draft(data, verify=lambda *a: council.verify(verified, *a))
        assert result.pop("tlc")
        assert result == plain
    return plain


def test_shortest_example_and_shared_cases(orders):
    result = checked(orders)
    assert result["action"] == "drafted" and result["traces"] == 14
    assert result["witness"]["events"] == ["pending", "paid"]
    rows = result["cases"]
    assert tomllib.loads(team_cases.fragment(rows)) == {"cases": rows}
    assert len(rows) == 4
    assert [(r["A"], r["B"]) for r in rows if r["input"] == "pending\npaid"] == [
        ("pending", "paid")
    ]
    assert "expect" not in result
    orders["proposals"] = dict(reversed(orders["proposals"].items()))
    assert policy.draft(orders)["cases"] == rows


def test_same_vote_cannot_hide_a_deeper_conflict(orders):
    # Both prefer A, yet disagree on whether a third page can change it.
    client = orders["proposals"]["client"]
    orders["proposals"]["exporter"]["choice"] = "A"
    original = client["A"]
    client["A"] = [
        {"result": False, "next": [1, 2]},
        {"result": "pending", "next": [1, 3]},
        {"result": "paid", "next": [2, 2]},
        {"result": "pending", "next": [1, 2]},
    ]
    result = checked(orders)
    assert result["action"] == "inspect" and "cases" not in result
    assert result["reason"] == "conflicting_interpretations"
    trace = result["witness"]["events"]
    assert trace == ["pending", "paid", "paid"]
    assert result["witness"]["predictions"] == {
        "client": {"A": "paid", "B": "paid"},
        "exporter": {"A": "pending", "B": "paid"},
    }
    client["A"] = original
    orders["include"] = [trace]
    assert "\n".join(trace) in {r["input"] for r in checked(orders)["cases"]}


def test_no_distinction_or_uncertain_advisor_stops_drafting(orders):
    shallow = checked(dict(orders, depth=1))
    assert shallow["reason"] == "indistinguishable_within_bound" and "cases" not in shallow
    orders["proposals"]["client"]["choice"] = "inspect"
    uncertain = policy.draft(orders)
    assert uncertain["reason"] == "advisor_uncertain" and "cases" not in uncertain


def test_largest_domain_and_false_are_unambiguous(orders):
    orders.update(events=["one", "two", "three", "four"], depth=5)
    for p in orders["proposals"].values():
        for option, label in (("A", False), ("B", "false")):
            p[option] = [{"result": label, "next": [0] * 4}]
    result = checked(orders)
    assert result["traces"] == 1364
    assert result["cases"] == [{"id": "trace-1", "input": "one", "A": False, "B": "false"}]


@pytest.mark.parametrize(
    "bad",
    [
        {"depth": True},
        {"depth": 6},
        {"events": ["a", "a"]},
        {"include": [["unknown"]]},
        {"wake": ["unexpected"]},
        {"question": "secret:private"},
    ],
)
def test_invalid_domain_or_extra_fields_never_reach_tlc(orders, bad):
    with pytest.raises(Problem):
        policy.draft(orders | bad, verify=lambda *_: pytest.fail("TLC invoked"))


@pytest.mark.parametrize(
    "bad",
    [
        {"A": []},
        {"B": [{"result": "x", "next": [0, 1]}]},
        {"A": [{"result": "x", "next": [0, True]}]},
        {"B": [{"result": "../private", "next": [0, 0]}]},
        {"B": [{"result": "x", "next": [0, 0], "action": "edit"}]},
        {"A": [{"result": True, "next": [0, 0]}]},
        {"A": [{"result": "x", "next": [0, 0]}] * 7},
        {"choice": "auto"},
        {"assumption": "launch\nnow"},
        {"confirm": "yes"},
    ],
)
def test_malformed_proposals_cannot_supply_code_or_approval(orders, bad):
    orders["proposals"]["client"].update(bad)
    with pytest.raises(Problem):
        policy.draft(orders, verify=lambda *_: pytest.fail("TLC invoked"))


def test_two_local_advisors_receive_only_their_own_concern(orders, tmp_path):
    # Use real subprocesses. A wake would leave a marker and fail this test.
    wake = tmp_path / "wake"
    config = tmp_path / "decision.toml"
    lines = ['question = "Which status wins?"', "[options]", 'A = "First"', 'B = "Last"']
    for task, proposal in orders["proposals"].items():
        script = f"""
import json, sys
request = json.loads(sys.stdin.read().splitlines()[-1])
assert set(request) == {{'stage','question','options','task','peer','concern','events','depth'}}
assert request['stage'] == 'policy' and request['task'] == {task!r}
assert request['concern'] == 'only ' + request['task']
print({json.dumps(proposal)!r})
"""
        argv = [sys.executable, "-IB", "-c", script]
        forbidden = [sys.executable, "-IB", "-c", f"open({str(wake)!r},'x').close()"]
        lines += [
            f"[services.{task}]",
            f'concern = "only {task}"',
            "consult = " + json.dumps(argv),
            "wake = " + json.dumps(forbidden),
        ]
    config.write_text("\n".join(lines))
    domain = {"events": orders["events"], "depth": 3}
    result = checked(council.collect(domain, config))
    assert result["cases"] == policy.draft(orders)["cases"]
    assert config.read_text() == "\n".join(lines) and not wake.exists()
    with pytest.raises(Problem, match="invalid_policy_domain"):
        council.collect(orders, config)
    config.write_text(config.read_text() + "\n" + team_cases.fragment(result["cases"]))
    with pytest.raises(Problem, match="cases_already_configured"):
        council.collect(domain, config)


def test_incomplete_or_false_tlc_witness_never_generates_cases(orders, monkeypatch):
    def verify(*a):
        return council.verify("unused", *a)

    def response(work, distinct):
        if "SameMeaning" in (work / "Business.cfg").read_text():
            return SimpleNamespace(
                returncode=0, stdout=f"No error has been found. {distinct} distinct states found"
            )
        return SimpleNamespace(
            returncode=12,
            stdout="Invariant SameOptions is violated.\n"
            "State 2: <Advance(1) line 1, col 1>\nState 3: <Advance(1) line 2, col 1>",
        )

    for count, reason in [(14, "policy_model_incomplete"), (15, "policy_replay_mismatch")]:
        monkeypatch.setattr(check_tla, "invoke", lambda jar, work, name, n=count: response(work, n))
        with pytest.raises(Problem, match=reason):
            policy.draft(orders, verify=verify)


def test_text_failure_keeps_toml_stream_empty(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text('{"depth":1,"depth":2}')
    proc = subprocess.run(
        [
            sys.executable,
            "-IB",
            str(council.ROOT / "scripts/check_council.py"),
            "--text",
            "--jar",
            str(tmp_path / "missing"),
            "--scenario",
            str(bad),
        ],
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 2 and not proc.stdout
    assert json.loads(proc.stderr)["action"] == "inspect"


def test_consult_requires_whole_flag(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["check", "--jar", "a", "--scenario", "b", "--c", "c"])
    monkeypatch.setattr(council, "run", lambda _: pytest.fail("accepted abbreviated opt-in"))
    with pytest.raises(SystemExit) as exc:
        council.main()
    assert exc.value.code == 2


def test_decision_change_during_consultation_stops_before_draft(orders, monkeypatch):
    cfg = {
        "question": orders["question"],
        "options": orders["options"],
        "services": {k: {"consult": [k], "concern": k} for k in orders["proposals"]},
    }
    configs = iter([cfg, dict(cfg, question="Different question?")])
    monkeypatch.setattr(council.team_decide, "_config", lambda _: next(configs))

    def request(command, *args, **kwargs):
        return json.dumps(orders["proposals"][command[0]]).encode()

    monkeypatch.setattr(council.remote, "_request", request)
    with pytest.raises(Problem, match="team_confirmation_changed"):
        council.collect({"events": orders["events"], "depth": 3}, "decision.toml")
