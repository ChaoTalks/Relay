"""Cross-task freshness, explicit release, CLI preflight and review entry points."""

import json
import subprocess
import sys
from contextlib import ExitStack, closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from local_mcp import pair
from local_mcp.server import invoke, tools
from local_mcp.store import Board, Problem

NOTE = {"context": "initial", "next_step": "review"}


def create(board, task, **args):
    return invoke(
        board,
        "work_create",
        {"task": task, "goal": task, **NOTE, "files": [task + ".txt"], "evidence": "old", **args},
    )


def read(board, task):
    return invoke(board, "work_read", {"task": task})


def claim(board, task, v=1, **args):
    return invoke(board, "work_claim", {"task": task, "version": v, **args})


def update(board, task, v, **args):
    return invoke(board, "work_update", {"task": task, "version": v, **NOTE, **args})


def cli(root, *args, code=0):
    p = subprocess.run(
        [sys.executable, "-IB", str(ROOT / "local_mcp/pair.py"), "--project", str(root), *args],
        input="",
        capture_output=True,
        text=True,
        check=False,
        timeout=8,
    )
    assert p.returncode == code, (p.stdout, p.stderr)
    if code == 2:
        assert "Traceback" not in p.stderr
    return p.stdout


@pytest.mark.parametrize("command", ["serve", "inbox"])
@pytest.mark.parametrize("label", ["", "bad/name", "a" * 49, "中文", "two words"])
def test_invalid_agent_leaves_project_untouched(tmp_path, command, label):
    assert cli(tmp_path, command, "--agent", label, code=2) == ""
    assert not list(tmp_path.iterdir())


def test_agent_omission_and_boundary(tmp_path):
    cli(tmp_path, "serve", code=2)
    assert not list(tmp_path.iterdir())
    cli(tmp_path, "inbox")
    for command in ("serve", "inbox"):
        cli(tmp_path, command, "--agent=-A_1" + "x" * 44)


@pytest.fixture
def team(tmp_path):
    for task in ["spec", "impl", "report"]:
        (tmp_path / (task + ".txt")).write_text(task)
    with ExitStack() as stack:
        boards = [
            stack.enter_context(closing(Board(tmp_path, name)))
            for name in ("codex", "claude", "other")
        ]
        create(boards[0], "spec")
        create(boards[1], "impl", depends_on=["spec"])
        yield boards


@pytest.mark.parametrize(
    "value", ["", " ", "a" * 63, "a" * 65, "A" * 64, "g" * 64, "a" * 64 + "\n"]
)
def test_check_rejects_invalid_expect_before_project_lookup(tmp_path, monkeypatch, capsys, value):
    monkeypatch.setattr(
        sys,
        "argv",
        ["pair.py", "--project", str(tmp_path / "missing"), "check", "impl", "--expect", value],
    )
    with pytest.raises(SystemExit) as exc:
        pair.main()
    assert exc.value.code == 2
    output = capsys.readouterr()
    assert not output.out
    assert "--expect: expected 64 lowercase hexadecimal characters" in output.err


def test_preflight_works_before_bytes_change_and_after_silent_change(team, tmp_path):
    a, b, _ = team
    old = read(b, "impl")
    assert json.loads(cli(tmp_path, "check", "impl"))["decision"] == "current"
    matched = cli(tmp_path, "check", "impl", "--expect", old["input_digest"])
    assert json.loads(matched)["decision"] == "current"
    claim(a, "spec")
    assert read(b, "impl")["input_digest"] == old["input_digest"]
    update(a, "spec", 2, publication="hold")
    assert read(b, "impl")["dependencies"][0]["blocked_by"] == ["hold"]
    with pytest.raises(Problem, match="dependency_blocked"):
        claim(b, "impl")
    with pytest.raises(Problem, match="publication_on_hold"):
        update(a, "spec", 3, state="done", evidence="ok")
    assert json.loads(cli(tmp_path, "check", "impl", code=1))["decision"] == "wait"
    update(a, "spec", 3, publication="ready")
    assert (
        json.loads(cli(tmp_path, "check", "impl", "--expect", old["input_digest"]))["decision"]
        == "current"
    )
    # A filesystem edit without a Board event invalidates a dependent immediately.
    (tmp_path / "spec.txt").write_text("v2")
    assert read(b, "impl")["dependencies"][0]["blocked_by"] == ["unpublished"]
    assert read(b, "impl")["changed_files"] == []
    update(a, "spec", 4, observed=read(a, "spec")["observed"])
    observed = read(b, "impl")
    assert observed["dependency_status"] == "review"
    assert json.loads(cli(tmp_path, "check", "impl", code=1))["upstream"] == ["spec"]
    (tmp_path / "spec.txt").write_text("v3")
    update(a, "spec", 5, observed=read(a, "spec")["observed"])
    with pytest.raises(Problem, match="dependency_changed"):
        claim(b, "impl", accept_inputs=observed["review_token"])
    claimed = claim(b, "impl", accept_inputs=read(b, "impl")["review_token"])
    assert claimed["rechecking"] and not claimed["evidence"]
    with pytest.raises(Problem, match="evidence_required"):
        update(b, "impl", 2)
    update(b, "impl", 2, evidence="v3 checked")
    assert (
        json.loads(cli(tmp_path, "check", "impl", "--expect", old["input_digest"], code=1))[
            "decision"
        ]
        == "review"
    )


def test_transitive_invalidation_reopen_and_relay(team, tmp_path):
    a, b, c = team
    create(c, "report", depends_on=["impl", "spec"])
    claim(c, "report")
    update(c, "report", 2, state="done", evidence="old")
    claim(b, "impl")
    claim(a, "spec")
    (tmp_path / "spec.txt").write_text("change")
    update(a, "spec", 2, observed=read(a, "spec")["observed"])
    with pytest.raises(Problem, match="dependency_changed"):
        update(b, "impl", 2, state="done", evidence="pretend")
    assert read(c, "report")["dependency_status"] == "blocked"
    assert "report" in cli(tmp_path, "inbox")
    claim(b, "impl", 2, accept_inputs=read(b, "impl")["review_token"])
    assert read(c, "report")["dependency_status"] == "blocked"
    update(b, "impl", 3, evidence="rechecked")
    assert read(c, "report")["dependency_status"] == "review"
    claim(c, "report", 3, accept_inputs=read(c, "report")["review_token"])
    update(c, "report", 4, state="done", evidence="verified latest")
    assert "report" not in cli(tmp_path, "inbox")


def test_release_during_hold_does_not_publish_or_revive_stale_work(team, tmp_path):
    a, b, c = team
    claim(b, "impl")
    (tmp_path / "impl.txt").write_text("unpublished")
    claim(a, "spec")
    update(a, "spec", 2, publication="hold")
    with pytest.raises(Problem, match="dependency_blocked"):
        update(b, "impl", 2, state="open")
    args = {"task": "impl", "version": 2}
    with pytest.raises(Problem, match="lease_required"):
        invoke(c, "work_release", args)
    with pytest.raises(Problem, match="invalid_arguments"):
        invoke(b, "work_release", {**args, "context": "new"})
    assert invoke(b, "work_release", args)["owner"] is None
    item = read(c, "impl")
    assert item["dependency_status"] == "blocked" and item["changed_files"] == ["impl.txt"]
    assert item["context"] == "initial" and item["evidence"] == "old"
    create(c, "other", files=["impl.txt"])
    assert claim(c, "other")["mine"]


def test_protect_inactive_descendant_scopes_and_missing_publication(team, tmp_path):
    a, _b, c = team
    create(c, "report", depends_on=["impl"])
    claim(a, "spec")
    for files in (["spec.txt", "IMPL.txt"], ["REPORT.txt"], []):
        with pytest.raises(Problem, match="dependency_(scope_conflict|needs_files)"):
            update(a, "spec", 2, files=files, state="done", evidence="test")
    (tmp_path / "spec.txt").unlink()
    with pytest.raises(Problem, match="dependency_needs_files"):
        update(a, "spec", 2, observed=read(a, "spec")["observed"], state="done", evidence="test")
    assert read(a, "spec")["version"] == 2


def test_read_only_inputs_and_immutable_graph(team, tmp_path):
    a, b, c = team
    for dependencies in (["report"], ["spec", "spec"]):
        with pytest.raises(Problem, match="invalid_dependencies"):
            create(c, "report", depends_on=dependencies)
    with pytest.raises(Problem, match="dependency_is_read_only"):
        create(c, "report", depends_on=["impl"], files=["SPEC.txt"])
    with pytest.raises(Problem, match="not_found"):
        create(c, "report", depends_on=["absent"])
    claim(b, "impl")
    with pytest.raises(Problem, match="invalid_arguments"):
        update(b, "impl", 2, depends_on=[])
    with pytest.raises(Problem, match="dependency_is_read_only"):
        update(b, "impl", 2, files=["spec.txt"])
    for i in range(15):
        (tmp_path / f"s{i}.txt").write_text(str(i))
        create(c, f"s{i}", depends_on=[f"s{i - 1}" if i else "impl"])
    with pytest.raises(Problem, match="too_many_ancestors"):
        create(a, "cycle", depends_on=["s14"])


def test_cli_receipt_cannot_be_forged_or_applied_to_another_scope(team, tmp_path):
    _a, _b, c = team
    create(c, "report", depends_on=["impl"], verification="required")
    claim(c, "report")
    assert not any("verify" in t["name"] for t in tools())
    with pytest.raises(Problem, match="verification_required"):
        update(c, "report", 2, state="done", evidence="passed")
    result = json.loads(
        cli(
            tmp_path,
            "verify",
            "report",
            "--",
            sys.executable,
            "-c",
            "assert open('report.txt').read() == 'report'",
        )
    )
    assert result["status"] == "passed"
    with pytest.raises(Problem, match="verification_required"):
        update(c, "report", 2, state="done", files=["new.txt"], evidence="passed")
    update(c, "report", 2, state="done", evidence="passed")
    cli(tmp_path, "verify", "report", "--", sys.executable, "-c", "raise SystemExit(3)", code=1)
    assert json.loads(cli(tmp_path, "check", "report", code=1))["decision"] == "recheck"
    assert claim(c, "report", 3)["mine"]


@pytest.mark.parametrize("target", ["codex", "claude"])
def test_directed_review_shortcut_validates_before_launch(team, tmp_path, monkeypatch, target):
    sender = team[0] if target == "claude" else team[1]
    command = []
    monkeypatch.setattr(
        sys, "argv", ["pair.py", "--project", str(tmp_path), target, "--review", "report"]
    )
    monkeypatch.setattr(pair.os, "execvp", lambda _, args: command.extend(args))
    create(sender, "report", to=target)
    pair.main()
    assert command[0] == target and "work_handoff" in command[-1] and "work_release" in command[-1]
    assert read(sender, "report")["version"] == 1
    command.clear()
    (tmp_path / "report.txt").write_text("changed")
    with pytest.raises(SystemExit):
        pair.main()
    assert not command


def run_create(root, payload):
    return subprocess.run(
        [sys.executable, "-IB", str(ROOT / "local_mcp/pair.py"), "--project", str(root), "create"],
        check=False,
        input=payload,
        capture_output=True,
        text=True,
        timeout=8,
    )


@pytest.mark.parametrize(
    "payload, error",
    [
        ("  ", "invalid_json"),
        ('{"task":', "invalid_json"),
        ('{"task":"a","\\u0074ask":"b","goal":"g","context":"c","next_step":"n"}', "invalid_json"),
        ('{"goal":NaN}', "invalid_json"),
        ('{"goal":{"x":1,"x":2}}', "invalid_json"),
        ("{}", "invalid_arguments"),
        ("[]", "invalid_arguments"),
    ],
)
def test_create_rejects_input_before_workspace(tmp_path, payload, error):
    result = run_create(tmp_path, payload)
    assert result.returncode == 2
    assert not result.stdout
    assert json.loads(result.stderr)["error"] == error
    assert not list(tmp_path.iterdir())


def test_create_preserves_chinese(tmp_path):
    args = {"task": "demo", "goal": "目标", "context": "上下文", "next_step": "继续"}
    result = run_create(tmp_path, json.dumps(args, ensure_ascii=False))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["goal"] == args["goal"]


@pytest.mark.parametrize(
    "command,minimum", [(("read", "spec", "--before"), 1), (("status", "--after"), 0)]
)
def test_invalid_cursor_leaves_project_empty(tmp_path, command, minimum):
    for value in (minimum - 1, 2**53):
        assert cli(tmp_path, *command, str(value), code=2) == ""
        assert not list(tmp_path.iterdir())


def test_status_cursor_bounds(tmp_path, team):
    first = json.loads(cli(tmp_path, "status", "--after", "0"))
    assert {item["task"] for item in first["tasks"]} == {"spec", "impl"}
    maximum = 2**53 - 1
    last = json.loads(cli(tmp_path, "status", "--after", str(maximum)))
    assert last["cursor"] == maximum
    assert last["tasks"] == []
