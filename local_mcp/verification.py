"""Project-local check receipts. Only the user CLI supplies executable arguments."""

import hashlib
import json
import os
import re
import secrets
import selectors
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from contextlib import suppress
from pathlib import Path


def _test_files(root, tests):
    """Only plain, explicit Python test files below the trusted checkout."""
    from local_mcp.store import Problem, snapshot

    if not isinstance(tests, list) or not tests:
        return False
    for name in tests:
        if not isinstance(name, str) or not re.fullmatch(
            r"(?:\w[\w-]*/)*(?:test_[\w-]+|\w[\w-]*_test)\.py", name
        ):
            return False
    try:
        return len(set(tests)) == len(tests) and all(snapshot(root, tests).values())
    except (Problem, OSError):
        return False


def _test_counts(report, tests, exit_code):
    """Require a real test result for every selected file, including mixed batches."""
    if not report.is_file() or report.is_symlink() or report.stat().st_size > 8 * 1024 * 1024:
        return "review", "missing_report", 0, 0, 0
    cases = ET.parse(report).findall(".//testcase")
    failed = skipped = 0
    for case in cases:
        # Teardown can fail after a skip. Count this testcase only once.
        if case.find("failure") is not None or case.find("error") is not None:
            failed += 1
        elif case.find("skipped") is not None:
            skipped += 1
    passed = len(cases) - skipped - failed
    if failed:
        status, reason = "failed", "test_failure"
    elif exit_code == 5 or not cases:
        status, reason = "review", "no_tests"
    elif exit_code != 0:
        status, reason = "review", "pytest_error"
    elif skipped:
        status, reason = "review", "skipped_tests"
    elif {case.get("file") for case in cases} != set(tests):
        status, reason = "review", "incomplete_selection"
    else:
        status, reason = "passed", "tests_passed"
    return status, reason, passed, failed, skipped


def run_pytest(root, tests, *, timeout=120):
    """Run trusted project tests on explicit request. Never issue a task receipt."""
    started = time.monotonic()

    def result(status, reason, passed=0, failed=0, skipped=0):
        return {
            "status": status,
            "reason": reason,
            "passed": passed,
            "failed": failed,
            "skipped": skipped,
            "elapsed_ms": round((time.monotonic() - started) * 1000),
        }

    if tests == []:
        return result("review", "no_tests")
    if type(timeout) not in (int, float) or not 0 < timeout <= 86400:
        return result("review", "invalid_timeout")
    root = Path(root).absolute()
    if root.is_symlink() or not _test_files(root, tests):
        return result("review", "invalid_test_selection")
    src = root / "src"
    paths = [str(root)]
    if src.is_dir() and not src.is_symlink():
        paths.append(str(src))
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    for key in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS"):
        env.pop(key, None)
    try:
        with tempfile.TemporaryDirectory(prefix="relay-pytest-") as tmp:
            report = Path(tmp) / "tests.xml"
            argv = [
                sys.executable,
                "-IB",
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "--rootdir=.",
                "--confcutdir=.",
                "-o",
                "addopts=",
                "-o",
                "pythonpath=" + shlex.join(paths),
                "-o",
                "junit_family=xunit1",
                "--junitxml",
                str(report),
                "--",
                *tests,
            ]
            with subprocess.Popen(
                argv,
                cwd=root,
                env=env,
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ) as proc:
                try:
                    code = proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    with suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)
                    return result("review", "timeout")
            return result(*_test_counts(report, tests, code))
    except (OSError, ET.ParseError):
        return result("review", "pytest_error")


def receipt(board, task, fingerprint):
    """Read inside the caller's transaction, including on pre-verification databases."""
    if not board.db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='local_checks'"
    ).fetchone():
        return None
    row = board.db.execute("SELECT body FROM local_checks WHERE task=?", (task,)).fetchone()
    if not row:
        return None
    result = json.loads(row[0])
    # Ownership transitions after a successful run need no retest of identical inputs.
    if result["input_digest"] != fingerprint:
        result["status"] = "stale"
    return result


def bounded_output(proc, timeout, *, strict=False):
    # Bound both memory and disk use, even when the command is very noisy.
    deadline = time.monotonic() + timeout
    tail = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise subprocess.TimeoutExpired(proc.args, timeout)
            chunk = os.read(proc.stdout.fileno(), 65536)
            if not chunk:
                break
            tail.extend(chunk)
            if strict and len(tail) > 131072:
                raise ValueError("Oversize check response")
            del tail[:-131072]
    code = proc.wait(timeout=max(0, deadline - time.monotonic()))
    return code, tail.decode("utf-8", errors="strict" if strict else "replace")


def bounded_process(root, argv, timeout, *, prompt=None, diagnostic=None):
    """Run an explicit local command without a shell. Bound the whole process group."""
    with subprocess.Popen(
        argv,
        cwd=root,
        start_new_session=True,
        stdin=subprocess.PIPE if prompt is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE if diagnostic else subprocess.DEVNULL,
        stderr=subprocess.STDOUT if diagnostic else subprocess.DEVNULL,
    ) as proc:
        try:
            if diagnostic:
                code, output = bounded_output(proc, timeout)
                if code == 1:
                    diagnostic(output)
                return code
            proc.communicate(input=prompt, timeout=timeout)
            return proc.returncode
        finally:
            # A successful launcher can also leave helpers running past verification.
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)


def run_check(board, task, argv, *, timeout=None, diagnostic=None, probe=None):
    """Publish a running marker before execution. Only the latest run can finish it."""
    from local_mcp.store import Problem

    if (
        not isinstance(argv, (list, tuple))
        or not argv
        or not argv[0]
        or any(not isinstance(arg, str) or "\0" in arg for arg in argv)
    ):
        raise Problem("invalid_check_command")
    argv = tuple(argv)
    run_id = secrets.token_hex(16)
    db = board.db
    db.execute("BEGIN IMMEDIATE")
    with db:
        before = board._view(board._get(task), int(board.clock()))
        if before["dependency_status"] != "ready":
            raise Problem("dependency_not_ready", dependency_status=before["dependency_status"])
        if not before["files"] or before["missing_files"]:
            raise Problem("verification_requires_files", missing_files=before["missing_files"])
        result = {
            "task": task,
            "version": before["version"],
            "input_digest": before["input_digest"],
            "argv_sha256": hashlib.sha256(
                json.dumps(
                    argv if probe is None else [argv, probe.fingerprint], separators=(",", ":")
                ).encode()
            ).hexdigest(),
            "started_at": board.clock(),
            "finished_at": None,
            "exit_code": None,
            "status": "running",
        }
        db.execute(
            "CREATE TABLE IF NOT EXISTS local_checks("
            "task TEXT PRIMARY KEY, run_id TEXT NOT NULL, body TEXT NOT NULL)"
        )
        db.execute(
            "INSERT OR REPLACE INTO local_checks VALUES (?,?,?)",
            (task, run_id, json.dumps(result)),
        )

    try:
        started = time.monotonic()
        if timeout is not None:
            result["exit_code"] = bounded_process(board.root, argv, timeout, diagnostic=diagnostic)
        else:
            result["exit_code"] = subprocess.run(
                argv,
                cwd=board.root,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=False,
                check=False,
            ).returncode
        if probe is not None and result["exit_code"] == 0:
            # A broken probe must never leave a green receipt in the finally block.
            result["exit_code"] = None
            current = board._view(board._get(task), int(board.clock()))
            if (
                current["version"] == result["version"]
                and current["input_digest"] == result["input_digest"]
                and current["dependency_status"] == "ready"
            ):
                remaining = timeout - (time.monotonic() - started) if timeout is not None else 300
                result["exit_code"] = 0 if probe.matches(board.root, remaining) else 1
    except OSError:
        pass  # Failed to launch. No exit code, and no exception text containing argv.
    finally:
        result.update(status="stale", finished_at=board.clock())
        db.execute("BEGIN IMMEDIATE")
        with db:
            try:
                after = board._view(board._get(task), int(board.clock()))
            except Problem:
                pass  # E.g. a file changed into a symlink. Never attest to these inputs.
            else:
                if (
                    after["version"] == result["version"]
                    and after["input_digest"] == result["input_digest"]
                    and after["dependency_status"] == "ready"
                    and not after["missing_files"]
                ):
                    result["status"] = "passed" if result["exit_code"] == 0 else "failed"
            saved = db.execute(
                "UPDATE local_checks SET body=? WHERE task=? AND run_id=?",
                (json.dumps(result), task, run_id),
            )
            if not saved.rowcount:
                result["status"] = "stale"
    return result


def _index_cases(widths, n, cases):
    from local_mcp.store import Problem

    if type(n) is not int or n < 2 or any(w <= n for w in widths) or not isinstance(cases, list):
        raise Problem("invalid_row_contract")

    lookup = {}
    for case in cases:
        if (
            not isinstance(case, list)
            or len(case) <= n
            or any(type(x) is not int or not 0 <= x <= 9999 for x in case)
            or not 1 <= case[0] <= len(widths)
            or len(case) != widths[case[0] - 1]
            or tuple(case[:n]) in lookup
        ):
            raise Problem("invalid_row_contract")
        lookup[tuple(case[:n])] = case[n:]
    return lookup


def plan_cases(widths, contract):
    """Choose one trusted example per coverage slot only when the choice is unambiguous."""
    from local_mcp.store import Problem

    if (
        not isinstance(contract, dict)
        or contract.keys() != {"input_columns", "cases", "interchangeable"}
        or type(contract["interchangeable"]) is not bool
    ):
        raise Problem("invalid_row_contract")
    lookup = _index_cases(widths, contract["input_columns"], contract["cases"])
    groups = [[] for _ in widths]
    for key, outputs in lookup.items():
        groups[key[0] - 1].append([*key, *outputs])
    unresolved = [
        i
        for i, options in enumerate(groups, 1)
        if not options or (len(options) > 1 and not contract["interchangeable"])
    ]
    if unresolved:
        return {"route": "review", "unresolved": unresolved}
    return {"route": "local", "rows": [options[0] for options in groups]}


def resolve_rows(receipt, contract):
    """Suggest new expected columns only for a complete, pinned set of legal inputs.

    The caller supplies trusted, independent examples. The worker cannot provide the
    contract, invoke code or change the status of its own review.
    """
    from local_mcp.store import Problem

    if (
        not isinstance(contract, dict)
        or contract.keys() != {"task", "version", "review", "input_columns", "cases"}
        or type(contract["version"]) is not int
        or any(contract[k] != receipt[k] for k in ("task", "version", "review"))
    ):
        raise Problem("invalid_row_contract")
    rows = receipt["rows"]
    n, cases = contract["input_columns"], contract["cases"]
    lookup = _index_cases([len(row) for row in rows], n, cases)
    unresolved = [i for i, row in enumerate(rows, 1) if row[0] != i or tuple(row[:n]) not in lookup]
    if unresolved:
        return {"route": "review", "unresolved": unresolved}
    result = [row[:n] + lookup[tuple(row[:n])] for row in rows]
    return {
        "route": "local",
        "changed": [i for i, row in enumerate(rows, 1) if row != result[i - 1]],
        "rows": result,
    }
