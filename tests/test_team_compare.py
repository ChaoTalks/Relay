"""A test assertion alone identifies no author. Compare the same case across revisions."""

import json
import sys

import pytest

from local_mcp import team_compare, team_integrate, team_listen
from local_mcp.store import Problem

CASE = "tests/test_export.py::test_next"
PASS = CASE, None
FAIL = CASE, 12
OTHER = CASE, 19


@pytest.mark.parametrize(
    ("replays", "owner", "reason"),
    [
        ([PASS, FAIL, PASS, FAIL], "client", "one_regression"),
        ([PASS, PASS, FAIL, FAIL], "export", "one_regression"),
        ([PASS, PASS, PASS, FAIL], None, "interaction_only"),
        ([PASS, FAIL, FAIL, FAIL], None, "multiple_candidates"),
        ([PASS, FAIL, PASS, PASS], None, "not_reproducible"),
        ([PASS, FAIL, PASS, OTHER], None, "not_reproducible"),
        ([FAIL], None, "baseline_not_green"),
        ([None], None, "baseline_not_green"),
        ([PASS, OTHER], None, "inconsistent_failure"),
        ([PASS, FAIL, None], None, "inconsistent_failure"),
        ([PASS, ("other", None)], None, "inconsistent_failure"),
    ],
)
def test_comparison_requires_both_counterfactuals_and_a_stable_failure(replays, owner, reason):
    runs = []

    def trial(active):
        runs.append(active)
        return replays[len(runs) - 1]

    assert team_compare.isolate(["client", "export"], FAIL, trial) == (owner, reason)
    assert runs == [[], ["client"], ["export"], ["client", "export"]][: len(replays)]


def test_only_one_known_assertion_in_the_integration_checkout(tmp_path):
    path = tmp_path / "tests" / "test_export.py"
    path.parent.mkdir()
    path.write_text("def test_next(): pass")
    passed = f"{CASE} PASSED  [100%]"
    failed = f"{CASE} FAILED  [100%]\n{path}:12: assert False"
    parse = team_compare.observation
    assert parse(tmp_path, 0, passed) == PASS
    assert parse(tmp_path, 1, failed) == FAIL
    assert parse(tmp_path, 1, failed.replace("assert False", "AssertionError: mismatch")) == FAIL
    for code, out in (
        (1, passed),
        (0, failed),
        (1, failed.replace("assert False", "ValueError: broken")),
        (2, failed),
        (1, f"{failed}\n{passed}"),
        (1, f"{CASE}_other PASSED [ 50%]\n{failed}"),
        (1, f"{failed}\n{path}:13: assert True"),
        (1, failed.replace(str(path), "services/client/export.py")),
        (1, "y" * 131072 + "\n" + failed),
    ):
        assert parse(tmp_path, code, out) is None


def test_review_only_when_the_pinned_pair_and_comparison_are_valid():
    context = {
        "result": "repair",
        "target": "web",
        "test": "wire",
        "method": "comparison",
        "reason": "one_regression",
        "hint": "Preserve text.",
    }
    revision = "0" * 64
    report = {"goal": team_listen.REPORT, "needs": {"web": revision, "api": "1" * 64}}
    status = {"gate": {"phase": "ready"}, "web": {"phase": "reported_done", "revision": revision}}

    def notice(change):
        row = report | {"context": json.dumps(context | change)}
        return team_listen.failure("web", "gate", {"gate": [row]}, status)

    assert notice({}) == {"test": "wire", "method": "comparison", "hint": "Preserve text."}
    joint = {"method": "agreement", "reason": "interaction_only", "plan": "Preserve case."}
    assert notice(joint) == {
        "test": "wire",
        "method": "agreement",
        "hint": "Preserve text.",
        "plan": "Preserve case.",
    }
    for change in ({"line": 1}, {"plan": ""}, {"plan": "/tmp"}, {"reason": "one_regression"}):
        assert notice(joint | change) is None
    for delta in (
        {"reason": "interaction_only"},
        {"target": "api"},
        {"line": 12},
        {"method": "other"},
    ):
        assert notice(delta) is None
    report["needs"].pop("api")
    assert notice({}) is None
    assert notice(joint) is None


@pytest.mark.parametrize("invalid", ["mixed", "relative", "overlap", "wrong_count", "nonbool"])
def test_invalid_comparison_configuration(tmp_path, invalid):
    path = tmp_path / "compare.toml"
    spec = 'remote="review"\nfiles=["a.py"]\nedit=["a.py"]\n'
    config = 'task="gate"\n'
    if invalid == "mixed":
        config += 'remote="review"\n'
    for name in ["api"] if invalid == "wrong_count" else ["api", "web"]:
        repo = "relative" if invalid == "relative" else str(tmp_path / name)
        config += f"[services.{name}]\nrepo={json.dumps(repo)}\n" + spec
    if invalid == "overlap":
        config = config.replace("services.web", "services.API")
    compare = "2" if invalid == "nonbool" else "true"
    path.write_text(
        config
        + f'[[checks]]\nid="check"\nhint="Compare"\ncompare={compare}\nargv={json.dumps([sys.executable])}'
    )
    with pytest.raises(Problem, match="invalid_integration_config"):
        team_integrate._config(path)


@pytest.mark.parametrize(
    "change,review,outcome",
    [
        ({"owner": "inspect"}, None, "deferred"),
        ({"owner": "another"}, None, "unavailable"),
        ({"plan": "/private/info"}, None, "unavailable"),
        ({"plan": 'use "quoted" text'}, None, "unavailable"),
        ({"assumption": "a\nb"}, None, "unavailable"),
        ({"extra": 1}, None, "unavailable"),
        ({}, b'{"assumption":"OK","accept":true,"accept":false}', "unavailable"),
        ({}, b'{"assumption":"OK","accept":1}', "unavailable"),
        ({}, b'{"assumption":"Needs another service","accept":false}', "vetoed"),
        ({}, Problem("worker_timeout"), "unavailable"),
    ],
)
def test_joint_consultation_stops_without_explicit_agreement(monkeypatch, change, review, outcome):
    from local_mcp import team_agree

    check = {"consult": [("web", ["first"]), ("export", ["second"])], "hint": "One reader"}
    rows = {name: {"goal": name, "context": "private context"} for name in ["web", "export"]}
    proposal = {"assumption": "Web reads", "plan": "Keep the reader", "owner": "web"} | change
    calls = []

    def request(command, data, timeout, *, limit):
        assert timeout == 9 and limit == 4096
        assert b"private context" not in data
        calls.append(command[0])
        if command == ["first"]:
            return json.dumps(proposal).encode()
        if isinstance(review, Problem):
            raise review
        return review

    monkeypatch.setattr(team_agree, "_request", request)
    notes = team_agree.consult(check, rows, 9)
    assert notes["status"] == outcome
    assert calls == (["first"] if review is None else ["first", "second"])
    assert "/private" not in json.dumps(notes)


@pytest.mark.parametrize("invalid", ["single", "wrong_service", "shell", "disabled", "empty"])
def test_consultation_requires_two_local_commands_and_comparison(tmp_path, invalid):
    path = tmp_path / "compare.toml"
    config = 'task="gate"\n'
    for name in ["api", "web"]:
        config += f"[services.{name}]\nrepo={json.dumps(str(tmp_path / name))}\n"
        config += 'remote="review"\nfiles=["a"]\nedit=["a"]\n'
    config += '[[checks]]\nid="wire"\nhint="Compare"\nargv=["pytest"]\n'
    if invalid != "disabled":
        config += "compare=true\n"
    config += '[checks.consult]\nweb=["first"]\n'
    config += {
        "single": "",
        "wrong_service": 'other=["second"]',
        "shell": 'api="second"',
        "disabled": 'api=["second"]',
        "empty": "api=[]",
    }[invalid]
    path.write_text(config)
    with pytest.raises(Problem, match="invalid_integration_config"):
        team_integrate._config(path)
