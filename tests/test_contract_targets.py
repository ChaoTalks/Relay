import argparse
import io
import json
from types import SimpleNamespace

import pytest

from local_mcp import dispatch
from local_mcp.store import Problem


def queue_report(monkeypatch, payload, *flags):
    parser = argparse.ArgumentParser()
    dispatch.add_parser(parser.add_subparsers())
    monkeypatch.setattr(
        dispatch.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(json.dumps(payload).encode()))
    )
    return dispatch.run(None, parser.parse_args(["queue", "report", *flags]))


def test_targets_are_unique_triples_in_input_order(monkeypatch):
    first = {
        "task": "task-z",
        "version": 2**53 - 1,
        "review": "review-1",
        "device": "lab",
        "status": "review",
        "route": "codex",
    }
    second = dict(first, task="task-a", version=1, review="review-2")
    queued = dict(
        first, task="bad/task", status="queued", version=False, intent="private", review=None
    )
    payload = {"items": [first, second, first, queued]}
    assert queue_report(monkeypatch, payload, "--targets")["targets"] == [
        {"task": "task-z", "version": 2**53 - 1, "review": "review-1"},
        {"task": "task-a", "version": 1, "review": "review-2"},
    ]


def test_plan_targets_are_opt_in(monkeypatch):
    row = {
        "task": "task-1",
        "version": 1,
        "review": "review-1",
        "device": "lab",
        "status": "review",
        "route": "codex",
    }
    payload = {
        "dry_run": False,
        "eligible": ["task-1"],
        "slack_ms": 10,
        "execution": {
            "items": [row],
            "unclaimed": [],
            "claimed_without_result": [],
            "pending_reviews": ["review-1"],
            "elapsed_ms": 1,
            "reserved_review_ms": 2,
            "over_budget_ms": 0,
            "stop_reason": None,
        },
    }
    default = queue_report(monkeypatch, payload, "--from-plan")
    assert "targets" not in default
    assert queue_report(monkeypatch, payload, "--from-plan", "--targets") == {
        **default,
        "targets": [{"task": "task-1", "version": 1, "review": "review-1"}],
    }


@pytest.mark.parametrize(
    ("changes", "ambiguous"),
    [
        ({"task": "bad/task"}, False),
        ({"review": "bad/review"}, False),
        ({"intent": "private"}, False),
        ({"version": True}, False),
        ({"version": 0}, False),
        ({"version": 2**53}, False),
        ({"version": 1.5}, False),
        ({"version": 2}, True),
        ({"review": "review-2"}, True),
        ({"task": "task-2"}, True),
    ],
)
def test_targets_reject_invalid_or_ambiguous_rows(monkeypatch, changes, ambiguous):
    row = {
        "task": "task-1",
        "version": 1,
        "review": "review-1",
        "device": "lab",
        "status": "review",
        "route": "codex",
    }
    changed = dict(row, **changes)
    payload = {"items": [row, changed] if ambiguous else [changed]}
    assert "targets" not in queue_report(monkeypatch, {"items": [row]})
    with pytest.raises(Problem, match="^invalid_queue_report$"):
        queue_report(monkeypatch, payload, "--targets")
