"""Bind one saved note to one verified transport. No note data is sent by pairing."""

import json
import time
from contextlib import closing
from pathlib import Path

from local_mcp import memory
from local_mcp.store import SPACE, Board, Problem


def _ensure(db):
    memory.ensure(db)
    db.execute("""CREATE TABLE IF NOT EXISTS memory_pairs(
        name TEXT PRIMARY KEY, target TEXT NOT NULL, channel TEXT NOT NULL,
        observed INTEGER, state TEXT, reason TEXT, revision TEXT)""")


def _target(opts):
    if getattr(opts, "git", None) is not None:
        from local_mcp.memory_git import destination

        return json.dumps({"git": destination(opts)}, ensure_ascii=False)
    if not opts.folder or not Path(opts.folder).is_absolute():
        raise Problem("absolute_memory_folder_required")
    if (
        (opts.ssh is None) != (opts.remote_cli is None)
        or opts.ssh == ""
        or (opts.via is not None and not opts.ssh)
    ):
        raise Problem("invalid_ssh_options")
    return json.dumps([opts.folder, opts.ssh, opts.remote_cli, opts.via], ensure_ascii=False)


def _existing(db, name):
    return db.execute("SELECT * FROM memory_pairs WHERE name=?", (name,)).fetchone()


def pair(root, opts):
    from local_mcp.memory_sync import _transport

    target = _target(opts)
    with closing(Board(root, "memory-pair")) as board:
        db = board.db
        _ensure(db)
        row = _existing(db, opts.name)
        if row and row["target"] != target:
            raise Problem("memory_pair_conflict")
        # A one-shot sync can pin a channel before the first formal pairing.
        # Verify that room read-only rather than initializing a different empty repository.
        init = opts.init and row is None
        pinned = (
            init
            and getattr(opts, "git", None)
            and db.execute(
                "SELECT 1 FROM memory_sync WHERE name=? AND channel IS NOT NULL", (opts.name,)
            ).fetchone()
        )
        try:
            with _transport(root, opts, init and not pinned) as box:
                channel = box.channel
        except Problem as exc:
            if pinned and exc.details["error"] == "git_sync_not_initialized":
                raise Problem("memory_channel_changed") from None
            raise
        with memory.note_lock(board, opts.name), db:
            db.execute("BEGIN IMMEDIATE")
            row = _existing(db, opts.name)
            if row and row["target"] != target:
                raise Problem("memory_pair_conflict")
            old = db.execute(
                "SELECT channel FROM memory_sync WHERE name=?", (opts.name,)
            ).fetchone()
            if (row and row["channel"] != channel) or (
                old and old["channel"] not in (None, channel)
            ):
                raise Problem("memory_channel_changed")
            if not row:
                db.execute(
                    "INSERT INTO memory_pairs(name,target,channel) VALUES(?,?,?)",
                    (opts.name, target, channel),
                )
            # A different one-shot sync must not silently bypass the channel pin.
            db.execute(
                """INSERT INTO memory_sync(name,channel) VALUES(?,?)
                ON CONFLICT(name) DO UPDATE SET channel=excluded.channel""",
                (opts.name, channel),
            )
        return {
            "name": opts.name,
            "channel": channel,
            "changed": not bool(row),
            "transport": "git" if getattr(opts, "git", None) else "ssh" if opts.ssh else "folder",
        }


def profile(root, name):
    if not (Path(root) / SPACE / "workspace.sqlite3").exists():
        raise Problem("memory_not_paired")
    with closing(Board(root, "memory-pair", read_only=True)) as board:
        if not board.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_pairs'"
        ).fetchone():
            raise Problem("memory_not_paired")
        row = _existing(board.db, name)
        if not row:
            raise Problem("memory_not_paired")
        return dict(row)


def load(root, opts):
    if (
        any(
            getattr(opts, k, None) is not None
            for k in ("folder", "ssh", "remote_cli", "via", "git")
        )
        or opts.init
    ):
        raise Problem("paired_sync_override")
    row = profile(root, opts.name)
    target = json.loads(row["target"])
    if isinstance(target, dict) and set(target) == {"git"}:
        opts.git = target["git"]
        opts.folder = opts.ssh = opts.remote_cli = opts.via = None
    elif isinstance(target, list) and len(target) == 4:
        opts.folder, opts.ssh, opts.remote_cli, opts.via = target
    else:
        raise Problem("invalid_memory_pair")
    if _target(opts) != row["target"]:
        raise Problem("invalid_memory_pair")
    return row["channel"]


def record(root, name, channel, event):
    # No note contents, credentials or transport diagnostics are persisted here.
    with closing(Board(root, "memory-status")) as board:
        board.db.execute(
            """UPDATE memory_pairs SET observed=?,state=?,reason=?,revision=?
            WHERE name=? AND channel=?""",
            (
                int(time.time()),
                event["status"],
                event.get("reason"),
                event.get("revision"),
                name,
                channel,
            ),
        )


def service(root, opts):
    from local_mcp import memory_service

    advice = getattr(opts, "advice", False)
    if advice and opts.action != "status":
        raise Problem("advice_requires_status")
    if opts.action in ("enable", "start"):
        profile(root, opts.name)
    result = memory_service.manage(root, opts.name, opts.action)
    if opts.action == "status":
        try:
            row = profile(root, opts.name)
        except Problem as exc:
            if exc.details["error"] != "memory_not_paired":
                raise
            result["paired"] = False
        else:
            result["paired"] = True
            result["last_sync"] = {k: row[k] for k in ("observed", "state", "reason", "revision")}
        result.update(memory_service.diagnostics(result))
        if advice:
            result["advice"] = memory_service.sync_advice(result)
            last = result.get("last_sync", {})
            if last.get("reason") == "git_https_auth_required":
                result.setdefault(
                    "hint", "Sign in to Git over HTTPS as the watcher user on this device."
                )
            elif last.get("state") == "blocked":
                hint = memory_service.GIT_STARTUP_HINTS.get(last.get("reason"))
                if hint:
                    result.setdefault("hint", hint)
    return result
