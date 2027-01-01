"""Local accounting for pinned queue replies and independent Codex reviews."""

import hashlib
import json
import re

from local_mcp import planner, remote
from local_mcp.server import REV, valid
from local_mcp.store import Problem

COUNTERS = ("input_tokens", "cached_input_tokens", "output_tokens")
COLUMNS = ("run_id", "task", "version", "review", *COUNTERS)
TABLE = """CREATE TABLE IF NOT EXISTS relay_codex_usage(
    run_id TEXT PRIMARY KEY, task TEXT NOT NULL, version INTEGER NOT NULL, review TEXT NOT NULL,
    input_tokens INTEGER, cached_input_tokens INTEGER, output_tokens INTEGER
)"""


def _validate(row):
    if (
        not isinstance(row, dict)
        or row.keys() != set(COLUMNS)
        or not all(valid(row[k], REV["task"]) for k in ("task", "review"))
        or not valid(row["version"], REV["version"])
        or not valid(row["run_id"], REV["observed"])
        or not all(row[k] is None or planner.worker_counter(row[k]) for k in COUNTERS)
    ):
        raise ValueError
    _check_cache(row["input_tokens"], row["cached_input_tokens"])


def _check_cache(prompt, cached):
    if cached is not None and (
        not planner.worker_counter(prompt) or not planner.worker_counter(cached) or cached > prompt
    ):
        raise ValueError


def codex_turn(stream):
    """Extract just counters from a single fresh codex exec --json stream, never a transcript."""
    thread = started = result = None
    remaining = 32 * 1024 * 1024
    try:
        while line := stream.readline(2 * 1024 * 1024 + 1):
            remaining -= len(line)
            if len(line) > 2 * 1024 * 1024 or remaining < 0 or result is not None:
                raise ValueError
            event = json.loads(line.decode("utf-8"), object_pairs_hook=remote._unique)
            if not isinstance(event, dict) or not isinstance(kind := event.get("type"), str):
                raise TypeError
            if kind == "thread.started":
                if thread or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", event["thread_id"]):
                    raise ValueError
                thread = hashlib.sha256(event["thread_id"].encode()).hexdigest()
            elif kind == "turn.started":
                if not thread or started:
                    raise ValueError
                started = True
            elif kind in ("turn.completed", "turn.failed"):
                if not started:
                    raise ValueError
                counters = event.get("usage")
                if counters is None:
                    counters = {}
                if not isinstance(counters, dict):
                    raise ValueError
                result = {"run_id": thread, **{k: counters.get(k) for k in COUNTERS}}
                if any(
                    v is not None and not planner.worker_counter(v)
                    for v in (result[k] for k in COUNTERS)
                ):
                    raise ValueError
                _check_cache(result["input_tokens"], result["cached_input_tokens"])
        if result is None:
            raise ValueError
        return result
    except (Problem, ValueError, KeyError, TypeError, RecursionError) as exc:
        raise Problem("invalid_codex_usage") from exc


def save(db, row):
    """A second import may confirm the original binding, never move or revise it."""
    _validate(row)
    db.execute(TABLE)
    prior = db.execute(
        "SELECT * FROM relay_codex_usage WHERE run_id=?", (row["run_id"],)
    ).fetchone()
    if prior:
        if dict(prior) != row:
            raise Problem("codex_usage_conflict")
        return False
    db.execute(
        "INSERT INTO relay_codex_usage VALUES(?,?,?,?,?,?,?)", tuple(row[k] for k in COLUMNS)
    )
    return True


def load(db, worker):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='relay_codex_usage' AND type='table'"
    ).fetchone():
        return []
    rows = db.execute(
        "SELECT * FROM relay_codex_usage WHERE review=? ORDER BY rowid LIMIT 129",
        (worker["review"],),
    )
    try:
        return checked([worker], [dict(row) for row in rows], True)
    except ValueError as exc:
        raise Problem("invalid_codex_usage") from exc


def checked(items, codex, deduplicate):
    """A Codex run is distinct from its parent worker dispatch, including a repeated review."""
    runs, parents = {}, set()
    for item in items:
        metrics = item.get("metrics", {})
        _check_cache(metrics.get("prompt_tokens"), metrics.get("cached_input_tokens"))
        if codex and item.get("review") is not None:
            parents.add(planner._review_identity(item))
    for row in codex:
        _validate(row)
        if (row["task"], row["review"], row["version"]) not in parents or runs.setdefault(
            row["run_id"], row
        ) != row:
            raise ValueError
    return list(runs.values()) if deduplicate else codex


def _totals(records):
    """Only subtract matched counters. A missing measurement makes its total unknown."""

    def total(field):
        values = [row.get(field) for row in records]
        return sum(values) if values and all(map(planner.worker_counter, values)) else None

    prompt, cached, output = map(total, COUNTERS)
    uncached = prompt - cached if None not in (prompt, cached) else None
    return {
        "records": len(records),
        "input_tokens": prompt,
        "cached_input_tokens": cached,
        "uncached_input_tokens": uncached,
        "output_tokens": output,
        "total_tokens": prompt + output if None not in (prompt, output) else None,
        "new_tokens": uncached + output if None not in (uncached, output) else None,
        "cache_hit_rate": cached / prompt if prompt and cached is not None else None,
    }


def summary(items, codex):
    workers = []
    for item in items:
        metrics = item.get("metrics", {})
        if item.get("dispatched") is not True:
            if item.get("dispatched") is not False and item.get("status") in (
                "uncertain",
                "review",
                "checked",
            ):
                workers.append({})  # A timeout or missing dispatch data cannot prove zero use.
            continue
        replayed = metrics.get("replayed")
        if type(replayed) is int and replayed == 1:
            continue
        if not planner.fresh_generation(True, replayed):
            workers.append({})  # Cannot tell whether this dispatch generated new tokens.
            continue
        workers.append(
            {
                "input_tokens": metrics.get("prompt_tokens"),
                "cached_input_tokens": metrics.get("cached_input_tokens"),
                "output_tokens": metrics.get("output_tokens"),
            }
        )
    return {
        "by_source": {"worker": _totals(workers), "codex": _totals(codex)},
        "combined": _totals(workers + codex),
    }
