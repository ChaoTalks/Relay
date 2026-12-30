"""Local, bounded Python change detection for a single review interval."""

import ast
import hashlib
import json
import os
from pathlib import Path

from local_mcp.discovery import TEST, _references
from local_mcp.store import Problem, path_key, snapshot

SKIP = {"__pycache__", "node_modules", "venv", "build", "dist", "artifacts"}


def _project(root):
    """Walk without following links or invoking Git, project code or test runners."""

    def fail(error):
        raise error

    files = {}
    seen = set()
    count = size = 0
    try:
        for folder, dirs, names, _ in os.fwalk(root, onerror=fail, follow_symlinks=False):
            count += len(dirs) + len(names)
            if count > 4096:
                raise Problem("completion_scan_limit")
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP]
            for name in names:
                if name.startswith(".") or not name.endswith(".py"):
                    continue
                path = str((Path(folder) / name).relative_to(root))
                if path_key(path) in seen or len(files) >= 512:
                    raise Problem("completion_scan_limit")
                seen.add(path_key(path))
                raw = snapshot(root, [path], contents=True)[path]
                if raw is None:
                    raise Problem("file_changing")
                size += len(raw)
                if len(raw) > 1024 * 1024 or size > 16 * 1024 * 1024:
                    raise Problem("completion_scan_limit")
                files[path] = hashlib.sha256(raw).hexdigest()
    except (OSError, Problem, RecursionError):
        # Do not include a private path in a failed automatic scan.
        raise Problem("completion_scan_unavailable") from None
    return files


def _key(path):
    return hashlib.sha256(os.fsencode(path)).hexdigest()


def _pending(db):
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='completion_start'"
    ).fetchone():
        return db.execute("SELECT * FROM completion_start WHERE id=1").fetchone()
    return None


def clear(db):
    if _pending(db):
        db.execute("DELETE FROM completion_start")


def begin(board, opts, item):
    if not item or item["phase"] != "needs_review":
        raise Problem("outstanding_review_required")
    db = board.db
    if _pending(db):
        raise Problem("completion_already_started")
    before = {_key(p): digest for p, digest in _project(board.root).items()}
    db.execute("""CREATE TABLE IF NOT EXISTS completion_start(
        id INTEGER PRIMARY KEY, revision TEXT, client TEXT, task TEXT, review TEXT, body TEXT)""")
    db.execute(
        "INSERT INTO completion_start VALUES(1,?,?,?,?,?)",
        (opts.expect, opts.client, opts.task, item["review"], json.dumps(before)),
    )
    return {"task": opts.task, "review": item["review"], "expect": opts.expect}


def _connected(root, changed):
    """Reject disjoint edits. A filename match or direct import can link a test."""
    tests = {p for p in changed if TEST.fullmatch(Path(p).name)}
    sources = changed.keys() - tests
    if not sources or not tests:
        return False
    edges = {p: set() for p in changed}
    for path, digest in changed.items():
        raw = snapshot(root, [path], contents=True)[path]
        if raw is None or hashlib.sha256(raw).hexdigest() != digest:
            return False
        tree = ast.parse(raw.decode("utf-8-sig"))
        for source in sources - {path}:
            stem = Path(source).stem
            module = source.removeprefix("src/").removesuffix(".py").replace("/", ".")
            same = Path(path).stem in (f"test_{stem}", f"{stem}_test")
            if same or _references(tree, module.removesuffix(".__init__")):
                edges[source].add(path)
                edges[path].add(source)
    reached = set()
    pending = {next(iter(tests))}
    while pending:
        path = pending.pop()
        reached.add(path)
        pending.update(edges[path] - reached)
    return reached == changed.keys()


def discover(board, opts):
    row = _pending(board.db)
    if not row or (row["revision"], row["client"], row["task"], row["review"]) != (
        opts.expect,
        opts.client,
        opts.task,
        opts.complete,
    ):
        raise Problem("completion_files_required")
    before = json.loads(row["body"])
    after = _project(board.root)
    changed = {p: digest for p, digest in after.items() if before.pop(_key(p), None) != digest}
    if not before and 2 <= len(changed) <= 8:
        try:
            if _connected(board.root, changed):
                return changed
        except (OSError, Problem, SyntaxError, ValueError, RecursionError):
            pass
    raise Problem("completion_files_required")
