"""Temporary clones compose reviewed branches without touching developer work."""

import shutil
import subprocess
import sys

import pytest

from local_mcp.store import Problem
from local_mcp.team_merge import assembled, assembled_trees, captured_check, merged

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="Git CLI required")


def git(root, *args):
    return (
        subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=root)
        .decode()
        .strip()
    )


def commit(root):
    git(root, "add", "-A")
    git(root, "-c", "user.name=Test", "-c", "user.email=t@localhost", "commit", "-qm", "patch")
    return git(root, "rev-parse", "HEAD")


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "source"
    root.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "global.gitconfig"))
    git(root, "init", "-q", "-b", "main")
    (root / "tests").mkdir()
    for name in ("client one", "client two", "tests/test_cli.py", "pyproject.toml"):
        (root / name).write_text("original")
    (root / ".gitattributes").write_text("client* filter=untrusted\n")
    return root, commit(root)


def sibling(root, branch, name):
    git(root, "checkout", "-qb", branch, "main")
    (root / name).write_text(branch)
    return commit(root)


def test_compose_exact_blobs_from_disjoint_siblings(project, monkeypatch):
    root, base = project
    first = sibling(root, "first", "client one")
    second = sibling(root, "second", "client two")
    git(root, "checkout", "-q", "main")
    (root / "client two").write_text("uncommitted")
    git(root, "add", "--", "client two")
    index = (root / ".git/index").read_bytes()
    (root / "client one").write_text("working")
    (root / "private").write_text("private")
    git(root, "config", "--global", "filter.untrusted.smudge", "exit 1")
    git(root, "config", "--global", "filter.untrusted.required", "true")
    monkeypatch.setenv("GIT_INDEX_FILE", str(root / "private"))
    scopes = {"one": ["client one"], "two": ["client two"]}
    with merged(root, base, {"one": first, "two": second}, scopes) as repo:
        assert (repo / "client one").read_text() == "first"
        assert (repo / "client two").read_text() == "second"
        assert not (repo / "private").exists()
        assert git(repo, "remote") == ""
        assert git(repo, "rev-parse", "HEAD") == base
        assert git(repo, "branch", "--show-current") == ""
    assert not repo.exists()
    assert (root / ".git/index").read_bytes() == index
    assert (root / "client one").read_text() == "working"
    assert (root / "private").read_text() == "private"
    assert git(root, "branch", "--show-current") == "main"
    with merged(root, base, {}, scopes) as repo:
        assert (repo / "client two").read_text() == "original"


def test_conflicting_siblings_and_wrong_lineage(project):
    root, base = project
    a = sibling(root, "first", "client one")
    b = sibling(root, "second", "client one")
    scopes = {"a": ["client one"], "b": ["client one"]}
    with (
        pytest.raises(Problem, match="integration_path_conflict"),
        merged(root, base, {"a": a, "b": b}, scopes),
    ):
        pytest.fail("reached checkout")
    with pytest.raises(Problem, match="git_base_changed"), merged(root, a, {"b": b}, scopes):
        pytest.fail("reached checkout")
    with pytest.raises(Problem, match="invalid_git_commit"), merged(root, "main", {}, {}):
        pytest.fail("reached checkout")


@pytest.fixture
def services(tmp_path):
    repos, bases, commits = {}, {}, {}
    for name in ("client", "exporter"):
        repo = repos[name] = tmp_path / name
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        source = repo / "client.py"
        source.write_text("original " + name)
        bases[name] = commit(repo)
        commits[name] = sibling(repo, "adapt-" + name, source.name)
        source.write_text("unfinished local edit")
    return repos, bases, commits, {name: ["client.py"] for name in repos}


def test_assembled_independent_bases_and_one_branch_removed(project, services):
    repos, bases, commits, scopes = services
    assert bases["client"] != bases["exporter"]
    with assembled(*project, *services) as checkout:
        mounts = checkout / "services"
        for name in repos:
            child = mounts / name
            assert git(child, "rev-parse", "HEAD") == bases[name]
            assert git(child, "remote") == ""
            assert not child.is_symlink()
            assert (child / "client.py").read_text() == "adapt-" + name
        before = assembled_trees(checkout, repos)
        assert before == {
            "integration": git(project[0], "rev-parse", "HEAD^{tree}"),
            **{k: git(r, "rev-parse", commits[k] + "^{tree}") for k, r in repos.items()},
        }
        (mounts / "client" / "client.py").write_text("changed by check")
        with pytest.raises(Problem, match="integration_inputs_changed"):
            assembled_trees(checkout, repos)
    assert not checkout.exists()
    with assembled(*project, repos, bases, {"client": commits["client"]}, scopes) as again:
        assert (again / "services/exporter/client.py").read_text() == "original exporter"
        after = assembled_trees(again, repos)
        assert after == before | {"exporter": git(repos["exporter"], "rev-parse", "main^{tree}")}
    assert all((r / "client.py").read_text() == "unfinished local edit" for r in repos.values())


def test_assembly_rejects_occupied_root_and_name_aliases(project, services):
    root, base = project
    repos, bases, commits, scopes = services
    (root / "Services").write_text("reserved")
    with (
        pytest.raises(Problem, match="integration_path_conflict"),
        assembled(root, commit(root), *services),
    ):
        pytest.fail("shadowed integration input")
    for alias in ("CLIENT", "Integration", "../outside"):
        with (
            pytest.raises(Problem, match="integration_path_conflict|invalid_memory_name"),
            assembled(
                root,
                base,
                repos | {alias: root},
                bases | {alias: base},
                commits,
                scopes | {alias: []},
            ),
        ):
            pytest.fail("unsafe service root")
    with (
        pytest.raises(Problem, match="invalid_integration_config"),
        assembled(root, base, repos, bases, commits | {"extra": base}, scopes),
    ):
        pytest.fail("silently skipped a delivery")


def test_assembly_rejects_replaced_repository(project, services):
    with (
        pytest.raises(Problem, match="integration_inputs_changed"),
        assembled(*project, *services) as checkout,
    ):
        child = checkout / "services/client"
        original = child.rename(checkout / "original")
        shutil.copytree(original, child)
        assert assembled_trees(checkout, services[0])["client"]


def test_assembly_checks_for_symlinks_before_git(project, services):
    with (
        pytest.raises(Problem, match="integration_inputs_changed"),
        assembled(*project, *services) as checkout,
    ):
        child = checkout / "services/client"
        child.rename(checkout / "original")
        child.symlink_to(services[0]["client"], target_is_directory=True)
        with pytest.raises(Problem, match="integration_inputs_changed"):
            assembled_trees(checkout, services[0])


@pytest.mark.parametrize("change", ["other", "delete", "mode", "link", "test", "config"])
def test_scope_is_enforced_even_for_registered_files(project, change):
    root, base = project
    name = {"test": "tests/test_cli.py", "config": "pyproject.toml"}.get(change, "client one")
    target = root / name
    if change == "mode":
        target.chmod(0o755)
    elif change in ("delete", "link"):
        target.unlink()
        if change == "link":
            target.symlink_to("client two")
    else:
        target.write_text("changed")
    scope = ["client two"] if change == "other" else [name]
    with (
        pytest.raises(Problem, match="invalid_git_scope"),
        merged(root, base, {"a": commit(root)}, {"a": scope}),
    ):
        pytest.fail("reached checkout")


def test_approved_argv_is_quiet_and_bounded(project, monkeypatch, capfd):
    root, base = project
    for key in ("ACCESS_TOKEN", "PYTHONPATH", "SSH_AUTH_SOCK", "GIT_DIR"):
        monkeypatch.setenv(key, "do not inherit")
    script = """
import os, pathlib, sys, tempfile
assert not {'ACCESS_TOKEN', 'PYTHONPATH', 'SSH_AUTH_SOCK', 'GIT_DIR'} & os.environ.keys()
assert not list(pathlib.Path.home().iterdir())
assert sys.argv[1] == 'a; exit 0'
with tempfile.TemporaryFile() as f:
    f.write(b'temp')
pathlib.Path('scratch').touch()
print('early' + 'x' * 160000, flush=True)
print('quiet', file=sys.stderr)
sys.exit(7)
"""
    with merged(root, base, {}, {}) as repo:
        code, tail = captured_check(repo, [sys.executable, "-c", script, "a; exit 0"])
        assert code == 7
        assert len(tail) == 131072 and "early" not in tail and tail.endswith("quiet\n")
        assert (repo / "scratch").is_file()
        assert not (root / "scratch").exists()
        assert "quiet" not in str(capfd.readouterr())
        with pytest.raises(Problem, match="integration_timeout"):
            captured_check(repo, [sys.executable, "-c", "import time; time.sleep(20)"], timeout=0.1)
        with pytest.raises(Problem, match="invalid_check_command"):
            captured_check(repo, "echo test")
        with pytest.raises(Problem, match="integration_unavailable"):
            captured_check(repo, ["/does/not/exist"])
