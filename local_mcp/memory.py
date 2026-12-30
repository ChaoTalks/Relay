"""Owner-controlled, portable working notes. No transport, implicit sharing or MCP writes."""

import fcntl
import json
import os
import re
import stat
import sys
from contextlib import closing, contextmanager, nullcontext
from types import SimpleNamespace

from local_mcp import muse
from local_mcp.server import KEY, SPECS, valid
from local_mcp.store import SPACE, Board, Problem, content_id

FORMAT = "relay-memory-v1"
CURRENT = "relay-current"
LIMIT = 64 * 1024
MAX_PARENTS = 256
HASH = re.compile("[a-f0-9]{64}")
FIELDS = {field for field, _ in muse.FIELDS}


@contextmanager
def note_lock(board, name):
    """Serialize local mutations and outgoing publication, never other notes or downloads."""
    # Keep a stable inode across processes. Acquire before starting any SQLite transaction.
    path = board.root / SPACE / f"memory-{content_id(name)}.lock"
    try:
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    except OSError as exc:
        raise Problem("memory_lock_unavailable") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
            raise Problem("memory_lock_unavailable")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
        except OSError as exc:
            raise Problem("memory_lock_unavailable") from exc
        yield
    finally:
        os.close(fd)


def _validate(name, packet):
    if (
        not isinstance(packet, dict)
        or set(packet) != {"format", "name", "parents", "brief", "revision"}
        or packet["format"] != FORMAT
        or packet["name"] != name
    ):
        raise Problem("invalid_memory")
    parents, brief = packet["parents"], packet["brief"]
    if (
        not isinstance(parents, list)
        or len(parents) > MAX_PARENTS
        or not all(isinstance(p, str) and HASH.fullmatch(p) for p in parents)
        or len(set(parents)) != len(parents)
        or not isinstance(brief, dict)
        or set(brief) != FIELDS
    ):
        raise Problem("invalid_memory")
    _, props, required = SPECS["work_create"]
    for k, v in brief.items():
        if k not in required and v == "":
            continue
        if not valid(v, props[k]) or muse.SENSITIVE.search(v):
            raise Problem("invalid_memory_field", field=k)
    if packet["revision"] != content_id({k: v for k, v in packet.items() if k != "revision"}):
        raise Problem("memory_checksum_mismatch")
    return packet


def _unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise Problem("duplicate_json_key")
    return dict(pairs)


def _decode(raw):
    if len(raw) > LIMIT:
        raise Problem("memory_too_large")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError) as exc:
        raise Problem("invalid_memory") from exc


def _read(name, raw):
    return _validate(name, _decode(raw))


def _shareable_brief(board, task):
    db = board.db
    if (
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='relay_jobs'"
        ).fetchone()
        and db.execute(
            "SELECT 1 FROM relay_jobs WHERE task=? AND intent='private'", (task,)
        ).fetchone()
    ):
        raise Problem("private_task")
    source = muse._source(board, task)
    muse._brief(source, connector=True)  # Same disclosure checks as a handoff, including filenames.
    return {k: source[k] for k in sorted(FIELDS)}


def _capture(name, brief, current, *, new_links=False):
    # Changing the active offers invalidates a stale reader even with identical text.
    if current and current["brief"] == brief and not new_links:
        return current
    parents = current["parents"] + [current["revision"]] if current else []
    return make_packet(name, brief, parents)


def make_packet(name, brief, parents):
    if len(parents) > MAX_PARENTS:
        raise Problem("memory_history_full")
    packet = {"format": FORMAT, "name": name, "parents": parents, "brief": brief}
    return _validate(name, packet | {"revision": content_id(packet)})


def _list(db, search, *, compact=False):
    needle = search.casefold()
    items = []
    for name, body in db.execute("SELECT name,body FROM relay_memories ORDER BY name"):
        packet = _read(name, body)
        if any(needle in s.casefold() for s in (name, *packet["brief"].values())):
            item = {"name": name, "revision": packet["revision"]}
            if not compact:
                item["goal"] = packet["brief"]["goal"]
            items.append(item)
    return {"memories": items}


def _apply(board, opts, incoming=None, *, brief=None, new_links=False):
    db = board.db
    action = opts.memory_action
    if action == "list":
        return _list(db, opts.search, compact=getattr(opts, "compact", False))
    name = opts.name
    if action in ("conflicts", "resolve"):
        from local_mcp.memory_sync import conflicts

        return conflicts(db, opts, incoming)
    current = get_packet(db, name)
    rev = current["revision"] if current else None
    guard = rev
    if not current and action == "forget":
        from local_mcp.memory_sync import conflict_state

        # A fresh receiver may have only conflicting branches and no selected snapshot.
        _, guard, _ = conflict_state(db, name)
        if guard and opts.expect != guard:
            raise Problem("memory_conflict_changed")
    if not guard and action not in ("save", "import"):
        raise Problem("memory_not_found")
    # A retried transfer may have succeeded even though the sender missed the receipt.
    if action == "import" and incoming == current:
        return {"name": name, "revision": rev, "changed": False}
    if opts.expect is not None and opts.expect != guard:
        raise Problem("memory_version_conflict")
    if action == "compare":
        brief = _shareable_brief(board, opts.task)
        return {
            "name": name,
            "revision": rev,
            "changed_fields": sorted(k for k in FIELDS if brief[k] != current["brief"][k]),
        }
    if action == "export":
        return current
    if action == "forget":
        _clear_anchor(db, name)
        db.execute("DELETE FROM relay_memories WHERE name=?", (name,))
        db.execute(
            "INSERT INTO memory_sync(name,forgotten) VALUES(?,1) ON CONFLICT(name) DO UPDATE SET forgotten=1,branches='[]'",
            (name,),
        )
        return {"name": name, "revision": rev, "changed": True}
    if action == "resume":
        # Already schema-validated. Keep revision check and creation in the same transaction.
        fields = {k: v for k, v in current["brief"].items() if v}
        board._change("work_create", {"task": opts.task, **fields}, int(board.clock()))
        return {"name": name, "revision": rev, "task": opts.task, "review_required": True}
    if action == "save":
        from local_mcp import continuity

        if brief is None:
            brief = _shareable_brief(board, opts.task)
        # A manual switch away from the group can have identical brief text.
        if name == CURRENT and opts.task and (group := continuity.load(db, rev)):
            new_links = new_links or opts.task != group["active"][0]["task"]
        incoming = _capture(name, brief, current, new_links=new_links)
    if incoming == current:
        # A different task may have the same text but different files and reply.
        # A retry without the current pin must never change the local association.
        if (
            action == "save"
            and opts.task
            and opts.expect == rev
            and _has_review_table(db, name)
            and db.execute("SELECT 1 FROM automatic_review WHERE task!=?", (opts.task,)).fetchone()
        ):
            from local_mcp.memory_recall import anchor_task

            _clear_anchor(db, name)
            anchor_task(board, incoming, opts.task)
        return {"name": name, "revision": rev, "changed": False}
    if current:
        if not opts.expect:
            raise Problem("memory_version_required")
        # A reviewed resolution can include two branches in its ancestry.
        if rev not in incoming["parents"] or not set(current["parents"]).issubset(
            incoming["parents"][: incoming["parents"].index(rev)]
        ):
            raise Problem("memory_diverged")
    store(db, incoming)
    if action == "save" and opts.task is not None:
        from local_mcp.memory_recall import anchor_task

        anchor_task(board, incoming, opts.task)
    db.execute("UPDATE memory_sync SET forgotten=0 WHERE name=? AND forgotten=1", (name,))
    return {"name": name, "revision": incoming["revision"], "changed": True}


def ensure(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS relay_memories(name TEXT PRIMARY KEY, body BLOB NOT NULL)"
    )
    db.execute("""CREATE TABLE IF NOT EXISTS memory_sync(
        name TEXT PRIMARY KEY, channel TEXT, forgotten INTEGER NOT NULL DEFAULT 0,
        branches TEXT NOT NULL DEFAULT '[]')""")


def get_packet(db, name):
    row = db.execute("SELECT body FROM relay_memories WHERE name=?", (name,)).fetchone()
    return _read(name, row[0]) if row else None


def encode(packet):
    data = json.dumps(packet, ensure_ascii=False, sort_keys=True).encode() + b"\n"
    if len(data) > LIMIT:
        raise Problem("memory_too_large")
    return data


def _has_review_table(db, name):
    return (
        name == CURRENT
        and db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='automatic_review'"
        ).fetchone()
    )


def _clear_anchor(db, name):
    if name == CURRENT:
        from local_mcp import continuity

        continuity.clear(db)
    if _has_review_table(db, name):
        db.execute("DELETE FROM automatic_review")
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_anchors'"
    ).fetchone():
        db.execute("DELETE FROM memory_anchors WHERE name=?", (name,))


def store(db, packet):
    _clear_anchor(db, packet["name"])
    db.execute(
        "INSERT OR REPLACE INTO relay_memories VALUES(?,?)", (packet["name"], encode(packet))
    )


def check_name(name):
    if not valid(name, KEY["task"]) or muse.SENSITIVE.search(name):
        raise Problem("invalid_memory_name")


def _handoff_state(db):
    row = db.execute(
        "SELECT forgotten,branches,channel FROM memory_sync WHERE name=?", (CURRENT,)
    ).fetchone()
    if row and row["forgotten"]:
        return "forgotten", False
    if row and row["branches"] != "[]":
        return "conflict", False
    return None, bool(row and row["channel"])


def pickup(root):
    """An explicit handoff, never a guess based on recency or a task mutation."""
    if not (root / SPACE / "workspace.sqlite3").exists():
        return {"status": "empty"}
    with closing(Board(root, "relay-continue", read_only=True)) as board, board.db as db:
        db.execute("BEGIN")
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_sync'"
        ).fetchone():
            return {"status": "empty"}
        return current_handoff(board)


def current_handoff(board, *, include_links=False):
    """Inspect the note and its file evidence within the caller's transaction."""
    from local_mcp import continuity, memory_recall

    db = board.db
    blocked, shared = _handoff_state(db)
    if blocked:
        return {"status": blocked}
    packet = get_packet(db, CURRENT)
    if not packet:
        return {"status": "empty"}
    result = {"name": CURRENT, "revision": packet["revision"], "shared": shared}
    if {None, "validity"} <= memory_recall._settings(db):
        memory_recall._check_files(board, [result])
        if result["validity"] != "current":
            return dict(result, status="review")
    if not shared and (group := continuity.load(db, packet["revision"])):
        try:
            items = continuity.current(board, group)
        except Problem:
            return {"status": "review", "reason": "linked_work_changed"}
        if include_links:
            result["local_work"] = items
    return dict(result, status="ready", untrusted_brief=packet["brief"])


def pause(root, opts, *, automatic=False):
    """Write the single handoff using the same lock, version and disclosure rules as save."""
    if automatic:
        from local_mcp import automatic_handoff, continuity

        if not opts.task and continuity.requested(opts):
            raise Problem("local_task_required")

    brief = None
    if opts.task is None:
        raw = sys.stdin.buffer.read(LIMIT + 1)
        if automatic and getattr(opts, "conclusion", False):
            brief = automatic_handoff.conclusion(raw)
        else:
            fields = _decode(raw)
            if not isinstance(fields, dict):
                raise Problem("invalid_memory")
            brief = {"constraints": "", "evidence": "", **fields}
        make_packet(CURRENT, brief, [])  # Reject invalid text before creating a workspace.
    elif not valid(opts.task, KEY["task"]):
        raise Problem("invalid_task")

    with closing(Board(root, "relay-pause")) as board, note_lock(board, CURRENT), board.db as db:
        db.execute("BEGIN IMMEDIATE")
        ensure(db)
        blocked, shared = _handoff_state(db)
        if blocked:
            raise Problem("memory_" + blocked)
        group = None
        if automatic:
            automatic_handoff.check_save(board, opts)
            group = continuity.prepare(board, opts, shared)
        elif shared and not opts.shared:
            raise Problem("memory_shared_confirmation_required")
        elif not shared and opts.shared:
            raise Problem("memory_not_paired")
        task = group["active"][0]["task"] if group else opts.task
        save = SimpleNamespace(memory_action="save", name=CURRENT, task=task, expect=opts.expect)
        changed = bool(group and group != continuity.load(db, opts.expect))
        result = _apply(board, save, brief=brief, new_links=changed)
        if automatic and not shared:
            if result["changed"]:
                automatic_handoff.keep_local(db, result["revision"])
            if task:
                automatic_handoff.pin_review(board, result["revision"], task)
            if group:
                continuity.store(db, result["revision"], group)
        return result


def run(root, opts):
    if opts.memory_action != "list":
        check_name(opts.name)
    if opts.memory_action in ("save", "resume", "compare") and not valid(opts.task, KEY["task"]):
        raise Problem("invalid_task")
    incoming = None
    if opts.memory_action == "import":
        incoming = _read(opts.name, sys.stdin.buffer.read(LIMIT + 1))
    elif opts.memory_action == "resolve" and opts.reviewed_brief:
        # Read before acquiring the note lock. The conflict token is checked under lock.
        incoming = _decode(sys.stdin.buffer.read(LIMIT + 1))
        if not isinstance(incoming, dict):
            raise Problem("invalid_memory")
    with closing(Board(root, "relay-memory")) as board:
        mutate = opts.memory_action in ("save", "import", "resolve", "forget")
        with note_lock(board, opts.name) if mutate else nullcontext(), board.db:
            board.db.execute("BEGIN IMMEDIATE")
            ensure(board.db)
            return _apply(board, opts, incoming)
