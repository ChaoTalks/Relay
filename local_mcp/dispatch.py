"""An explicitly approved, version-pinned queue. A worker never scans unapproved tasks."""

import hashlib
import json
import math
import re
import sqlite3
import sys
import time
from collections import Counter
from contextlib import closing, contextmanager
from types import SimpleNamespace

from local_mcp import devices, exchange, planner, remote, usage, verification
from local_mcp.server import KEY, valid
from local_mcp.store import SPACE, Board, Problem

REPORT_LIMIT = 256 * 1024
WINDOW_ARGS = (
    ("slack_ms", "Time from the oldest job becoming ready to the deadline (ms)"),
    ("serial_ms", "Estimated serial time for the same work including review (ms)"),
    ("merged_ms", "Estimated merged time for the same work including review (ms)"),
    ("age_ms", "Time already spent waiting since the oldest job became ready (ms)"),
    ("window_ms", "Maximum total batching wait (ms)"),
    ("ready", "Number of compatible jobs ready now"),
    ("limit", "Batch size at which to stop waiting (at least 1)"),
)

TABLE = """CREATE TABLE IF NOT EXISTS relay_jobs(
    task TEXT PRIMARY KEY, version INTEGER NOT NULL, offer TEXT UNIQUE,
    device TEXT, fingerprint TEXT, intent TEXT NOT NULL, expected TEXT,
    status TEXT NOT NULL, review TEXT, started INTEGER, reason TEXT
)"""


def add_parser(cmd):
    sub = cmd.add_parser("queue", help="Dispatch only explicitly approved task snapshots")
    verbs = sub.add_subparsers(dest="queue_action", required=True)
    add = verbs.add_parser("add")
    add.add_argument("task")
    add.add_argument("--device")
    add.add_argument("--intent", choices=["check", "judgment", "private"], default="judgment")
    add.add_argument("--expect", help="Exact, non-secret control value kept local")
    listing = verbs.add_parser("list")
    listing.add_argument("--pending", action="store_true", help="Show only pending jobs")
    listing.add_argument("--compact", action="store_true", help="Show compact public job rows")
    receipt = verbs.add_parser(
        "receipt", help="Read one local brief and its untrusted reply offline"
    )
    selected = receipt.add_mutually_exclusive_group(required=True)
    selected.add_argument(
        "task", nargs="?", help="Source task ID from the task field in queue list"
    )
    selected.add_argument(
        "--test-device", metavar="NAME", help="Look up the built-in test by local binding"
    )
    receipt.add_argument(
        "--usage", action="store_true", help="Include the original queue measurement if available"
    )
    receipt.add_argument(
        "--evidence",
        action="store_true",
        help="Return evidence references instead of brief and reply text",
    )
    receipt.add_argument("--expect-version", type=int, help="Require this source task version")
    receipt.add_argument("--expect-review", help="Require this exact review ID")
    verbs.add_parser("cancel").add_argument("task")
    export = verbs.add_parser("usage", help="Export local queue and Codex usage for queue report")
    export.add_argument("tasks", metavar="TASK", nargs="+")
    record = verbs.add_parser(
        "record-codex", help="Link one authorized Codex CLI JSONL review from stdin to its receipt"
    )
    record.add_argument("task")
    record.add_argument("--expect-version", type=int, required=True)
    record.add_argument("--expect-review", required=True)
    report = verbs.add_parser(
        "report", help="Summarize one queue run JSON result on stdin (max 256 KiB)"
    )
    report.add_argument(
        "--inference", action="store_true", help="Show fresh token counts and warm latency"
    )
    report.add_argument(
        "--from-plan", action="store_true", help="Read the full JSON from queue plan --execute"
    )
    duplicates = report.add_mutually_exclusive_group()
    duplicates.add_argument(
        "--deduplicate",
        action="store_true",
        default=True,
        help="Count exact copies of one project's review receipts once (default)",
    )
    duplicates.add_argument(
        "--no-deduplicate",
        dest="deduplicate",
        action="store_false",
        help="Count each exported row separately, including repeated receipts",
    )
    report.add_argument(
        "--rejections", action="store_true", help="Show counts of invalid reply categories"
    )
    report.add_argument(
        "--targets",
        action="store_true",
        help="Show task IDs, versions, and review IDs for Codex reviews",
    )
    cases = verbs.add_parser("cases", help="Select complete local test cases before dispatch")
    cases.add_argument("--widths", required=True, help="One width per required coverage slot")
    rows = verbs.add_parser("rows", help="Validate a pinned reply's shape without approving it")
    rows.add_argument("task")
    rows.add_argument("--widths", required=True, help="Comma-separated row widths, e.g. 3,3,4,4")
    rows.add_argument(
        "--resolve",
        action="store_true",
        help="Suggest expected columns from a trusted, receipt-specific JSON table on stdin",
    )
    window = verbs.add_parser("window", help="Estimate remaining batch wait without queue access")
    for name, help_text in WINDOW_ARGS:
        window.add_argument(f"--{name.replace('_', '-')}", required=True, type=int, help=help_text)
    plan = verbs.add_parser("plan", help="Estimate one approved batch, dry run by default")
    plan.add_argument(
        "--explain", action="store_true", help="Show deadline capacity and review cost ceiling"
    )
    plan.add_argument(
        "--execute", action="store_true", help="Dispatch this batch only on a remote recommendation"
    )
    plan.add_argument(
        "--load-per-job", action="store_true", help="Charge model loading on every one-shot job"
    )
    plan.add_argument("--device", required=True)
    plan.add_argument("--intent", choices=["check", "judgment"], help="Restrict the batch")
    plan.add_argument("--limit", type=int, default=10, help="Maximum eligible jobs (1–128)")
    for name, help_text in (
        ("load", "Model load time, charged once per batch unless --load-per-job is set"),
        ("local", "Local Codex cost per job"),
        ("hot", "Warm remote round trip plus coordination per job"),
        ("review", "Expected validation and rework per remote job"),
        ("slack", "Remaining time for the whole batch"),
    ):
        plan.add_argument(f"--{name}-ms", required=True, type=int, help=f"{help_text} (ms)")
    runner = verbs.add_parser("run")
    runner.add_argument("--task", help="Only this task")
    runner.add_argument("--limit", type=int, default=10)
    runner.add_argument(
        "--watch", type=float, default=0, help="Poll for new approvals for up to this many seconds"
    )


@contextmanager
def _db(root):
    with closing(Board(root, "relay-queue")) as b, b.db:
        b.db.execute("BEGIN IMMEDIATE")
        b.db.execute(exchange.TABLE)
        b.db.execute(TABLE)
        yield b


def _get(b, task):
    return b.db.execute("SELECT * FROM relay_jobs WHERE task=?", (task,)).fetchone()


def _public(row):
    status = row["status"]
    route = {"review": "codex", "checked": "verified", "queued": "remote", "running": "remote"}.get(
        status, "local"
    )
    return {
        k: row[k] for k in ("task", "version", "status", "device", "intent", "review", "reason")
    } | {"route": route}


def _set(b, row, status, *, review=None, reason=None):
    b.db.execute(
        "UPDATE relay_jobs SET status=?,review=?,reason=? WHERE task=?",
        (status, review, reason, row["task"]),
    )
    return _get(b, row["task"])


def _answer(b, link):
    record = b._get(link["review"])
    if record["version"] != 1 or record["actor"] != "relay-import":
        raise Problem("review_changed")
    answer = json.loads(record["body"])["context"].partition("\n\n")[2]
    if hashlib.sha256(answer.encode()).hexdigest() != link["reply_hash"]:
        raise Problem("review_changed")
    return answer


def _outcome(row, link):
    """Classify a validated reply identically for read-only and persistent views."""
    if row["intent"] == "check" and row["expected"] == link["reply_hash"]:
        return "checked", None
    return "review", "mismatch" if row["expected"] else "independent_review"


def _refresh(b, row):
    if row["status"] in {"private", "cancelled", "stale"}:
        return row
    try:
        link, _ = exchange._current(b, row["task"], row["offer"])
        if link["review"]:
            # A reply cannot outlive its approval, even if the queue has seen it before.
            binding = devices.get(b.root, row["device"], verify=False)
            if binding["fingerprint"] != row["fingerprint"]:
                raise Problem("device_binding_changed")
            _answer(b, link)
            state, reason = _outcome(row, link)
            if row["status"] != state or row["review"] != link["review"]:
                return _set(b, row, state, review=link["review"], reason=reason)
        elif row["status"] == "running" and time.time() - row["started"] > 3700:
            return _set(b, row, "uncertain", reason="inspect_interrupted_run")
    except Problem as e:
        return _set(b, row, "stale", reason=e.details["error"])
    return row


def _add(root, opts):
    expected = None
    if opts.expect is not None:
        if opts.intent != "check" or not opts.expect.strip() or len(opts.expect) > 1800:
            raise Problem("invalid_expected_value")
        expected = hashlib.sha256(exchange.canonical_answer(opts.expect).encode()).hexdigest()
    device = None if opts.intent == "private" else opts.device
    if opts.intent != "private" and not device:
        raise Problem("device_required")
    with _db(root) as b:
        old = _get(b, opts.task)
        if old:
            if (
                expected
                and old["expected"] == hashlib.sha256(opts.expect.strip().encode()).hexdigest()
            ):
                expected = old["expected"]  # Exact retry of a pre-upgrade expectation.
            if (old["device"], old["intent"], old["expected"]) != (device, opts.intent, expected):
                raise Problem("queue_conflict")
            return _public(_refresh(b, old)) | {"created": False}
        fingerprint = devices.get(root, device, verify=False)["fingerprint"] if device else None
        _insert(b, opts.task, device, fingerprint, opts.intent, expected)
        return _public(_refresh(b, _get(b, opts.task))) | {"created": True}


def _insert(b, task, device, fingerprint, intent, expected):
    version = b._get(task)["version"]
    offer = exchange._issue(b, task)["id"] if device else None
    status = "queued" if device else "private"
    b.db.execute(
        "INSERT INTO relay_jobs VALUES (?,?,?,?,?,?,?,?,NULL,NULL,NULL)",
        (task, version, offer, device, fingerprint, intent, expected, status),
    )


SAMPLE_EXPECTED = hashlib.sha256(b"17").hexdigest()


def _sample_task(name, fingerprint):
    binding = json.dumps([name, fingerprint]).encode()
    return "relay-test-" + hashlib.sha256(binding).hexdigest()[:20]


def _check_sample(b, row, name, fingerprint):
    origin = b.db.execute(
        "SELECT actor FROM events WHERE task=? AND version=1", (row["task"],)
    ).fetchone()
    if (
        not origin
        or origin["actor"] != "relay-queue"
        or row["version"] != 1
        or row["device"] != name
        or row["fingerprint"] != fingerprint
        or row["intent"] != "check"
        or row["expected"] != SAMPLE_EXPECTED
    ):
        raise Problem("queue_conflict")


def test_handoff(root, name, fingerprint):
    """Claim only this fixed sample. Even a lost response must never trigger a retry."""
    task = _sample_task(name, fingerprint)
    with _db(root) as b:
        if devices.get(root, name, verify=False)["fingerprint"] != fingerprint:
            raise Problem("device_binding_changed")
        row = _get(b, task)
        reused = row is not None
        if reused:
            _check_sample(b, row, name, fingerprint)
            item = _public(_refresh(b, row)) | {"dispatched": False}
        else:
            # Creation, approval and claim share a write transaction. A watcher
            # cannot claim the sample and no pre-existing task can be adopted.
            b._change(
                "work_create",
                {
                    "task": task,
                    "goal": "Count all items and reply with a single integer.",
                    "context": "One group has 9 items and another has 8. How many in total?",
                    "next_step": "Reply with digits only, without explanation or punctuation.",
                },
                int(b.clock()),
            )
            _insert(b, task, name, fingerprint, "check", SAMPLE_EXPECTED)
            row = _start(b, task)
    if not reused:
        item = _process(root, row)
    matches = {"checked": True, "review": False}.get(item["status"])
    return item | {"reused": reused, "answer_matches": matches}


def _usage(b, row, link):
    """Recover the original observation, never a new dispatch or a guessed zero."""
    if not b.db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='relay_queue_usage'"
    ).fetchone():
        return None
    record = b.db.execute("SELECT * FROM relay_queue_usage WHERE task=?", (row["task"],)).fetchone()
    if record is None:
        return None
    keys = ("version", "offer", "device", "fingerprint", "review")
    if any(record[k] != row[k] for k in keys) or record["reply_hash"] != link["reply_hash"]:
        raise Problem("receipt_usage_mismatch")
    try:
        original = json.loads(record["accounting"], object_pairs_hook=remote._unique)
        if (
            not isinstance(original, dict)
            or original.keys() != {"metrics", "dispatched", "round_trip_ms", "request_bytes"}
            or original["dispatched"] is not True
            or not remote.valid_metrics(original["metrics"])
            or type(original["round_trip_ms"]) is not int
            or original["round_trip_ms"] < 0
            or type(original["request_bytes"]) is not int
            or not 0 < original["request_bytes"] <= 65536
        ):
            raise ValueError
    except (Problem, ValueError, TypeError, RecursionError) as exc:
        raise Problem("invalid_receipt_usage") from exc
    return _public(row) | original


def _read_reply(root, task, *, sample=None, for_rows=False, usage=False):
    """Read and validate one pinned reply in a local, read-only snapshot."""
    if not (root / SPACE / "workspace.sqlite3").exists():
        raise Problem("not_queued")
    with closing(Board(root, "relay-queue", read_only=True)) as b, b.db:
        b.db.execute("BEGIN")
        row, link, view, answer = _reply_in_snapshot(b, task, sample=sample, for_rows=for_rows)
        if usage:
            row = dict(row) | {"usage": _usage(b, row, link)}
        return row, link, view, answer


def _reply_in_snapshot(b, task, *, sample=None, for_rows=False):
    """Validate inside the caller's read transaction, including during automatic handoff."""
    if not b.db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='relay_jobs'"
    ).fetchone():
        raise Problem("not_queued")
    row = _get(b, task)
    if row is None:
        raise Problem("not_queued")
    if sample is not None:
        _check_sample(b, row, *sample)
    pending = row["status"] in ("queued", "running", "uncertain") and row["review"] is None
    if row["intent"] == "private" or (
        not pending and (row["status"] not in ("checked", "review") or not row["review"])
    ):
        raise Problem("review_not_available")
    if devices.get(b.root, row["device"], verify=False)["fingerprint"] != row["fingerprint"]:
        raise Problem("device_binding_changed")
    try:
        link, view = exchange._current(b, task, row["offer"])
        if (
            link["version"] != row["version"]
            or not link["review"]
            or (not pending and link["review"] != row["review"])
        ):
            raise Problem("review_not_available")
        answer = _answer(b, link)
    except Problem as exc:
        if for_rows:
            raise Problem("review_not_available") from exc
        raise
    state, reason = _outcome(row, link)
    if pending:
        # A peer can commit its reply before a queue runner records the result.
        row = dict(row) | {"status": state, "review": link["review"], "reason": reason}
    elif row["status"] != state:
        raise Problem("review_not_available")
    return row, link, view, answer


def _evidence(view, link, brief):
    """Only references to this source revision. A source check never approves its reply."""
    proof = view["receipt"]
    check = None
    if (
        proof
        and proof.get("task") == view["task"]
        and proof.get("version") == view["version"]
        and proof.get("input_digest") == link["digest"]
        and proof.get("status") in ("passed", "failed", "running")
        and isinstance(proof.get("argv_sha256"), str)
        and re.fullmatch("[0-9a-f]{64}", proof["argv_sha256"])
    ):
        check = {k: proof[k] for k in ("status", "input_digest", "argv_sha256")}

    def digest(text):
        return hashlib.sha256(text.encode()).hexdigest() if text else None

    return {
        "format": "relay-receipt-evidence-v1",
        "input_digest": link["digest"],
        "brief_sha256": digest(brief),
        "constraints_sha256": digest(view["constraints"]),
        "evidence_sha256": digest(view["evidence"]),
        "reply_sha256": link["reply_hash"],
        "source_check": check,
    }


def _receipt(root, opts):
    """Never reconcile queue state, contact a worker or guess the most recent task."""
    task, name = opts.task, opts.test_device
    sample = None
    if name is not None:
        fingerprint = devices.get(root, name, verify=False)["fingerprint"]
        task = _sample_task(name, fingerprint)
        sample = (name, fingerprint)
    try:
        usage = getattr(opts, "usage", False)
        row, link, view, answer = _read_reply(root, task, sample=sample, usage=usage)
    except Problem as error:
        if sample is None and error.details["error"] == "not_queued":
            # Don't guess a source task or disclose a different review.
            error.details["hint"] = (
                "Use the task field from queue list. The review ID identifies the reply."
            )
        raise
    for key in ("version", "review"):
        expected = getattr(opts, "expect_" + key, None)
        if expected is not None and expected != row[key]:
            raise Problem("receipt_mismatch")
    brief = exchange._packet(link, view)["brief"]
    result = _public(row)
    if getattr(opts, "evidence", False):
        result["evidence"] = _evidence(view, link, brief)
    else:
        result.update(brief=brief, untrusted_reply=answer)
    result["answer_matches"] = row["expected"] == link["reply_hash"] if row["expected"] else None
    if usage:
        result["usage"] = row["usage"]
    return result


def _export_usage(root, tasks):
    if not 1 <= len(tasks) <= 128 or not all(valid(t, KEY["task"]) for t in tasks):
        raise Problem("invalid_usage_selection")
    if not (root / SPACE / "workspace.sqlite3").exists():
        raise Problem("not_queued")
    result = {"items": [], "codex": []}
    with closing(Board(root, "relay-queue", read_only=True)) as board, board.db:
        board.db.execute("BEGIN")
        for task in dict.fromkeys(tasks):
            row, link, _, _ = _reply_in_snapshot(board, task)
            worker = _usage(board, row, link)
            if worker is None:
                raise Problem("receipt_usage_unavailable")
            result["items"].append(worker)
            result["codex"].extend(usage.load(board.db, worker))
            if len(result["items"]) + len(result["codex"]) > 128:
                raise Problem("usage_selection_too_large")
    return result


def review_pin(root, review):
    """Only meter an existing local dispatch. Other clients keep their original launcher."""
    with closing(Board(root, "relay-queue", read_only=True)) as board, board.db:
        board.db.execute("BEGIN")
        if not board.db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='relay_queue_usage' AND type='table'"
        ).fetchone():
            return None
        record = board.db.execute(
            "SELECT task,version FROM relay_queue_usage WHERE review=?", (review,)
        ).fetchone()
        if record is None:
            return None
        row, link, _, _ = _reply_in_snapshot(board, record["task"])
        if row["review"] != review or _usage(board, row, link) is None:
            raise Problem("receipt_mismatch")
        return record["task"], record["version"], review


def record_codex(root, task, version, review, counters):
    # A run might finish long after the initial read. Recheck under the write lock.
    if not (root / SPACE / "workspace.sqlite3").exists():
        raise Problem("not_queued")
    with closing(Board(root, "relay-queue")) as board, board.db:
        board.db.execute("BEGIN IMMEDIATE")
        row, link, _, _ = _reply_in_snapshot(board, task)
        if row["version"] != version or row["review"] != review:
            raise Problem("receipt_mismatch")
        if _usage(board, row, link) is None:
            raise Problem("receipt_usage_unavailable")
        entry = dict(counters, task=task, version=version, review=review)
        return {"recorded": usage.save(board.db, entry), "codex": entry}


def _start(b, task):
    b.db.execute(
        "UPDATE relay_jobs SET status='running',started=? WHERE task=?",
        (int(time.time()), task),
    )
    return _get(b, task)


def _claim(root, selected):
    with _db(root) as b:
        query = "SELECT * FROM relay_jobs WHERE status='queued'"
        if selected is not None:
            query += " AND task=?"
        row = b.db.execute(
            query + " ORDER BY rowid LIMIT 1", () if selected is None else (selected,)
        ).fetchone()
        if row is None:
            return None
        row = _refresh(b, row)
        return _start(b, row["task"]) if row["status"] == "queued" else row


def _process(root, row, *, verified=None, fits=None, single=False):
    if row["status"] != "running":
        return _public(row)
    task = row["task"]
    extra = {}
    reason = None
    checking = False
    try:
        # No SQLite write lock during fingerprint checks, SSH or inference.
        local = devices.get(root, row["device"], verify=False)
        if local["fingerprint"] != row["fingerprint"]:
            raise Problem("device_binding_changed")
        checking = True
        binding = (
            verified if verified is not None else devices.get(root, row["device"], verify=True)
        )
        checking = False
        if binding != local:
            raise Problem("device_binding_changed")
        with _db(root) as b:
            current = _refresh(b, _get(b, task))
            if current["status"] != "running":
                return _public(current)
            if fits is not None and not fits():
                # Slow post-claim checks used the budget. No brief has left the host.
                b.db.execute(
                    "UPDATE relay_jobs SET status='queued',started=NULL WHERE task=?", (task,)
                )
                return None
        receipt = remote._dispatch(
            root, SimpleNamespace(task=task, queue_device=row["device"], **binding), row["offer"]
        )
        extra = {
            k: v
            for k, v in receipt.items()
            if k in ("dispatched", "metrics", "round_trip_ms", "request_bytes")
        }
    except remote.RejectedReply as err:
        reason = err.details["error"]
        extra = err.accounting
    except (Problem, OSError) as err:
        reason = err.details["error"] if isinstance(err, Problem) else "transport_failure"
        if single and checking and reason in {"worker_failed", "worker_timeout"}:
            # This attempt only tried to inspect the device. Release its claim before
            # asking the client for SSH permission. Never retry a possibly sent brief.
            with _db(root) as b:
                current = _refresh(b, _get(b, task))
                if current["status"] != "running":
                    return _public(current)
                b.db.execute(
                    "UPDATE relay_jobs SET status='queued',started=NULL,reason=NULL WHERE task=?",
                    (task,),
                )
            raise Problem(
                "device_check_failed_before_dispatch",
                task=task,
                reason=reason,
                dispatched=False,
                hint="Check SSH permission and connectivity. Retry the same queue run --task with network access. Do not create a second task.",
            ) from err
    with _db(root) as b:
        current = _refresh(b, _get(b, task))
        if current["status"] == "running":
            blocked = reason in {"device_binding_changed", "device_changed", "device_not_found"}
            current = _set(
                b, current, "stale" if blocked else "uncertain", reason=reason or "missing_receipt"
            )
        # A concurrent reply, revocation or cancellation may have won this race.
        if current["reason"] != "invalid_reply":
            extra.pop("reply_rejection", None)
        return _public(current) | extra


def _eligible(root, opts, fingerprint):
    """Inspect only pending approvals bound to this device. No claim or live probe."""
    if not (root / SPACE / "workspace.sqlite3").exists():
        return []
    jobs = []
    with closing(Board(root, "relay-plan")) as b, b.db:
        b.db.execute("BEGIN")
        if not b.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='relay_jobs'"
        ).fetchone():
            return []
        rows = b.db.execute(
            """SELECT * FROM relay_jobs WHERE status='queued' AND device=? AND fingerprint=?
               AND intent IN ('check','judgment') ORDER BY rowid""",
            (opts.device, fingerprint),
        )
        for row in rows:
            if opts.intent and opts.intent != row["intent"]:
                continue
            try:
                link, _ = exchange._current(b, row["task"], row["offer"])
            except Problem:
                continue
            if not link["review"]:
                jobs.append(row)
                if len(jobs) == opts.limit:
                    break
    return jobs


def _claim_planned(root, selected, binding, fits):
    """Probe only the original binding, then recheck this approval inside the claim."""
    if not fits():
        raise Problem("insufficient_slack")
    if devices.get(root, selected["device"], verify=False) != binding:
        raise Problem("device_binding_changed")
    if devices._fingerprint(binding) != selected["fingerprint"]:
        raise Problem("device_changed")
    with _db(root) as b:
        task = selected["task"]
        if _get(b, task) != selected:
            raise Problem("approval_changed")
        link, _ = exchange._current(b, task, selected["offer"])
        if link["review"]:
            raise Problem("already_answered")
        if devices.get(root, selected["device"], verify=False) != binding:
            raise Problem("device_binding_changed")
        if not fits():
            raise Problem("insufficient_slack")
        return _start(b, task)


def _remote_costs(opts):
    """Split startup and per-job costs so only a shared engine amortizes loading."""
    if getattr(opts, "load_per_job", False):
        return 0, opts.load_ms + opts.hot_ms
    return opts.load_ms, opts.hot_ms


def _execute(root, opts, plan, rows, binding, start):
    """Admission guard only. An in-flight SSH call still uses the device timeout."""
    items = []
    claimed = 0
    reserved = 0
    cold, per_job = _remote_costs(opts)
    stop = plan["reason"] if plan["choice"] != "remote" else None

    def elapsed():
        return (time.monotonic_ns() - start + 999_999) // 1_000_000

    def fits():
        return elapsed() + reserved + cold + per_job + opts.review_ms <= opts.slack_ms

    for selected in rows:
        if stop:
            break
        try:
            row = _claim_planned(root, selected, binding, fits)
            claimed += 1
            item = _process(root, row, verified=binding, fits=fits)
            if item is None:
                claimed -= 1
                stop = "insufficient_slack"
                break
        except Problem as exc:
            stop = exc.details["error"]
            break
        except (OSError, sqlite3.Error):
            stop = "workspace_or_transport_error"
            break
        items.append(item)
        if item["status"] not in ("checked", "review"):
            stop = item["reason"] or item["status"]
            break
        if planner.fresh_generation(
            item.get("dispatched"), item.get("metrics", {}).get("replayed")
        ):
            cold = 0
        if item["status"] == "review":
            reserved += opts.review_ms
            if not opts.review_ms:
                stop = "unbudgeted_review"
    elapsed_ms = elapsed()
    return {
        "items": items,
        "unclaimed": plan["eligible"][claimed:],
        "claimed_without_result": plan["eligible"][len(items) : claimed],
        "pending_reviews": planner.pending_reviews(items),
        "reserved_review_ms": reserved,
        "elapsed_ms": elapsed_ms,
        "over_budget_ms": max(0, elapsed_ms + reserved - opts.slack_ms),
        "stop_reason": stop,
    }


def _plan(root, opts):
    start = time.monotonic_ns()
    costs = (opts.load_ms, opts.local_ms, opts.hot_ms, opts.review_ms, opts.slack_ms)
    if not 1 <= opts.limit <= 128 or any(not 0 <= value < 2**63 for value in costs):
        raise Problem("invalid_plan_limits")
    cold, per_job = _remote_costs(opts)
    estimates = (cold, opts.local_ms, per_job, opts.review_ms)
    binding = devices.get(root, opts.device, verify=False).copy()
    rows = _eligible(root, opts, binding["fingerprint"])
    count = len(rows)
    review_required = sum(r["intent"] == "judgment" or not r["expected"] for r in rows)
    local = count * opts.local_ms
    candidate = cold + count * (per_job + opts.review_ms) if count else 0
    choice = planner.choose(count, *estimates, opts.slack_ms)
    if not count:
        choice, reason = None, "no_eligible_jobs"
    elif review_required and not opts.review_ms:
        choice, reason = "codex", "unbudgeted_review"
    elif candidate > opts.slack_ms:
        reason = "insufficient_slack"
    elif choice == "codex":
        reason = "no_strict_saving"
    else:
        reason = "estimated_saving"
    plan = {
        "dry_run": not opts.execute,
        "device": opts.device,
        "eligible": [r["task"] for r in rows],
        "intents": dict(Counter(r["intent"] for r in rows)),
        "review_required": review_required,
        "estimated_remote_ms": candidate,
        "estimated_local_ms": local,
        "slack_ms": opts.slack_ms,
        "break_even_batch": planner.break_even(*estimates),
        "choice": choice,
        "reason": reason,
    }
    if getattr(opts, "load_per_job", False):
        plan["load_per_job"] = True
    if getattr(opts, "explain", False):
        plan["economics"] = {
            "deadline_capacity": planner.deadline_capacity(
                cold, per_job, opts.review_ms, opts.slack_ms, count
            ),
            "max_review_ms": planner.max_review_ms(
                count, cold, opts.local_ms, per_job, opts.slack_ms
            ),
        }
    if opts.execute:
        plan["execution"] = _execute(root, opts, plan, rows, binding, start)
    return plan


def _valid_review_budget(plan, items):
    # _execute reserves the same whole number of milliseconds per review job,
    # even though the pending list groups jobs by review ID.
    execution = plan["execution"]
    reserved = execution["reserved_review_ms"]
    count = sum(row.get("status") == "review" for row in items)
    if execution["stop_reason"] == "unbudgeted_review":
        if reserved or execution["claimed_without_result"]:
            return False
        if not items:
            # A required review can block the whole plan before dispatch.
            return (
                plan.get("choice") == "codex"
                and plan.get("reason") == "unbudgeted_review"
                and bool(execution["unclaimed"])
            )
        # The first unexpected mismatch stops the runner before the next claim.
        return count == 1 and items[-1].get("status") == "review"
    if not count:
        return reserved == 0
    return reserved > 0 and reserved % count == 0


def _execution_summary(plan, items):
    """A serial plan accounts for each eligible ID once, in approval order."""
    execution = plan["execution"]
    eligible, slack = plan["eligible"], plan["slack_ms"]
    missing, unclaimed = execution["claimed_without_result"], execution["unclaimed"]
    elapsed = execution["elapsed_ms"]
    reserved = execution["reserved_review_ms"]
    over = execution["over_budget_ms"]
    if (
        plan["dry_run"] is not False
        or "items" in plan
        or not isinstance(eligible, list)
        or len(eligible) > 128
        or not all(valid(k, KEY["task"]) for k in eligible)
        or len(set(eligible)) != len(eligible)
        or not isinstance(missing, list)
        or len(missing) > 1
        or not isinstance(unclaimed, list)
        or [r["task"] for r in items] + missing + unclaimed != eligible
        or execution["pending_reviews"] != planner.pending_reviews(items)
        or any(type(v) is not int or v < 0 for v in (slack, elapsed, reserved, over))
        or over != max(0, elapsed + reserved - slack)
        or not _valid_review_budget(plan, items)
        or (execution["stop_reason"] is None and (unclaimed or missing))
    ):
        raise ValueError
    return {
        "elapsed_ms": elapsed,
        "reserved_review_ms": reserved,
        "over_budget_ms": over,
        "unclaimed": len(unclaimed),
        "claimed_without_result": len(missing),
    }


def _report(
    stream, *, inference=False, from_plan=False, rejections=False, targets=False, deduplicate=True
):
    raw = stream.read(REPORT_LIMIT + 1)
    if len(raw) > REPORT_LIMIT:
        raise Problem("queue_report_too_large")
    try:
        result = json.loads(raw.decode("utf-8"), object_pairs_hook=remote._unique)
        if not isinstance(result, dict) or (not from_plan and result.keys() - {"items", "codex"}):
            raise ValueError
        source = result["execution"] if from_plan else result
        if (
            not isinstance(source, dict)
            or "items" not in source
            or (from_plan and "codex" in source)
        ):
            raise ValueError
        items = source["items"]
        codex = result.get("codex", [])
        if (
            not isinstance(items, list)
            or not isinstance(codex, list)
            or len(items) + len(codex) > 128
        ):
            raise ValueError
        for row in items:
            if (
                not isinstance(row, dict)
                or not isinstance(row.get("metrics", {}), dict)
                or (row.get("review") is not None and not valid(row["review"], KEY["task"]))
                or (
                    row.get("status") == "review"
                    and (row.get("route") != "codex" or row.get("review") is None)
                )
                or (
                    row.get("status") == "checked"
                    and (row.get("route") != "verified" or row.get("intent") != "check")
                )
            ):
                raise ValueError
        if from_plan:
            execution = _execution_summary(result, items)
        if deduplicate:
            # Validate the complete export and its reservations before dropping any copies.
            input_rows = len(items)
            items = planner.deduplicate(items)
        codex_rows = usage.checked(items, codex, deduplicate)
        if targets:
            review_targets = planner.review_targets(items)
    except (KeyError, ValueError, RecursionError) as exc:
        raise Problem("invalid_queue_report") from exc
    report = planner.report(items)
    if deduplicate:
        report["deduplication"] = {
            "input_rows": input_rows,
            "duplicate_rows": input_rows - len(items),
        }
        if codex:
            report["deduplication"].update(
                input_codex_runs=len(codex), duplicate_codex_runs=len(codex) - len(codex_rows)
            )
    if from_plan:
        report["execution"] = execution
    if inference or codex:
        report["inference"] = planner.inference_usage(items) | usage.summary(items, codex_rows)
    if rejections:
        report["rejections"] = planner.reply_rejection_counts(items)
    if targets:
        report["targets"] = review_targets
    return report


def parse_rows(text, widths=None):
    """Accept only canonical compact integer rows. Shape is not semantic verification."""
    if not isinstance(text, str) or len(text) > 1800:
        raise Problem("invalid_rows")
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise Problem("invalid_rows") from exc
    if not isinstance(data, dict) or data.keys() != {"rows"}:
        raise Problem("invalid_rows")
    rows = data["rows"]
    if (
        not isinstance(rows, list)
        or not rows
        or any(
            not isinstance(row, list)
            or not row
            or any(type(x) is not int or not 0 <= x <= 9999 for x in row)
            for row in rows
        )
        or json.dumps(data, separators=(",", ":")) != text
    ):
        raise Problem("invalid_rows")
    if widths is not None and (
        not isinstance(widths, (tuple, list))
        or any(type(width) is not int for width in widths)
        or list(widths) != [len(row) for row in rows]
    ):
        raise Problem("invalid_rows")
    return rows


def _widths(text):
    if len(text) > 1800:
        raise Problem("invalid_widths")
    parts = text.split(",")
    if not all(p.isascii() and p.isdecimal() and len(p) <= 3 and p[0] != "0" for p in parts):
        raise Problem("invalid_widths")
    widths = [int(p) for p in parts]
    # Minimum serialized size with single-digit entries, brackets and separators.
    if 10 + 2 * (sum(widths) + len(widths)) > 1800:
        raise Problem("invalid_widths")
    return widths


def _rows(root, opts):
    widths = _widths(opts.widths)
    # Reading a pipe can block. Validate the live snapshot only after all input arrives.
    resolve = getattr(opts, "resolve", False)
    contract = _row_contract(sys.stdin.buffer) if resolve else None
    row, _, _, answer = _read_reply(root, opts.task, for_rows=True)
    result = {
        "task": row["task"],
        "version": row["version"],
        "review": row["review"],
        "rows": parse_rows(answer, widths),
        "shape_valid": True,
        "semantic_check_required": True,
    }
    if resolve:
        result["resolution"] = verification.resolve_rows(result, contract)
    return result


def _row_contract(stream):
    raw = stream.read(REPORT_LIMIT + 1)
    if len(raw) > REPORT_LIMIT:
        raise Problem("invalid_row_contract")
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=remote._unique)
    except (ValueError, RecursionError, Problem) as exc:
        raise Problem("invalid_row_contract") from exc


def run(root, opts):
    action = opts.queue_action
    if action == "usage":
        return _export_usage(root, opts.tasks)
    if action == "report":
        return _report(
            sys.stdin.buffer,
            inference=getattr(opts, "inference", False),
            from_plan=getattr(opts, "from_plan", False),
            rejections=getattr(opts, "rejections", False),
            targets=getattr(opts, "targets", False),
            deduplicate=getattr(opts, "deduplicate", True),
        )
    if action == "window":
        values = {name: getattr(opts, name, None) for name, _ in WINDOW_ARGS}
        try:
            return planner.batch_window(**values)
        except ValueError as exc:
            raise Problem("invalid_window_limits") from exc
    if action == "plan":
        return _plan(root, opts)
    if getattr(opts, "task", None) is not None and not valid(opts.task, KEY["task"]):
        raise Problem("invalid_task")
    if action == "record-codex":
        return record_codex(
            root,
            opts.task,
            opts.expect_version,
            opts.expect_review,
            usage.codex_turn(sys.stdin.buffer),
        )
    if action == "receipt":
        return _receipt(root, opts)
    if action == "cases":
        decision = verification.plan_cases(_widths(opts.widths), _row_contract(sys.stdin.buffer))
        return decision | {"semantic_check_required": True}
    if action == "rows":
        return _rows(root, opts)
    if action == "add":
        return _add(root, opts)
    if action == "cancel":
        with _db(root) as b:
            row = _get(b, opts.task)
            if row is None:
                raise Problem("not_queued")
            row = _refresh(b, row)
            if row["status"] in {"queued", "running", "uncertain"}:
                b.db.execute(
                    "UPDATE relay_exchanges SET revoked=1 WHERE id=? AND review IS NULL",
                    (row["offer"],),
                )
                row = _set(b, row, "cancelled")
            return _public(row)
    if action == "list":
        with _db(root) as b:
            rows = b.db.execute("SELECT * FROM relay_jobs ORDER BY rowid").fetchall()
            items = [_public(_refresh(b, r)) for r in rows]
            if getattr(opts, "pending", False):
                pending = {"queued", "running", "uncertain", "review"}
                items = [item for item in items if item["status"] in pending]
            if getattr(opts, "compact", False):
                items = planner.compact_jobs(items)
            return {"items": items}
    if not 1 <= opts.limit <= 128 or not math.isfinite(opts.watch) or not 0 <= opts.watch <= 3600:
        raise Problem("invalid_queue_limits")
    deadline = time.monotonic() + opts.watch
    items = []
    while len(items) < opts.limit:
        if opts.watch and time.monotonic() >= deadline:
            break
        row = _claim(root, opts.task)
        if row is not None:
            items.append(_process(root, row, single=bool(opts.task and not opts.watch)))
            if opts.task:
                break
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.5, remaining))
    return {"items": items}
