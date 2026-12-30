"""CLI-only verification, including overlapping checks by separate local processes."""

import json
import os
import signal
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from local_mcp.store import Board, Problem
from local_mcp.verification import bounded_process, receipt, run_check, run_pytest

CASE = {
    "task": "case",
    "goal": "test",
    "context": "design",
    "next_step": "review",
    "files": ["api.txt"],
    "verification": "required",
}
OK = [sys.executable, "-c", "pass"]


@pytest.fixture
def board(tmp_path):
    (tmp_path / "api.txt").write_text("original")
    with closing(Board(tmp_path, "user")) as board:
        board.call("work_create", CASE)
        yield board


def current(board):
    return board.call("work_read", {"task": "case"})["input_digest"]


@pytest.mark.parametrize("diagnostic", [False, True])
def test_completed_launcher_still_cleans_up_its_own_group(tmp_path, monkeypatch, diagnostic):
    cleanup, messages = [], []
    monkeypatch.setattr(os, "killpg", lambda pid, sig: cleanup.append((pid, sig)))
    script = """
import os, sys
from pathlib import Path
assert os.getpgrp() == os.getpid()
Path("group").write_text(str(os.getpgrp()))
print("result")
sys.exit(int(sys.argv[1]))
"""
    expected = int(diagnostic)
    cmd = [sys.executable, "-IB", "-c", script, str(expected)]
    code = bounded_process(tmp_path, cmd, 5, diagnostic=messages.append if diagnostic else None)
    assert code == expected
    assert messages == (["result\n"] if diagnostic else [])
    assert cleanup == [(int((tmp_path / "group").read_text()), signal.SIGKILL)]


def test_receipt_read_only_and_bound_to_task_and_files(board, capfd):
    digest = current(board)
    board.db.execute("BEGIN")
    assert receipt(board, "case", digest) is None
    assert board.db.in_transaction
    assert not board.db.execute("SELECT 1 FROM sqlite_master WHERE name='local_checks'").fetchone()
    board.db.rollback()

    script = (
        "import sys; assert open('api.txt').read() == 'original'; "
        "assert sys.argv[1] == 'private-token; exit 1'; assert not sys.stdin.read(); "
        "print('secret-output'); print('secret-error', file=sys.stderr)"
    )
    check = run_check(board, "case", [sys.executable, "-c", script, "private-token; exit 1"])
    assert check["status"] == "passed" and check["exit_code"] == 0
    assert check["input_digest"] == digest and len(check["argv_sha256"]) == 64
    assert capfd.readouterr() == ("", "")
    stored = board.db.execute("SELECT body FROM local_checks").fetchone()[0]
    assert json.loads(stored) == check
    assert "private-token" not in stored and "secret-" not in stored

    board.db.execute("BEGIN")
    assert receipt(board, "other", digest) is None
    assert receipt(board, "case", digest) == check
    assert board.db.in_transaction
    board.db.rollback()
    board.call("work_claim", {"task": "case", "version": 1})
    board.call(
        "work_handoff",
        {
            "task": "case",
            "version": 2,
            "to": "claude",
            "context": "ok",
            "next_step": "review",
            "evidence": "tested",
        },
    )
    assert receipt(board, "case", current(board)) == check
    (board.root / "api.txt").write_text("different")
    assert receipt(board, "case", current(board))["status"] == "stale"


def test_failed_launch_and_nonzero_exit_supersede_pass(board):
    assert run_check(board, "case", OK)["status"] == "passed"
    failed = run_check(board, "case", [sys.executable, "-c", "raise SystemExit(7)"])
    assert failed["status"] == "failed" and failed["exit_code"] == 7
    missing = run_check(board, "case", ["./absent-program"])
    assert missing["status"] == "failed" and missing["exit_code"] is None
    assert receipt(board, "case", current(board)) == missing


def test_new_start_revokes_pass_and_slow_success_cannot_overwrite_failure(board, monkeypatch):
    assert run_check(board, "case", OK)["status"] == "passed"
    with closing(Board(board.root, "second")) as other:

        def overlap(argv, **kwargs):
            assert not board.db.in_transaction and not other.db.in_transaction
            assert receipt(other, "case", current(other))["status"] == "running"
            if argv[0] == "slow":
                assert run_check(other, "case", ["fast"])["status"] == "failed"
                return subprocess.CompletedProcess(argv, 0)
            return subprocess.CompletedProcess(argv, 3)

        monkeypatch.setattr(subprocess, "run", overlap)
        assert run_check(board, "case", ["slow"])["status"] == "stale"
        last = receipt(board, "case", current(board))
        assert last["status"] == "failed" and last["exit_code"] == 3


@pytest.mark.parametrize("change", ["version", "contents", "symlink"])
def test_changes_during_execution_invalidate_success(board, monkeypatch, change):
    digest = current(board)

    def mutate(argv, **kwargs):
        path = board.root / "api.txt"
        if change == "version":
            board.call("work_claim", {"task": "case", "version": 1})
        elif change == "contents":
            path.write_text("changed during execution")
        else:
            path.rename(path.with_suffix(".bak"))
            path.symlink_to("api.bak")
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(subprocess, "run", mutate)
    assert run_check(board, "case", OK)["status"] == "stale"
    assert receipt(board, "case", digest)["status"] == "stale"


def test_refuse_invalid_checks_before_launch(board, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected execution"))
    for argv in ([], "", "echo", [""], ["echo", None], ["bad\0name"]):
        with pytest.raises(Problem, match="invalid_check_command"):
            run_check(board, "case", argv)
    for files in ([], ["missing.txt"]):
        task = f"missing{len(files)}"
        board.call(
            "work_create", {**CASE, "verification": "optional", "task": task, "files": files}
        )
        with pytest.raises(Problem, match="verification_requires_files"):
            run_check(board, task, OK)
    assert not board.db.in_transaction


def test_upstream_change_invalidates_receipt_and_blocks_recheck_until_review(board):
    assert run_check(board, "case", OK)["status"] == "passed"
    (board.root / "client.txt").write_text("uses the API")
    board.call(
        "work_create", {**CASE, "task": "client", "files": ["client.txt"], "depends_on": ["case"]}
    )
    assert run_check(board, "client", OK)["status"] == "passed"
    board.call("work_claim", {"task": "case", "version": 1})
    (board.root / "api.txt").write_text("API v2")
    read = board.call("work_read", {"task": "client"})
    assert read["dependency_status"] == "blocked" and read["receipt"]["status"] == "stale"
    with pytest.raises(Problem, match="dependency_not_ready"):
        run_check(board, "client", OK)

    observed = board.call("work_read", {"task": "case"})["observed"]
    board.call("work_update", {"task": "case", "version": 2, "observed": observed})
    assert run_check(board, "case", OK)["status"] == "passed"
    read = board.call("work_read", {"task": "client"})
    assert read["dependency_status"] == "review" and read["receipt"]["status"] == "stale"
    with pytest.raises(Problem, match="dependency_not_ready"):
        run_check(board, "client", OK)
    board.call(
        "work_claim", {"task": "client", "version": 1, "accept_inputs": read["review_token"]}
    )
    assert run_check(board, "client", OK)["status"] == "passed"


def test_selected_pytest_files_only_and_no_implicit_options(tmp_path, monkeypatch, capfd):
    root = tmp_path / "project with spaces"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "src/inside_src.py").write_text("one = 1\n")
    (root / "flat.py").write_text("two = 2\n")
    (root / "tests/test_selected.py").write_text(
        "from inside_src import one\nfrom flat import two\n"
        "def test_sample():\n    print('private-output')\n    assert one + two == 3\n"
    )
    (root / "tests/another_test.py").write_text("def test_two(): pass\n")
    (root / "tests/test_unused.py").write_text("raise RuntimeError('not selected')\n")
    (root / "pytest.ini").write_text("[pytest]\naddopts = --collect-only\n")
    (root / "pytest.py").write_text("raise RuntimeError('do not run local pytest')\n")
    for key in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS"):
        monkeypatch.setenv(key, "no_such_plugin")
    report = run_pytest(root, ["tests/test_selected.py", "tests/another_test.py"])
    assert report["elapsed_ms"] > 0
    assert report == {
        "status": "passed",
        "reason": "tests_passed",
        "passed": 2,
        "failed": 0,
        "skipped": 0,
        "elapsed_ms": report["elapsed_ms"],
    }
    assert not (root / ".agent-space").exists()
    assert not (root / ".pytest_cache").exists()
    assert capfd.readouterr() == ("", "")


@pytest.mark.parametrize(
    "source,status,reason,passed,failed,skipped",
    [
        ("", "review", "no_tests", 0, 0, 0),
        ("def test_one(): assert False, 'private-note'", "failed", "test_failure", 0, 1, 0),
        ("raise RuntimeError('private-note')", "failed", "test_failure", 0, 1, 0),
        ("def test_one(): pytest.skip('private-note')", "review", "skipped_tests", 0, 0, 1),
        (
            "def test_one(): pass\ndef test_two(): pytest.xfail()",
            "review",
            "skipped_tests",
            1,
            0,
            1,
        ),
        (
            (
                "@pytest.fixture\ndef broken():\n    yield 1\n    raise ValueError\n"
                "def test_one(broken): pytest.skip()"
            ),
            "failed",
            "test_failure",
            0,
            1,
            0,
        ),
        ("import os; os._exit(0)", "review", "missing_report", 0, 0, 0),
    ],
)
def test_selected_pytest_does_not_assume_zero_exit_is_success(
    tmp_path, source, status, reason, passed, failed, skipped, capfd
):
    (tmp_path / "test_case.py").write_text("import pytest\n" + source + "\n")
    result = run_pytest(tmp_path, ["test_case.py"])
    assert (result["status"], result["reason"]) == (status, reason)
    assert (result["passed"], result["failed"], result["skipped"]) == (passed, failed, skipped)
    assert "private-note" not in json.dumps(result)
    assert capfd.readouterr() == ("", "")


def test_selected_pytest_mixed_empty_file_and_timeout(tmp_path):
    (tmp_path / "test_one.py").write_text("def test_something(): pass\n")
    (tmp_path / "test_empty.py").write_text("# not collected\n")
    partial = run_pytest(tmp_path, ["test_one.py", "test_empty.py"])
    assert partial["status"] == "review" and partial["reason"] == "incomplete_selection"
    (tmp_path / "test_slow.py").write_text("import time\ndef test_slow(): time.sleep(60)\n")
    timeout = run_pytest(tmp_path, ["test_slow.py"], timeout=0.2)
    assert timeout["status"] == "review" and timeout["reason"] == "timeout"


def test_only_regular_local_test_paths_can_launch(tmp_path, monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("unexpected execution"))
    (tmp_path / "tests").mkdir()
    good = tmp_path / "tests/test_sample.py"
    good.write_text("def test_ok(): pass\n")
    (tmp_path / "linked").symlink_to(tmp_path / "tests", target_is_directory=True)
    (tmp_path / "test_link.py").symlink_to(good)
    for selection in (
        [],
        ["tests/../test_sample.py"],
        ["tests//test_sample.py"],
        ["tests/./test_sample.py"],
        [str(good)],
        ["test_link.py"],
        ["linked/test_sample.py"],
        ["tests/test_sample.py::test_ok"],
        ["-q"],
        ["--collect-only/test_sample.py"],
        ["tests/test_sample.py", "tests/test_sample.py"],
        ["none.py"],
        ["test_missing.py"],
        [None],
        ".",
    ):
        assert run_pytest(tmp_path, selection)["status"] == "review"
    for deadline in (True, -1, 0, float("nan"), float("inf")):
        result = run_pytest(tmp_path, ["tests/test_sample.py"], timeout=deadline)
        assert result["reason"] == "invalid_timeout"
