"""Compose verified deliveries in disposable Git clones for local integration checks."""

import os
import re
import signal
import stat
import subprocess
import tempfile
from contextlib import contextmanager, suppress
from pathlib import Path

from local_mcp.memory import check_name
from local_mcp.store import Problem, path_key, snapshot
from local_mcp.team_git import _scope
from local_mcp.verification import bounded_output


def _environment(temp):
    home = Path(temp) / "home"
    home.mkdir()
    # No inherited credential, Git, Python or shell variables. Relative PATH
    # entries would let a checkout supply the executable for a local check.
    return {
        "PATH": os.pathsep.join(p for p in os.get_exec_path() if os.path.isabs(p)),
        "HOME": str(home),
        "TMPDIR": str(temp),
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "core.hooksPath",
        "GIT_CONFIG_VALUE_0": os.devnull,
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_ALLOW_PROTOCOL": "file",
        "GIT_TERMINAL_PROMPT": "0",
    }


def _git(directory, env, *args, data=b""):
    try:
        return subprocess.run(
            ["git", "--literal-pathspecs", *args],
            cwd=directory,
            env=env,
            input=data,
            capture_output=True,
            check=True,
            timeout=90,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        raise Problem("integration_git_failed") from None


def _editable(name):
    parts = path_key(name).split("/")
    return (
        not any(p in {"test", "tests", "__tests__"} or p.startswith(".") for p in parts)
        and parts[-1] not in {"conftest.py", "pyproject.toml", "setup.cfg", "pytest.ini", "tox.ini"}
        and not parts[-1].startswith("test_")
        and not parts[-1].endswith("_test.py")
    )


def _changes(repo, env, base, commits, scopes):
    seen = set()
    entries = bytearray()
    expected = {}
    for service, commit in sorted(commits.items()):
        files = scopes.get(service)
        if not isinstance(files, list):
            raise Problem("invalid_git_scope")
        _scope(files)
        lineage = _git(repo, env, "rev-list", "-1", "--parents", commit)
        if lineage.split() != [commit.encode(), base.encode()]:
            raise Problem("git_base_changed")
        delta = _git(
            repo,
            env,
            "diff-tree",
            "-r",
            "-z",
            "--raw",
            "--no-abbrev",
            "--no-commit-id",
            "--no-renames",
            "--no-ext-diff",
            "--no-textconv",
            base,
            commit,
        )
        if not delta:
            raise Problem("git_no_changes")
        fields = iter(delta.split(b"\0")[:-1])
        for header, raw in zip(fields, fields, strict=True):
            name = os.fsdecode(raw)
            old, mode, _, oid, action = header[1:].split()
            if (
                action != b"M"
                or old != mode
                or mode not in (b"100644", b"100755")
                or name not in files
                or not _editable(name)
            ):
                raise Problem("invalid_git_scope")
            key = path_key(name)
            if key in seen:
                raise Problem("integration_path_conflict")
            seen.add(key)
            entries.extend(mode + b" " + oid + b"\t" + raw + b"\0")
            expected[name] = oid
    return entries, expected


@contextmanager
def merged(root: Path, base: str, commits: dict[str, str], scopes: dict[str, list[str]]):
    """Project disjoint edits onto base. No merges, filters or hooks in the source repository."""
    for oid in (base, *commits.values()):
        if not isinstance(oid, str) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", oid):
            raise Problem("invalid_git_commit")
    with tempfile.TemporaryDirectory(prefix="relay-merge-") as temp:
        env = _environment(temp)
        repo = Path(temp) / "checkout"
        _git(
            temp,
            env,
            "clone",
            "--no-local",
            "--no-checkout",
            "--no-tags",
            "--template=",
            "--",
            str(Path(root).resolve()),
            str(repo),
        )
        _git(repo, env, "remote", "remove", "origin")
        if _git(repo, env, "cat-file", "-t", base) != b"commit\n":
            raise Problem("invalid_git_base")
        tree = _git(repo, env, "ls-tree", "-rz", base)
        if any(not row.startswith((b"100644 ", b"100755 ")) for row in tree.split(b"\0")[:-1]):
            raise Problem("invalid_git_scope")
        entries, expected = _changes(repo, env, base, commits, scopes)
        _git(repo, env, "checkout", "--detach", base)
        if entries:
            # One index update installs exact blob IDs. Never run a merge driver
            # or silently choose one side of a shared-path conflict.
            _git(repo, env, "update-index", "-z", "--index-info", data=entries)
            _git(repo, env, "checkout-index", "-f", "--", *expected)
            for name, data in snapshot(repo, expected, contents=True).items():
                if (
                    data is None
                    or _git(repo, env, "hash-object", "--stdin", data=data).strip()
                    != expected[name]
                ):
                    raise Problem("git_inputs_changed")
        yield repo


def checked_tree(checkout):
    """A check that rewrote the staged tree or tracked inputs cannot attest to it."""
    with tempfile.TemporaryDirectory(prefix="relay-tree-") as temp:
        env = _environment(temp)
        if _git(checkout, env, "diff", "--no-ext-diff", "--no-textconv", "--name-only", "-z"):
            raise Problem("integration_inputs_changed")
        return _git(checkout, env, "write-tree").strip().decode()


def _roots(checkout, names):
    roots = {"integration": checkout}
    seen = {"integration"}
    for name in names:
        check_name(name)
        if path_key(name) in seen:
            raise Problem("integration_path_conflict")
        seen.add(path_key(name))
        roots[name] = checkout / "services" / name
    return roots


def _directories(roots):
    """Reject redirected checkouts and missing Git directories before Git can walk up."""
    identities = []
    paths = [roots["integration"] / "services"]
    for root in roots.values():
        paths.extend((root, root / ".git"))
    for path in paths:
        try:
            info = path.lstat()
        except OSError:
            raise Problem("integration_inputs_changed") from None
        if not stat.S_ISDIR(info.st_mode):
            raise Problem("integration_inputs_changed")
        identities.append((info.st_dev, info.st_ino))
    return identities


@contextmanager
def assembled(root, base, repos, bases, commits, scopes):
    """Run trusted base tests with services/<task> pinned to a delivery or its base."""
    if (
        not repos
        or repos.keys() != bases.keys()
        or repos.keys() != scopes.keys()
        or not commits.keys() <= repos.keys()
    ):
        raise Problem("invalid_integration_config")
    with merged(root, base, {}, {}) as checkout:
        roots = _roots(checkout, repos)
        if any(path_key(p.name) == "services" for p in checkout.iterdir()):
            raise Problem("integration_path_conflict")
        (checkout / "services").mkdir(mode=0o700)
        for name, repo in repos.items():
            changes = {name: commits[name]} if name in commits else {}
            with merged(repo, bases[name], changes, scopes) as child:
                # Move only disposable clones. No source path or link is exposed to the test.
                try:
                    child.rename(roots[name])
                except OSError:
                    raise Problem("integration_path_conflict") from None
        identities = _directories(roots)
        yield checkout
        if _directories(roots) != identities:
            raise Problem("integration_inputs_changed")


def assembled_trees(checkout, names):
    """Compare all tracked inputs, even when different services use the same file names."""
    roots = _roots(checkout, names)
    _directories(roots)
    return {name: checked_tree(root) for name, root in roots.items()}


def captured_check(checkout, argv, timeout=300, *, stdin=None) -> tuple[int, str]:
    """Run locally approved argv without a shell or logs. This is not an OS sandbox."""
    if (
        not isinstance(argv, (list, tuple))
        or not argv
        or not argv[0]
        or any(not isinstance(s, str) or "\0" in s for s in argv)
    ):
        raise Problem("invalid_check_command")
    if type(timeout) not in (int, float) or not 0 < timeout <= 86400:
        raise Problem("invalid_check_timeout")
    try:
        with (
            tempfile.TemporaryDirectory(prefix="relay-check-") as temp,
            subprocess.Popen(
                argv,
                cwd=checkout,
                env=_environment(temp),
                start_new_session=True,
                stdin=stdin if stdin is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL if stdin is not None else subprocess.STDOUT,
            ) as proc,
        ):
            try:
                return bounded_output(proc, timeout, strict=stdin is not None)
            finally:
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
    except subprocess.TimeoutExpired:
        raise Problem("integration_timeout") from None
    except OSError:
        raise Problem("integration_unavailable") from None
