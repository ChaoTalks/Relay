"""Bounded, read-only pytest discovery. Execution requires an explicit local CLI request."""

import ast
import configparser
import hashlib
import os
import re
import shlex
import sqlite3
import time
import tomllib
from contextlib import closing
from pathlib import Path

from local_mcp import verification
from local_mcp.server import invoke
from local_mcp.store import Board, Problem, content_id, snapshot

DIRECTORY = re.compile(r"\w[\w-]*(?:/\w[\w-]*)*")
TEST = re.compile(r"(?:test_[\w-]+|\w[\w-]*_test)\.py")
CONFIGS = ("pytest.ini", "pyproject.toml", "conftest.py", "setup.cfg", "tox.ini")
FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
# Keep the existing worst-case execution bound (32 sources times two matches).
MAX_SELECTED = 64


def _directories(config):
    try:
        if config["pytest.ini"] is not None:
            ini = configparser.ConfigParser(interpolation=None)
            ini.read_string(config["pytest.ini"].decode())
            paths = shlex.split(ini.get("pytest", "testpaths", fallback="tests"))
        else:
            tool = tomllib.loads((config["pyproject.toml"] or b"").decode()).get("tool", {})
            paths = tool.get("pytest", {}).get("ini_options", {}).get("testpaths", ["tests"])
            if isinstance(paths, str):
                paths = shlex.split(paths)
    except (AttributeError, configparser.Error, ValueError) as exc:
        raise Problem("invalid_test_config") from exc
    if (
        not isinstance(paths, list)
        or not 1 <= len(paths) <= 16
        or not all(isinstance(p, str) and len(p) <= 240 and DIRECTORY.fullmatch(p) for p in paths)
    ):
        raise Problem("unsupported_testpaths")
    return paths


def _files(root, paths):
    files = set()
    pending = set(paths)
    visited = set()
    count = 0
    while pending:
        name = pending.pop()
        if name in visited:
            continue
        visited.add(name)
        fd = os.open(root, FLAGS)
        try:
            for part in name.split("/"):
                child = os.open(part, FLAGS, dir_fd=fd)
                os.close(fd)
                fd = child
            with os.scandir(fd) as entries:
                for entry in entries:
                    count += 1
                    if count > 4096:
                        raise Problem("test_scan_limit")
                    if entry.name.startswith(".") or entry.name == "__pycache__":
                        continue
                    path = name + "/" + entry.name
                    if entry.is_symlink():
                        raise Problem("unsafe_test_path")
                    if entry.is_dir(follow_symlinks=False) and DIRECTORY.fullmatch(entry.name):
                        pending.add(path)
                    elif entry.name.endswith(".py"):
                        files.add(path)
                        if len(files) > 512:
                            raise Problem("test_scan_limit")
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise Problem("unsafe_test_path") from exc
        finally:
            os.close(fd)
    return sorted(files)


def _references(tree, module):
    """Count direct imports and uses of their bound names, including aliases."""
    aliases = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for part in node.names:
                if part.name == module:
                    aliases.add(part.asname or module.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and not node.level:
            for part in node.names:
                if node.module == module or f"{node.module}.{part.name}" == module:
                    aliases.add(part.asname or part.name)
    return len(aliases) + sum(isinstance(n, ast.Name) and n.id in aliases for n in ast.walk(tree))


def _scope(root, files, task):
    if not task:
        return files, None
    with closing(Board(root, "relay-discovery", read_only=True)) as board:
        view = invoke(board, "work_read", {"task": task})
    if view["dependency_status"] != "ready" or view["missing_files"] or view["changed_files"]:
        raise Problem("task_inputs_not_current")
    return view["files"], (view["version"], view["input_digest"])


def _plan(root, files, task, limit):
    scope, pin = _scope(root, files, task)
    if not 1 <= len(scope) <= 32:
        raise Problem("invalid_discovery_scope")
    state = snapshot(root, scope)
    if not all(state.values()):
        raise Problem("missing_source")
    # Both the project root and src/ are on the runner's import path.
    for source in scope:
        if source.endswith(".py"):
            other = source[4:] if source.startswith("src/") else "src/" + source
            if snapshot(root, [other])[other] is not None:
                raise Problem("ambiguous_test_import", file=source)
    config = snapshot(root, CONFIGS, contents=True)
    state.update(
        {k: hashlib.sha256(v).hexdigest() if v is not None else None for k, v in config.items()}
    )
    paths = _directories(config)
    # Pytest loads parent fixtures even when testpaths names a nested directory.
    parents = {str(p / "conftest.py") for path in paths for p in Path(path).parents if p.parts}
    state.update(snapshot(root, parents))
    tests = {}
    size = 0
    for path in _files(root, paths):
        raw = snapshot(root, [path], contents=True)[path]
        if raw is None:
            raise Problem("file_changing")
        size += len(raw)
        if size > 16 * 1024 * 1024 or len(raw) > 1024 * 1024:
            raise Problem("test_scan_limit")
        state[path] = hashlib.sha256(raw).hexdigest()
        if TEST.fullmatch(Path(path).name):
            try:
                tests[path] = ast.parse(raw.decode("utf-8-sig"))
            except (ValueError, SyntaxError, RecursionError) as exc:
                raise Problem("invalid_test_source", file=path) from exc
    matches = {}
    selected = set()
    for source in sorted(set(scope)):
        module = source.removeprefix("src/").removesuffix(".py").replace("/", ".")
        if source.endswith("/__init__.py"):
            module = module.removesuffix(".__init__")
        stem = Path(source).stem
        ranked = []
        if source.endswith(".py"):
            for path, tree in tests.items():
                same = Path(path).stem in (f"test_{stem}", f"{stem}_test")
                refs = _references(tree, module)
                if same or refs:
                    ranked.append((not same, -refs, path))
        matches[source] = [
            {"file": path, "by": "name" if not different else "import", "references": -negative}
            for different, negative, path in sorted(ranked)[:limit]
        ]
        selected.update(match["file"] for match in matches[source])
        if len(selected) > MAX_SELECTED:
            raise Problem("test_selection_limit", limit=MAX_SELECTED)
    missing = [k for k, v in matches.items() if not v]
    return {
        "route": "review" if missing else "local",
        "tests": sorted(selected),
        "matches": matches,
        "unmatched": missing,
        "snapshot": content_id([state, pin]),
        "semantic_check_required": True,
    }


def discover(root, files, *, task=None, run=False, first=False, all_matches=False):
    if bool(files) == bool(task):
        raise Problem("invalid_discovery_scope")
    if first and all_matches:
        raise Problem("conflicting_discovery_selection")
    limit = None if all_matches else (1 if first else 2)
    start = time.monotonic()
    plan = _plan(root, files, task, limit)
    plan["discovery_ms"] = round((time.monotonic() - start) * 1000, 3)
    if run and plan["route"] == "local":
        result = verification.run_pytest(root, plan["tests"])
        plan["execution"] = result
        try:
            current = _plan(root, files, task, limit)["snapshot"] == plan["snapshot"]
        except (Problem, OSError, ValueError, sqlite3.Error):
            current = False
        if not current:
            result.update(status="review", reason="inputs_changed")
        if result["status"] != "passed":
            plan["route"] = "review"
    return plan
