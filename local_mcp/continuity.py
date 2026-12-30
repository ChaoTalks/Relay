"""Local links between a checkpoint and its active review offers.

The caller owns the note transaction. No queue transitions, network or reply
text belong here. Retired IDs only prevent cycles, never select a result.
"""

import json

from local_mcp import devices, dispatch, exchange, memory
from local_mcp.store import Problem

MAX_ACTIVE = 8


def _exists(db):
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='automatic_work'"
    ).fetchone()


def clear(db):
    if _exists(db):
        db.execute("DELETE FROM automatic_work")


def load(db, revision):
    if revision and _exists(db):
        row = db.execute(
            "SELECT body FROM automatic_work WHERE id=1 AND revision=?", (revision,)
        ).fetchone()
        if row:
            return json.loads(row[0])
    return None


def store(db, revision, group):
    db.execute("""CREATE TABLE IF NOT EXISTS automatic_work(
        id INTEGER PRIMARY KEY, revision TEXT NOT NULL, body TEXT NOT NULL)""")
    db.execute(
        "INSERT OR REPLACE INTO automatic_work VALUES(1,?,?)",
        (revision, json.dumps(group, sort_keys=True)),
    )


def _inspect(board, task):
    memory.check_name(task)
    if not board.db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='relay_jobs'"
    ).fetchone():
        raise Problem("not_queued")
    row = dispatch._get(board, task)
    if not row:
        raise Problem("not_queued")
    if row["intent"] == "private" or row["status"] in ("stale", "cancelled"):
        raise Problem("inactive_review")
    link, view = exchange._current(board, task, row["offer"])
    if row["version"] != view["version"]:
        raise Problem("workspace_changed")
    if link["review"]:
        row, _, _, _ = dispatch._reply_in_snapshot(board, task)
    elif row["status"] not in ("queued", "running", "uncertain") or row["review"]:
        raise Problem("review_not_available")
    elif devices.get(board.root, row["device"], verify=False)["fingerprint"] != row["fingerprint"]:
        raise Problem("device_binding_changed")
    pin = {k: row[k] for k in ("task", "version", "offer", "fingerprint")}
    public = {k: row[k] for k in ("task", "version", "status", "review", "reason")}
    return pin, public


def current(board, group):
    """Never substitute another sibling when one of the approved inputs drifted."""
    items = []
    for expected in group["active"]:
        actual, item = _inspect(board, expected["task"])
        if expected != actual:
            raise Problem("review_binding_changed")
        items.append(item)
    return items


def requested(opts):
    return (
        getattr(opts, "split", None) is not None
        or getattr(opts, "rewrite", None) is not None
        or getattr(opts, "retry", False)
    )


def prepare(board, opts, shared):
    """Replace exactly one branch or refresh the same task. Never infer a link from text."""
    split = getattr(opts, "split", None)
    rewrite = getattr(opts, "rewrite", None)
    retry = getattr(opts, "retry", False)
    explicit = requested(opts)
    if explicit and (shared or not opts.task):
        raise Problem("local_task_required")
    if shared or not opts.task:
        return None
    group = load(board.db, opts.expect)
    if group is None and not explicit:
        return None
    source = opts.task
    memory.check_name(source)
    if group:
        active = [pin["task"] for pin in group["active"]]
        retired = group["retired"]
        if source not in active:
            raise Problem("inactive_branch")
        if split is None and rewrite is None:
            return group
    else:
        if opts.expect:
            pin = (
                memory._has_review_table(board.db, memory.CURRENT)
                and board.db.execute(
                    "SELECT offer FROM automatic_review WHERE revision=? AND task=?",
                    (opts.expect, source),
                ).fetchone()
            )
            if not pin:
                raise Problem("unrelated_handoff")
            if (pin["offer"] or retry) and _inspect(board, source)[0]["offer"] != pin["offer"]:
                raise Problem("review_binding_changed")
        memory._shareable_brief(board, source)
        active, retired = [source], []
    if split is not None and len(split) < 2:
        raise Problem("invalid_split")
    if not retry:
        children = split if split is not None else [rewrite]
        pos = active.index(source)
        active[pos : pos + 1] = children
        retired = [*retired, source]
    if (
        len(active) > MAX_ACTIVE
        or len(active) != len(set(active))
        or set(active).intersection(retired)
    ):
        raise Problem("invalid_task_links")
    return {"active": [_inspect(board, task)[0] for task in active], "retired": retired}
