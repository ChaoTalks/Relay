"""Discovery only sees disposable, local checkouts and explicit task scopes."""

import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from local_mcp import discovery
from local_mcp.store import Board, Problem

PROGRAM = Path(__file__).resolve().parents[1] / "local_mcp/pair.py"
SOURCE = "src/lib/clock.py"
TEST = "tests/test_clock.py"


def cli(root, *args, code=0):
    run = subprocess.run(
        [sys.executable, "-IB", str(PROGRAM), "--project", str(root), "discover", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert run.returncode == code, run.stderr
    return json.loads(run.stderr if code == 2 else run.stdout)


def put(root, name, body):
    target = root / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding="utf-8")


@pytest.fixture
def checkout(tmp_path):
    put(tmp_path, SOURCE, "def tick(): return 2\n")
    put(tmp_path, TEST, "from lib.clock import tick\ndef test_tick(): assert tick() == 2\n")
    return tmp_path


def test_preview_does_not_load_code_or_create_workspace(checkout):
    marker = "from pathlib import Path\nPath('executed').touch()\n"
    for name in (SOURCE, TEST, "conftest.py"):
        put(checkout, name, marker)
    before = set(checkout.rglob("*"))
    plan = cli(checkout, SOURCE)
    assert plan["route"] == "local" and plan["tests"] == [TEST]
    assert plan["semantic_check_required"] and "execution" not in plan
    assert plan["matches"][SOURCE][0]["by"] == "name"
    assert plan["snapshot"] == cli(checkout, SOURCE)["snapshot"]
    assert set(checkout.rglob("*")) == before


@pytest.mark.parametrize(
    "config,body",
    [
        ("pytest.ini", "[pytest]\ntestpaths = checks\n"),
        ("pyproject.toml", '[tool.pytest.ini_options]\ntestpaths = ["checks"]\n'),
    ],
)
def test_testpaths_import_aliases_and_name_ranking(checkout, config, body):
    put(checkout, config, body)
    put(checkout, "checks/unit/clock_test.py", "def test_boundary(): pass\n")
    put(checkout, "checks/test_api.py", "from lib import clock as c\nassert c.tick() == c.tick()")
    put(checkout, "checks/test_other.py", "import lib.clock as clock\n")
    put(checkout, "checks/test_prose.py", "# import lib.clock\n'from lib import clock'\n")
    plan = discovery.discover(checkout, [SOURCE])
    assert plan["tests"] == ["checks/test_api.py", "checks/unit/clock_test.py"]
    assert [entry["by"] for entry in plan["matches"][SOURCE]] == ["name", "import"]
    assert plan["matches"][SOURCE][1]["references"] > 1


@pytest.mark.parametrize(
    "source,statement,bound",
    [
        ("lib/__init__.py", "import lib", "lib"),
        ("lib/__init__.py", "import lib as target", "target"),
        ("outer/lib/__init__.py", "import outer.lib as target", "target"),
        ("src/lib/__init__.py", "from lib import tick as target", "target"),
        ("src/outer/lib/__init__.py", "from outer import lib as target", "target"),
    ],
)
def test_package_entry_direct_imports(tmp_path, source, statement, bound):
    put(tmp_path, source, "def tick(): pass\n")
    test = "tests/test_api.py"
    put(tmp_path, test, f"{statement}\nassert {bound}\nraise RuntimeError\n")
    before = set(tmp_path.rglob("*"))
    plan = cli(tmp_path, source)
    assert plan["route"] == "local" and plan["tests"] == [test]
    assert plan["matches"][source] == [{"file": test, "by": "import", "references": 2}]
    assert set(tmp_path.rglob("*")) == before


def test_package_entry_ignores_submodules_and_similar_names(tmp_path):
    source = "src/lib/__init__.py"
    put(tmp_path, source, "")
    put(
        tmp_path,
        "tests/test_lib.py",
        "import lib.child\nimport lib.child as c\nfrom lib.child import tick\nimport library\n",
    )
    plan = cli(tmp_path, source)
    assert plan["route"] == "review" and plan["unmatched"] == [source]
    assert plan["tests"] == []


def test_scope_uses_task_version_and_never_grants_done(checkout):
    task = {
        "task": "tick",
        "goal": "clock",
        "context": "private-note",
        "next_step": "review",
        "files": [SOURCE],
        "verification": "required",
    }
    with closing(Board(checkout, "owner")) as board:
        board.call("work_create", task)
        before = cli(checkout, "--task", "tick")
        board.call("work_claim", {"task": "tick", "version": 1})
        after = cli(checkout, "--task", "tick", "--run")
        assert "private-note" not in json.dumps(after)
        assert before["snapshot"] != after["snapshot"]
        assert after["route"] == "local" and after["execution"]["passed"] == 1
        assert board.call("work_read", {"task": "tick"})["receipt"] is None
        put(checkout, SOURCE, "def tick(): return 1\n")
        assert cli(checkout, "--task", "tick", code=2)["error"] == "task_inputs_not_current"


def test_first_runs_one_match_per_source_and_deduplicates(checkout):
    put(checkout, "src/lib/day.py", "name = 'Friday'\n")
    put(
        checkout,
        TEST,
        "from lib import day, clock\ndef test_ok(): assert day.name and clock.tick()\n",
    )
    put(checkout, "tests/test_more.py", "import lib.clock\ndef test_other(): assert False\n")
    sources = [SOURCE, "src/lib/day.py"]
    assert cli(checkout, *sources)["tests"] == [TEST, "tests/test_more.py"]
    result = cli(checkout, "--run", "--first", *sources)
    assert result["tests"] == [TEST] and result["execution"]["passed"] == 1


def test_scan_rejects_the_last_file_even_if_no_entries_follow(checkout):
    for i in range(512):
        put(checkout, f"tests/helper_{i}.py", "")
    with pytest.raises(Problem, match="test_scan_limit"):
        discovery.discover(checkout, [SOURCE])


def test_nested_testpaths_also_pins_parent_fixtures(checkout, monkeypatch):
    put(checkout, "pyproject.toml", '[tool.pytest.ini_options]\ntestpaths = "tests/unit"\n')
    put(checkout, "tests/unit/test_clock.py", "def test_clock(): pass\n")

    def change(root, tests):
        put(root, "tests/conftest.py", "# new parent fixture\n")
        return {"status": "passed"}

    monkeypatch.setattr(discovery.verification, "run_pytest", change)
    plan = discovery.discover(checkout, [SOURCE], run=True)
    assert plan["route"] == "review" and plan["execution"]["reason"] == "inputs_changed"


def test_duplicate_modules_do_not_silently_shadow_the_source(checkout):
    put(checkout, "lib/clock.py", "raise RuntimeError\n")
    result = cli(checkout, SOURCE, "--run", code=2)
    assert result["error"] == "ambiguous_test_import"


@pytest.mark.parametrize("name", [SOURCE, TEST, "tests/helpers.py", "pytest.ini", "conftest.py"])
def test_changed_inputs_invalidate_success(checkout, monkeypatch, name):
    def change(root, tests):
        assert tests == [TEST]
        put(root, name, "# changed during execution\n")
        return {"status": "passed", "reason": "tests_passed"}

    monkeypatch.setattr(discovery.verification, "run_pytest", change)
    plan = discovery.discover(checkout, [SOURCE], run=True)
    assert plan["route"] == "review"
    assert plan["execution"] == {"status": "review", "reason": "inputs_changed"}


def test_incomplete_selection_never_runs_a_partial_batch(checkout):
    put(checkout, "other.py", "import lib.clock\n")
    plan = cli(checkout, SOURCE, "other.py", "--run", code=1)
    assert plan["unmatched"] == ["other.py"] and plan["tests"] == [TEST]
    assert plan["route"] == "review" and "execution" not in plan
    assert cli(checkout, "other.py")["tests"] == []
    assert cli(checkout, code=2)["error"] == "invalid_discovery_scope"
    assert cli(checkout, SOURCE, "--task", "unknown", code=2)["error"] == "invalid_discovery_scope"


def test_cli_run_ignores_implicit_test_selection_and_reports_failure(checkout, monkeypatch):
    put(checkout, "pytest.ini", "[pytest]\naddopts = -k ignore_me --collect-only\n")
    monkeypatch.setenv("PYTEST_ADDOPTS", "--collect-only")
    put(checkout, TEST, "def test_tick(): assert False, 'private-note'\n")
    plan = cli(checkout, SOURCE, "--run", code=1)
    assert plan["route"] == "review" and plan["execution"]["failed"] == 1
    assert "private-note" not in json.dumps(plan)
    put(checkout, TEST, "# empty\n")
    assert cli(checkout, "--run", SOURCE, code=1)["execution"]["status"] == "review"


@pytest.mark.parametrize("name", ["tests/test_link.py", "tests/nested", "pytest.ini"])
def test_symlink_is_never_followed(checkout, name):
    (checkout / name).symlink_to(checkout / ("src" if name.endswith("nested") else SOURCE))
    with pytest.raises(Problem, match="unsafe_"):
        discovery.discover(checkout, [SOURCE], run=True)


@pytest.mark.parametrize("testpaths", ["../other", "/outside", "--config", "checks/*"])
def test_unbounded_testpaths_are_rejected(checkout, testpaths):
    put(checkout, "pytest.ini", "[pytest]\ntestpaths = " + testpaths)
    with pytest.raises(Problem, match="unsupported_testpaths"):
        discovery.discover(checkout, [SOURCE])


def test_all_matches_catches_low_ranked_callers_without_expanding_the_default(checkout):
    put(checkout, "src/lib/day.py", "name = 'Friday'\n")
    put(
        checkout,
        "tests/test_client.py",
        "from lib import day, clock as c\ndef test_ok(): assert day.name and c.tick()\n",
    )
    put(checkout, "tests/test_vectors.py", "import lib.clock\ndef test_hidden(): assert False\n")
    put(checkout, "tests/test_noise.py", "# import lib.clock\nraise RuntimeError\n")
    sources = [SOURCE, "src/lib/day.py"]
    default = cli(checkout, *sources)
    assert default["tests"] == ["tests/test_client.py", TEST]
    full = cli(checkout, "--all-matches", *sources)
    assert full["tests"] == [*default["tests"], "tests/test_vectors.py"]
    assert full["matches"][SOURCE][:2] == default["matches"][SOURCE]
    assert full["semantic_check_required"] and "execution" not in full
    assert full["snapshot"] == default["snapshot"]
    result = cli(checkout, "--all-matches", "--run", *sources, code=1)
    assert result["route"] == "review"
    assert result["execution"]["passed"] == 2 and result["execution"]["failed"] == 1


def test_all_matches_limit_counts_distinct_files_and_never_runs_a_subset(checkout, monkeypatch):
    put(checkout, "src/lib/day.py", "name = 'Friday'\n")
    for i in range(63):
        put(checkout, f"tests/test_match_{i}.py", "from lib import clock, day\n")
    sources = [SOURCE, "src/lib/day.py"]
    assert len(cli(checkout, "--all-matches", *sources)["tests"]) == 64
    put(checkout, "tests/test_extra.py", "import lib.day\n")
    monkeypatch.setattr(
        discovery.verification,
        "run_pytest",
        lambda *args: pytest.fail("never run a truncated selection"),
    )
    with pytest.raises(Problem, match="test_selection_limit") as error:
        discovery.discover(checkout, sources, run=True, all_matches=True)
    assert error.value.details["limit"] == 64
    assert len(cli(checkout, *sources)["tests"]) <= 4


def test_all_matches_and_first_are_mutually_exclusive(checkout):
    with pytest.raises(Problem, match="conflicting_discovery_selection"):
        discovery.discover(checkout, [SOURCE], first=True, all_matches=True)
    result = subprocess.run(
        [sys.executable, "-IB", str(PROGRAM), "discover", "--first", "--all-matches", SOURCE],
        cwd=checkout,
        check=False,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert result.returncode == 2 and not result.stdout
    assert "--first" in result.stderr and "--all-matches" in result.stderr
