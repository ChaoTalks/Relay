import argparse
from types import SimpleNamespace

import pytest

from local_mcp import dispatch


@pytest.fixture
def queue(tmp_path, monkeypatch):
    parser = argparse.ArgumentParser()
    dispatch.add_parser(parser.add_subparsers(required=True))
    with dispatch._db(tmp_path) as board:
        board.db.executemany(
            """INSERT INTO relay_jobs
               (task, version, intent, status, review, device, reason)
               VALUES (?, 2, ?, ?, ?, 'worker', 'detail')""",
            [
                ("z-first", "check", "queued", "old-review"),
                ("hidden-intent", "private", "queued", None),
                ("hidden-status", "check", "private", None),
                ("a-review", "judgment", "review", "review-ref"),
                ("expired", "check", "queued", None),
            ],
        )

    def refresh(board, row):
        if row["task"] == "expired":
            return dispatch._set(board, row, "stale", reason="expired")
        return row

    monkeypatch.setattr(dispatch, "_refresh", refresh)

    def run(*flags):
        return dispatch.run(tmp_path, parser.parse_args(["queue", "list", *flags]))

    return tmp_path, run


def test_default_list_preserves_rows_and_legacy_options(queue):
    root, run = queue
    result = run()
    assert result == dispatch.run(root, SimpleNamespace(queue_action="list"))
    assert [row["task"] for row in result["items"]] == [
        "z-first",
        "hidden-intent",
        "hidden-status",
        "a-review",
        "expired",
    ]
    assert result["items"][0] == {
        "task": "z-first",
        "version": 2,
        "status": "queued",
        "intent": "check",
        "review": "old-review",
        "device": "worker",
        "reason": "detail",
        "route": "remote",
    }


def test_compact_list_returns_only_ordered_public_fields(queue):
    _, run = queue
    assert run("--compact") == {
        "items": [
            {"task": "z-first", "version": 2, "status": "queued"},
            {"task": "a-review", "version": 2, "status": "review", "review": "review-ref"},
            {"task": "expired", "version": 2, "status": "stale"},
        ]
    }


def test_compact_pending_list_uses_refreshed_status(queue):
    _, run = queue
    assert run("--pending", "--compact") == {
        "items": [
            {"task": "z-first", "version": 2, "status": "queued"},
            {"task": "a-review", "version": 2, "status": "review", "review": "review-ref"},
        ]
    }


@pytest.mark.parametrize("flags", [("--compact",), ("--pending", "--compact")])
def test_compact_list_only_preserves_known_uncertain_reasons(queue, flags):
    root, run = queue
    with dispatch._db(root) as board:
        board.db.executemany(
            """INSERT INTO relay_jobs (task, version, intent, status, reason)
               VALUES (?, 2, 'check', ?, ?)""",
            [
                ("timeout", "uncertain", "worker_timeout"),
                ("interrupted", "uncertain", "inspect_interrupted_run"),
                ("unknown", "uncertain", "internal detail"),
            ],
        )
        board.db.execute(
            "UPDATE relay_jobs SET reason = ? WHERE task = ?",
            ("worker_timeout", "z-first"),
        )

    rows = {row["task"]: row for row in run(*flags)["items"]}
    assert rows["timeout"] == {
        "task": "timeout",
        "version": 2,
        "status": "uncertain",
        "reason": "worker_timeout",
    }
    assert rows["interrupted"] == {
        "task": "interrupted",
        "version": 2,
        "status": "uncertain",
        "reason": "inspect_interrupted_run",
    }
    assert rows["unknown"] == {"task": "unknown", "version": 2, "status": "uncertain"}
    assert all("reason" not in row for row in rows.values() if row["status"] != "uncertain")
