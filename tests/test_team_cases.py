"""Shared examples stay data. A probe must account for every selected result."""

import json
import sys
import tomllib

import pytest
import test_team_source as source

from local_mcp import team_cases, verification
from local_mcp.store import Problem

board = source.board
ROW = {"id": "missing", "input": "", "A": False, "B": ""}
PYTHON = [sys.executable, "-IB", "-c"]


def test_proposals_are_data_and_conflicts_stop_without_a_winner():
    normal = ROW | {"id": "quoted", "input": '"\n[services.bad]\n\u200b\U000e0001'}
    valid = {"cases": [ROW, normal]}
    draft = team_cases.combine({"one": valid, "two": valid})
    fragment = team_cases.fragment(draft["cases"])
    assert tomllib.loads(fragment) == {"cases": draft["cases"]}
    assert "\u200b" not in fragment and "\U000e0001" not in fragment
    for invalid in (
        valid | {"confirm": "yes"},
        {"cases": [ROW]},
        {"cases": [ROW, normal | {"input": "password: x"}]},
    ):
        result = team_cases.combine({"one": valid, "two": invalid})
        assert result == {"action": "inspect", "task": "two", "reason": "invalid_case_draft"}
    different = {"cases": [ROW | {"B": "keep"}, normal]}
    assert team_cases.combine({"one": valid, "two": different})["reason"] == "conflicting_cases"
    common = {"cases": [r | {"A": ""} for r in valid["cases"]]}
    assert (
        team_cases.combine({"one": common, "two": common})["reason"] == "indistinguishable_options"
    )


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [ROW, ROW | {"input": "x"}],
        [ROW, ROW | {"id": "other"}],
        [ROW | {"command": "anything"}],
        [ROW | {"B": True}],
        [ROW | {"A": 0}],
        [ROW | {"id": "bad id"}],
        [ROW | {"input": "token: private"}],
        [ROW | {"B": "x" * 1801}],
        [ROW | {"input": "\0"}],
        [ROW | {"id": f"t{i}", "input": str(i)} for i in range(17)],
        [ROW | {"id": f"t{i}", "input": "例" * 1700 + str(i)} for i in range(6)],
    ],
)
def test_invalid_rows(rows):
    with pytest.raises(Problem, match="invalid_acceptance_cases"):
        team_cases.validate(rows)


def test_preserve_whitespace_and_distinguish_rejection_from_empty_or_literal_false(tmp_path):
    special = "一\r\n\t 二 \u200b"
    rows = [ROW, {"id": "spacing", "input": special, "A": special, "B": "false"}]
    team_cases.validate(rows)
    assert team_cases.display(special) == '"一\\r\\n\\t 二 \\u200b"'
    assert team_cases.display(False) == "false"
    assert team_cases.display("false") == '"false"'
    prompt = team_cases.display({"text": "\u2028\ufeff\u0085示例"})
    assert len(prompt.splitlines()) == 1
    assert json.loads(prompt)["text"] == "\u2028\ufeff\u0085示例"
    code = """
import json,sys
inputs=json.load(sys.stdin)
assert set(inputs)=={'missing','spacing'}
print(json.dumps({'missing': False,'spacing': inputs['spacing']}))
"""
    probe = team_cases.Probe([*PYTHON, code], team_cases.select(rows, "A"))
    assert probe.matches(tmp_path, 3)
    probe.selected = team_cases.select(rows, "B")
    assert not probe.matches(tmp_path, 3)
    assert probe.failed == ["missing", "spacing"]


@pytest.mark.parametrize(
    "script",
    [
        "pass",
        "print('{}')",
        """print('{"missing":false,"unknown":false}')""",
        """print('{"missing":false,"missing":false}')""",
        """print('{"missing":0}')""",
        """print('{"missing":null}')""",
        """print(' '*150000+'{"missing":false}')""",
        """print('{"missing":false}');raise SystemExit(1)""",
        """import sys;sys.stdout.buffer.write(b'{"missing":"\\xff"}')""",
    ],
)
def test_malformed_response_cannot_leave_passing_receipt(board, script):
    source.create(board)
    source.check(board)
    probe = team_cases.Probe([*PYTHON, script], team_cases.select([ROW], "A"))
    with pytest.raises(Problem, match="team_probe_failed"):
        verification.run_check(board, source.TASK, [*PYTHON, "pass"], timeout=3, probe=probe)
    assert source.read(board)["check"]["status"] == "failed"


def test_timeout_is_not_an_expected_rejection(tmp_path):
    probe = team_cases.Probe([*PYTHON, "import time;time.sleep(5)"], team_cases.select([ROW], "A"))
    with pytest.raises(Problem, match="team_probe_failed"):
        probe.matches(tmp_path, 0.1)


def test_probe_does_not_replace_local_tests_or_accept_changed_files(board):
    source.create(board)
    script = """from pathlib import Path
Path("ran").touch()
print('{"missing":false}')
"""
    probe = team_cases.Probe([*PYTHON, script], team_cases.select([ROW], "A"))

    def run(cmd):
        return verification.run_check(board, source.TASK, [*PYTHON, cmd], timeout=3, probe=probe)

    assert run("raise SystemExit(1)")["status"] == "failed"
    assert not (board.root / "ran").exists()
    plain = verification.run_check(board, source.TASK, [*PYTHON, "pass"], timeout=3)
    checked = run("pass")
    assert checked["status"] == "passed" and checked["argv_sha256"] != plain["argv_sha256"]
    assert (board.root / "ran").is_file()
    assert "missing" not in json.dumps(checked)
    probe.argv = [*PYTHON, script.replace("ran", "unexpected")]
    assert run("from pathlib import Path;Path('api.py').write_text('changed')")["status"] == "stale"
    assert not (board.root / "unexpected").exists()
    probe.argv = [
        *PYTHON,
        script.replace('Path("ran").touch()', 'Path("api.py").write_text("tampered")'),
    ]
    assert run("pass")["status"] == "stale"
