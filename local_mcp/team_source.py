"""Read a single approved local work item without copying its authority to a peer."""

import json

from local_mcp import devices, dispatch, exchange, memory, muse
from local_mcp.store import Problem


def _redacted(version, state):
    return {
        "version": version,
        "state": state,
        "digest": None,
        "goal": "",
        "context": "",
        "evidence": "",
        "queue": None,
        "check": None,
        "reply": None,
    }


def _reply(view, link, status, text):
    if link["digest"] != view["input_digest"] or muse.reply_rejection(text):
        return "stale", None
    memory.check_name(link["review"])
    # A valid reply may still mention a bare filename from the sender's workspace.
    muse._brief(view | {"context": text}, connector=True)
    return status, {"review": link["review"], "status": status, "text": text}


def _queue(board, view, job):
    """Check the approved offer and answer without refreshing or dispatching the queue."""
    task = view["task"]
    try:
        if job is None:
            # Folder handoffs use the same exchange without a device queue or control value.
            offer = exchange._get(board, task)
            if not offer or offer["version"] != view["version"]:
                return None, None
            link, _ = exchange._current(board, task, offer["id"])
            if not link["review"]:
                return "queued", None
            return _reply(view, link, "review", dispatch._answer(board, link))
        if job["status"] in ("cancelled", "stale"):
            return job["status"], None
        link, _ = exchange._current(board, task, job["offer"])
        if not link["review"] and job["status"] in ("queued", "running", "uncertain"):
            binding = devices.get(board.root, job["device"], verify=False)
            if binding["fingerprint"] != job["fingerprint"]:
                return "stale", None
            return job["status"], None
        # A late reply can exist before the queue runner has updated the job.
        row, link, _, text = dispatch._reply_in_snapshot(board, task)
        return _reply(view, link, row["status"], text)
    except Problem:
        return "stale", None


def _evidence(board, view, base_version):
    if base_version is None:
        return view["evidence"]
    # Claims and releases advance the timestamp without replacing older evidence.
    if view["version"] <= base_version:
        return ""
    before = board.db.execute(
        "SELECT body FROM events WHERE task=? AND version=?",
        (view["task"], base_version),
    ).fetchone()
    if before and json.loads(before["body"])["evidence"] == view["evidence"]:
        return ""
    return view["evidence"]


def run_id(board, task):
    """Identify the run even when two checks start within the same clock tick."""
    if not board.db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='local_checks'"
    ).fetchone():
        return None
    row = board.db.execute("SELECT run_id FROM local_checks WHERE task=?", (task,)).fetchone()
    return row[0] if row else None


def capture(board, task, *, base_version=None, base_run=None):
    """Project a task in the caller's transaction. A rebase requires a new local check."""
    memory.check_name(task)
    version = board._get(task)["version"]
    # A reply is visible only through its still-valid source offer, even after reassignment.
    if board.db.execute(
        "SELECT 1 FROM events WHERE task=? AND version=1 AND actor IN ('relay-import','local-import')",
        (task,),
    ).fetchone():
        return _redacted(version, "withdrawn")
    job = None
    if board.db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='relay_jobs'"
    ).fetchone():
        job = dispatch._get(board, task)
        if job and job["intent"] == "private":
            return _redacted(version, "withdrawn")
    try:
        view = muse._source(board, task)
        muse._brief(view, connector=True)
    except Problem as exc:
        state = "withdrawn" if exc.details["error"] == "muse_sensitive_text" else "blocked"
        return _redacted(version, state)
    check = view["receipt"]
    if check and check["input_digest"] != view["input_digest"]:
        check = None
    if base_version is not None and (
        not check or check["status"] != "passed" or run_id(board, task) == base_run
    ):
        return _redacted(version, "blocked")

    # An old offer may receive a late answer even after the local check has passed.
    if base_version is not None and (
        view["version"] <= base_version
        or view["action"] not in {"work_create", "work_update", "work_handoff"}
    ):
        queue, reply = None, None
    else:
        # A historical device job does not own a newer, independent folder offer.
        if job and job["version"] != version:
            job = None
        queue, reply = _queue(board, view, job)
    return {
        "version": version,
        "state": view["state"],
        "digest": view["input_digest"],
        "goal": view["goal"],
        "context": view["context"],
        "evidence": _evidence(board, view, base_version),
        "queue": queue,
        "check": {k: check[k] for k in ("status", "input_digest", "argv_sha256")}
        if check
        else None,
        "reply": reply,
    }
