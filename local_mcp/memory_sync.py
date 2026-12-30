"""Reconcile one explicitly selected note. Transports only carry immutable packets."""

import json
import math
import time
from contextlib import closing, nullcontext
from typing import Protocol

from local_mcp import memory
from local_mcp.store import Board, Problem, content_id


class Transport(Protocol):
    channel: str

    def revisions(self, name: str) -> set[str]: ...
    def read(self, name: str, revision: str) -> bytes: ...
    def put(self, name: str, revision: str, data: bytes) -> bool: ...


def _heads(packets):
    """Validate links among available snapshots. Intermediate bodies may never have synced."""
    by_id = {p["revision"]: p for p in packets}
    ancestors = set()
    for packet in by_id.values():
        earlier = set()
        for rev in packet["parents"]:
            if rev in by_id and not earlier.issuperset(by_id[rev]["parents"]):
                raise Problem("memory_invalid_history")
            earlier.add(rev)
        ancestors.update(earlier)
    return [by_id[k] for k in sorted(by_id.keys() - ancestors)]


def _history(tips):
    # Include every reviewed tip, keeping ancestors before descendants. Different
    # merges of the same forks need not have listed their sibling hashes in order.
    return list(dict.fromkeys(rev for p in tips for rev in [*p["parents"], p["revision"]]))


def _load(db, name):
    row = db.execute("SELECT * FROM memory_sync WHERE name=?", (name,)).fetchone()
    current = memory.get_packet(db, name)
    branches = [] if not row else [memory._validate(name, p) for p in json.loads(row["branches"])]
    return current, branches, row["channel"] if row else None, bool(row and row["forgotten"])


def _write(db, name, channel, branches):
    db.execute(
        "INSERT OR REPLACE INTO memory_sync(name,channel,branches) VALUES(?,?,?)",
        (name, channel, json.dumps(branches, ensure_ascii=False)),
    )


def conflict_state(db, name):
    current, branches, channel, _ = _load(db, name)
    tips = _heads(branches + ([current] if current else []))
    if len(tips) < 2:
        tips = []
    token = content_id([channel, name, [p["revision"] for p in tips]]) if tips else None
    return tips, token, channel


def conflicts(db, opts, reviewed=None):
    tips, token, channel = conflict_state(db, opts.name)
    if opts.memory_action == "conflicts":
        if getattr(opts, "compare", False):
            # The common ancestor's text may be missing. Compare tips, never infer authorship.
            fields = [
                key for key in sorted(memory.FIELDS) if len({tip["brief"][key] for tip in tips}) > 1
            ]
            versions = []
            for index, tip in enumerate(tips):
                version = {
                    "revision": tip["revision"],
                    "untrusted": {key: tip["brief"][key] for key in fields},
                }
                if len(tips) == 2:
                    version["choice"] = "AB"[index]
                versions.append(version)
            return {"name": opts.name, "token": token, "differences": fields, "tips": versions}
        if getattr(opts, "compact", False):
            tips = [{"revision": tip["revision"]} for tip in tips]
        return {"name": opts.name, "tips": tips, "token": token}
    if not token or token != opts.expect:
        raise Problem("memory_conflict_changed")
    choice = getattr(opts, "choose", None)
    if reviewed is not None:
        # Record a single approved rule without publishing an intermediate A or B.
        chosen = None
    elif choice is not None:
        if len(tips) != 2 or choice not in ("A", "B"):
            raise Problem("memory_unknown_branch")
        chosen = tips["AB".index(choice)]
    else:
        chosen = next((p for p in tips if p["revision"] == opts.take), None)
        if not chosen:
            raise Problem("memory_unknown_branch")
    if opts.name == memory.CURRENT:
        from local_mcp.automatic_handoff import check_publication

        for tip in [chosen] if chosen else tips:
            check_publication(db, tip["revision"])
    merged = memory.make_packet(opts.name, chosen["brief"] if chosen else reviewed, _history(tips))
    memory.store(db, merged)
    _write(db, opts.name, channel, [])
    return {
        "name": opts.name,
        "revision": merged["revision"],
        "chosen": chosen["revision"] if chosen else None,
    }


def _known(current, branches):
    ids = set()
    for p in branches + ([current] if current else []):
        ids.add(p["revision"])
        ids.update(p["parents"])
    return ids


def sync_once(root, name, box: Transport):
    """No SQLite write lock is held during filesystem or SSH operations."""
    with closing(Board(root, "memory-sync")) as board:
        db = board.db
        with db:
            db.execute("BEGIN IMMEDIATE")
            memory.ensure(db)
            current, branches, channel, forgotten = _load(db, name)
            if channel is not None and channel != box.channel:
                raise Problem("memory_channel_changed")
        result = {
            "name": name,
            "channel": box.channel,
            "revision": None,
            "status": "forgotten",
            "sent": 0,
            "received": 0,
            "sent_bytes": 0,
            "received_bytes": 0,
        }
        if forgotten:
            return result
        ids = box.revisions(name)
        incoming = []
        for revision in sorted(ids - _known(current, branches)):
            raw = box.read(name, revision)
            packet = memory._read(name, raw)
            if packet["revision"] != revision:
                raise Problem("memory_checksum_mismatch")
            result["received_bytes"] += len(raw)
            if result["received_bytes"] > 8 * 1024 * 1024:
                raise Problem("memory_sync_limit")
            incoming.append(packet)
        result["received"] = len(incoming)
        tips = _heads(incoming + branches + ([current] if current else []))
        if len(tips) > 32:
            raise Problem("memory_sync_limit")
        selected = tips[0] if len(tips) == 1 else current
        pending = [p for p in tips if p != selected]
        # Let forget win during a download. Once publication starts, forget must wait
        # for that one note's transfer to return. No SQLite transaction spans put().
        snapshot = (current, branches, channel, False)
        with memory.note_lock(board, name):
            if selected and selected in tips and selected["revision"] not in ids:
                if _load(db, name) != snapshot:
                    raise Problem("memory_sync_retry")
                if name == memory.CURRENT:
                    from local_mcp.automatic_handoff import check_publication

                    check_publication(db, selected["revision"])
                data = memory.encode(selected)
                if box.put(name, selected["revision"], data):
                    result.update(sent=1, sent_bytes=len(data))
            with db:
                db.execute("BEGIN IMMEDIATE")
                if _load(db, name) != snapshot:
                    raise Problem("memory_sync_retry")
                if selected != current:
                    memory.store(db, selected)
                # A failed exchange or an empty first probe must not pin a channel.
                if pending != branches or (channel is None and tips):
                    _write(db, name, box.channel, pending)
        result.update(
            status="conflict" if len(tips) > 1 else "current",
            revision=selected["revision"] if selected else None,
        )
        return result


def watch_session(root, opts):
    if getattr(opts, "git", None) is not None:
        from local_mcp.memory_git import session

        return session(root, opts)
    return nullcontext()


def _transport(root, opts, init, *, team_pin=None, repo=None):
    if repo is not None:
        return nullcontext(repo.refresh(init))
    if getattr(opts, "git", None) is not None:
        from local_mcp.memory_git import open_git

        return open_git(root, opts, init=init)
    if opts.ssh:
        from local_mcp.memory_ssh import open_ssh

        return open_ssh(
            opts.ssh,
            opts.remote_cli,
            opts.folder,
            init=init,
            via=getattr(opts, "via", None),
            team_pin=team_pin,
        )
    from local_mcp.memory_folder import open_folder

    return open_folder(root, opts.folder, init=init)


TRANSIENT = {
    "folder_unavailable",
    "folder_incomplete",
    "folder_not_initialized",
    "worker_failed",
    "worker_timeout",
    "memory_sync_retry",
    "git_sync_unavailable",
    "git_https_auth_required",
    "git_sync_not_initialized",
}


def run(root, opts, *, transfer=None):
    pin = None
    if getattr(opts, "paired", False):
        from local_mcp import memory_pair

        pin = memory_pair.load(root, opts)
    if (opts.ssh is None) != (opts.remote_cli is None) or opts.ssh == "":
        raise Problem("invalid_ssh_options")
    if opts.watch is not None and (not math.isfinite(opts.watch) or not 0 <= opts.watch <= 86400):
        raise Problem("invalid_watch")
    try:
        with watch_session(root, opts) as repo:
            return _watch(root, opts, transfer, pin, repo)
    except Problem as exc:
        # Include session startup failures when replacing a stale paired status.
        if transfer is None and pin is not None:
            memory_pair.record(
                root, opts.name, pin, {"status": "blocked", "reason": exc.details["error"]}
            )
        raise


def _watch(root, opts, transfer, pin, repo=None):
    from local_mcp import memory_pair

    start = time.monotonic()
    last = None
    last_report = None
    init = opts.init
    while True:
        try:
            with _transport(
                root, opts, init, team_pin=pin if transfer is not None else None, repo=repo
            ) as box:
                init = False
                if pin is not None and pin != box.channel:
                    raise Problem("memory_channel_changed")
                event = (transfer or sync_once)(root, opts.name, box)
        except Problem as exc:
            if opts.watch == 0 or exc.details["error"] not in TRANSIENT:
                raise
            event = {"name": opts.name, "status": "offline", "reason": exc.details["error"]}
        # Emit the first state, all transfers and transitions; silence idle polls.
        state = (event["status"], event.get("revision"), event.get("reason"))
        if state != last or event.get("sent") or event.get("received"):
            print(json.dumps(event, ensure_ascii=False), flush=True)
        if (
            transfer is None
            and pin is not None
            and (state != last or last_report is None or time.monotonic() - last_report >= 30)
        ):
            memory_pair.record(root, opts.name, pin, event)
            last_report = time.monotonic()
        last = state
        elapsed = time.monotonic() - start
        if opts.watch is not None and elapsed >= opts.watch:
            return 0 if event["status"] == "current" else 1
        delay = 2 if opts.ssh or event["status"] == "offline" else 0.5
        if repo is not None:
            delay = 5
        if opts.ssh and transfer is not None and event["status"] != "offline":
            # An idle team probe now needs just one connection instead of two.
            delay = 1
        time.sleep(delay if opts.watch is None else min(delay, opts.watch - elapsed))
