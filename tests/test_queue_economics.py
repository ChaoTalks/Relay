"""Offline checks for optional inference accounting and plan explanations."""

import io
import json
import subprocess
import sys
from contextlib import closing
from itertools import product
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_mcp import devices, dispatch, planner
from local_mcp.server import invoke
from local_mcp.store import SPACE, Board, Problem


def test_fresh_requires_an_explicit_send_and_integer_nonreplay():
    assert planner.fresh_generation(True, 0) is True
    for sent in (1, 1.0, False, None, "true"):
        assert planner.fresh_generation(sent, 0) is False
    for replayed in (1, -1, 0.0, False, None, "0"):
        assert planner.fresh_generation(True, replayed) is False


def test_nearest_rank_includes_zero_and_preserves_duplicates():
    assert planner.nearest_rank([], 95) is None
    assert planner.nearest_rank([0], 1) == 0
    assert planner.nearest_rank([0, 1, 1, 9], 50) == 1
    samples = list(range(1, 21))
    assert [planner.nearest_rank(samples, p) for p in (1, 50, 51, 95, 100)] == [1, 10, 11, 19, 20]


def test_batch_limits_match_feasible_choices_including_zero_cost_and_ties():
    for load, hot, review, slack, limit in product(range(5), repeat=5):
        feasible = [n for n in range(1, limit + 1) if load + n * (hot + review) <= slack]
        capacity = planner.deadline_capacity(load, hot, review, slack, limit)
        assert type(capacity) is int and capacity == max(feasible, default=0)
    for count, load, local, hot, slack in product(range(5), repeat=5):
        feasible = [
            r
            for r in range(slack + 1)
            if load + count * (hot + r) <= slack and load + count * (hot + r) < count * local
        ]
        actual = planner.max_review_ms(count, load, local, hot, slack)
        assert actual == max(feasible, default=None)
        assert actual is None or type(actual) is int
    assert planner.max_review_ms(2, 0, 2**60, 0, 2**61) == 2**60 - 1


def queue(root, *args, raw=None):
    entry = Path(dispatch.__file__).with_name("pair.py")
    result = subprocess.run(
        [sys.executable, "-IB", str(entry), "queue", *args],
        input=raw,
        capture_output=True,
        cwd=root,
        env={"PATH": str(root)},  # No SSH executable, clients or user configuration.
        timeout=5,
        check=True,
    )
    return json.loads(result.stdout)


def test_report_opt_in_counts_per_field_and_only_times_confirmed_warm_calls(tmp_path):
    def row(ms, **metrics):
        return {"dispatched": True, "round_trip_ms": ms, "metrics": {"replayed": 0, **metrics}}

    rows = [
        row(90, engine_reused=1, prompt_tokens=0, output_tokens=True),
        row(0, engine_reused=1, prompt_tokens=-1, output_tokens=2**31 - 1),
        row(12, engine_reused=1, prompt_tokens=2**31, output_tokens=0),
        row(9000, engine_reused=0, prompt_tokens=5),
        row(1000, output_tokens=6),
        row(500, engine_reused=True),
        row(False, engine_reused=1),
        row(-1, engine_reused=1),
        row(1.0, engine_reused=1),
        row(99, replayed=1, engine_reused=1, output_tokens=100),
        dict(row(88, prompt_tokens=100, engine_reused=1), dispatched=False),
        {},
    ]
    raw = json.dumps({"items": rows}).encode()
    original = queue(tmp_path, "report", raw=raw)
    assert "inference" not in original
    result = queue(tmp_path, "report", "--inference", raw=raw)
    assert result == dispatch._report(io.BytesIO(raw), inference=True)
    inference = result.pop("inference")
    assert inference.pop("combined")["new_tokens"] is None
    assert inference.pop("by_source")["worker"]["input_tokens"] is None
    assert inference == {
        "fresh": 9,
        "prompt_tokens": {"samples": 2, "total": 5},
        "output_tokens": {"samples": 3, "total": 2**31 + 5},
        "warm_round_trip_ms": {"samples": 3, "p50": 12, "p95": 90},
    }
    assert result == original
    empty = dispatch._report(io.BytesIO(b'{"items":[]}'), inference=True)["inference"]
    assert empty["warm_round_trip_ms"] == {"samples": 0, "p50": None, "p95": None}
    assert not (tmp_path / SPACE).exists()


def test_report_opt_in_counts_only_invalid_reply_categories(tmp_path):
    rows = [
        {"reason": "invalid_reply", "reply_rejection": category}
        for category in (
            "length",
            "length",
            "invalid_text",
            "path_separator",
            "sensitive",
            "untrusted label",
            None,
            3,
            [],
            {},
        )
    ]
    rows += [
        {"reason": "invalid_reply"},
        {"reason": "transport_error", "reply_rejection": "length"},
        {"reply_rejection": "untrusted label"},
    ]
    raw = json.dumps({"items": rows}).encode()
    result = queue(tmp_path, "report", "--rejections", raw=raw)
    assert result.pop("rejections") == {
        "length": 2,
        "invalid_text": 1,
        "path_separator": 1,
        "sensitive": 1,
        "unknown": 6,
    }
    assert "untrusted label" not in json.dumps(result)
    assert result == queue(tmp_path, "report", raw=raw)
    assert queue(tmp_path, "report", "--rejections", raw=b'{"items":[]}')["rejections"] == {}


def test_deduplicate_uses_the_same_rows_for_every_aggregate(tmp_path):
    row = {
        "task": "one",
        "version": 1,
        "device": "lab",
        "status": "review",
        "route": "codex",
        "review": "first",
        "dispatched": True,
        "round_trip_ms": 80,
        "metrics": {"replayed": 0, "engine_reused": 1, "prompt_tokens": 280, "output_tokens": 40},
    }
    replay = dict(row, task="two", review="second", metrics=dict(row["metrics"], replayed=1))
    retry = dict(row, task="retry", review="third", round_trip_ms=40)
    failed = dict(
        row,
        review=None,
        status="uncertain",
        route="local",
        reason="invalid_reply",
        metrics={"replayed": 0, "prompt_tokens": 0},
    )
    originals = [row, replay, retry, failed, failed]
    flags = ("report", "--inference", "--targets", "--rejections")
    expected = queue(tmp_path, *flags, raw=json.dumps({"items": originals}).encode())
    merged = json.dumps({"items": originals + [row, replay]}).encode()
    legacy = queue(tmp_path, *flags, "--no-deduplicate", raw=merged)
    assert "deduplication" not in legacy and legacy["count"] == 7
    assert legacy["inference"]["fresh"] == 5
    result = queue(tmp_path, *flags, raw=merged)
    assert result == queue(tmp_path, *flags, "--deduplicate", raw=merged)
    assert result.pop("deduplication") == {"input_rows": 7, "duplicate_rows": 2}
    assert expected.pop("deduplication") == {"input_rows": 5, "duplicate_rows": 0}
    assert result == expected
    assert result["receipts"]["replay"] == 1
    assert result["inference"]["fresh"] == 4
    assert result["inference"]["prompt_tokens"] == {"total": 560, "samples": 4}
    assert result["inference"]["output_tokens"] == {"total": 80, "samples": 2}
    assert result["inference"]["warm_round_trip_ms"] == {"samples": 2, "p50": 40, "p95": 80}
    assert result["rejections"] == {"unknown": 2}
    assert not (tmp_path / SPACE).exists()


@pytest.mark.parametrize(
    "extra",
    [
        {"review": None},
        {"usage": {"dispatched": True}},
        {"usage": None},
        {"untrusted_reply": "unsuitable for a report"},
        {"evidence": {}},
    ],
)
def test_deduplication_rejects_wrappers_and_missing_review_ids(extra):
    row = {
        "task": "a",
        "version": 1,
        "device": "lab",
        "status": "checked",
        "route": "verified",
        "intent": "check",
        "review": "r",
    } | extra
    raw = json.dumps({"items": [row]}).encode()
    with pytest.raises(Problem, match="invalid_queue_report"):
        dispatch._report(io.BytesIO(raw), inference=True)


def test_deduplication_never_bypasses_input_limits():
    row = {
        "task": "a",
        "version": 1,
        "review": "r",
        "device": "lab",
        "status": "review",
        "route": "codex",
    }
    raw = json.dumps({"items": [row] * 128}).encode()
    assert dispatch._report(io.BytesIO(raw), deduplicate=True)["count"] == 1
    with pytest.raises(Problem, match="invalid_queue_report"):
        dispatch._report(io.BytesIO(json.dumps({"items": [row] * 129}).encode()), deduplicate=True)
    with pytest.raises(Problem, match="queue_report_too_large"):
        dispatch._report(io.BytesIO(raw.ljust(dispatch.REPORT_LIMIT + 1)), deduplicate=True)


def test_explain_uses_eligible_jobs_without_changing_admission(tmp_path, monkeypatch):
    monkeypatch.setattr(devices, "_fingerprint", lambda binding: "a" * 64)
    devices.run(
        tmp_path,
        SimpleNamespace(device_action="add", name="lab", worker="/test", host="lab", timeout=5),
    )
    with closing(Board(tmp_path, "owner")) as board:
        for task in ("first", "second"):
            brief = {"task": task, "goal": "Review", "context": "One case", "next_step": "Check"}
            invoke(board, "work_create", brief)
    for task in ("first", "second"):
        queue(tmp_path, "add", task, "--device", "lab")
    args = ("plan", "--device", "lab", "--load-ms", "4", "--local-ms", "7", "--hot-ms", "2")
    for review, slack, capacity, maximum, reason in (
        ("2", "40", 2, 2, "estimated_saving"),
        ("2", "12", 2, 2, "estimated_saving"),
        ("2", "11", 1, 1, "insufficient_slack"),
        ("0", "8", 2, 0, "unbudgeted_review"),
    ):
        flags = (*args, "--review-ms", review, "--slack-ms", slack)
        original = queue(tmp_path, *flags)
        assert "economics" not in original and original["reason"] == reason
        result = queue(tmp_path, *flags, "--explain")
        assert result.pop("economics") == {"deadline_capacity": capacity, "max_review_ms": maximum}
        assert result == original
    assert all(item["status"] == "queued" for item in queue(tmp_path, "list")["items"])

    # No remote saving. Exercise the full CLI pipe without a network or model.
    plan = queue(tmp_path, *args, "--review-ms", "2", "--slack-ms", "11", "--execute", "--explain")
    assert plan["choice"] == "codex"
    raw = json.dumps(plan).encode()
    report = queue(tmp_path, "report", "--from-plan", raw=raw)
    assert report["execution"] == {
        "elapsed_ms": plan["execution"]["elapsed_ms"],
        "reserved_review_ms": 0,
        "over_budget_ms": plan["execution"]["over_budget_ms"],
        "unclaimed": 2,
        "claimed_without_result": 0,
    }
    assert report["count"] == 0 and "inference" not in report
    with pytest.raises(Problem, match="invalid_queue_report"):
        dispatch._report(io.BytesIO(raw))


def test_interrupted_execution_separates_observed_time_from_review_reservation(tmp_path):
    item = {
        "task": "first",
        "version": 1,
        "device": "lab",
        "status": "review",
        "route": "codex",
        "review": "relay-one",
        "dispatched": True,
        "round_trip_ms": 80,
        "metrics": {"replayed": 0, "engine_reused": 0, "load_ms": 50, "prompt_tokens": 14},
    }
    execution = {
        "items": [item],
        "unclaimed": ["third"],
        "claimed_without_result": ["second"],
        "pending_reviews": ["relay-one"],
        "elapsed_ms": 110,
        "reserved_review_ms": 20,
        "over_budget_ms": 10,
        "stop_reason": "workspace_or_transport_error",
    }
    plan = {
        "dry_run": False,
        "eligible": ["first", "second", "third"],
        "slack_ms": 120,
        "execution": execution,
    }
    result = queue(tmp_path, "report", "--from-plan", "--inference", raw=json.dumps(plan).encode())
    plan_with_rejection = dict(
        plan,
        execution=dict(
            execution,
            items=[dict(item, reason="invalid_reply", reply_rejection="sensitive")],
        ),
    )
    with_rejections = queue(
        tmp_path,
        "report",
        "--from-plan",
        "--inference",
        "--rejections",
        raw=json.dumps(plan_with_rejection).encode(),
    )
    assert with_rejections.pop("rejections") == {"sensitive": 1}
    assert with_rejections == result
    assert result.pop("execution") == {
        "elapsed_ms": 110,
        "reserved_review_ms": 20,
        "over_budget_ms": 10,
        "unclaimed": 1,
        "claimed_without_result": 1,
    }
    assert result["inference"]["prompt_tokens"] == {"samples": 1, "total": 14}
    assert result == queue(
        tmp_path, "report", "--inference", raw=json.dumps({"items": [item]}).encode()
    )
    assert not (tmp_path / SPACE).exists()

    for bad in (
        {"items": []},
        dict(plan, dry_run=True),
        dict(plan, dry_run=0),
        dict(plan, items=[]),
        dict(plan, eligible=["first", "third", "second"]),
        dict(plan, execution=None),
        dict(plan, execution=dict(execution, codex=[{}])),
        dict(plan, execution={"items": []}),
        dict(plan, execution=dict(execution, elapsed_ms=True)),
        dict(plan, execution=dict(execution, over_budget_ms=0)),
        dict(plan, execution=dict(execution, pending_reviews=[])),
        dict(plan, execution=dict(execution, unclaimed=["second", "third"])),
        dict(plan, execution=dict(execution, items=[dict(item, metrics=False)])),
    ):
        with pytest.raises(Problem, match="invalid_queue_report"):
            dispatch._report(io.BytesIO(json.dumps(bad).encode()), from_plan=True)


def plan_report(items, pending, reserved, stop=None, *, missing=False, deduplicate=True):
    """Build an otherwise balanced plan, including the serial runner's unclaimed tail."""
    claimed = ["lost"] if missing else []
    unclaimed = ["later"] if stop else []
    plan = {
        "dry_run": False,
        "eligible": [row["task"] for row in items] + claimed + unclaimed,
        "slack_ms": 10,
        "execution": {
            "items": items,
            "unclaimed": unclaimed,
            "claimed_without_result": claimed,
            "pending_reviews": pending,
            "elapsed_ms": 10,
            "reserved_review_ms": reserved,
            "over_budget_ms": reserved,
            "stop_reason": stop,
        },
    }
    return dispatch._report(
        io.BytesIO(json.dumps(plan).encode()), from_plan=True, deduplicate=deduplicate
    )


@pytest.mark.parametrize(
    "fields",
    [
        {"route": "codex"},
        {"route": "codex", "review": None},
        {"review": "reply"},
        {"route": "verified", "review": "reply"},
    ],
)
@pytest.mark.parametrize("from_plan", [False, True])
def test_report_cannot_lose_a_pending_review(fields, from_plan):
    row = {"task": "one", "status": "review", **fields}
    with pytest.raises(Problem, match="invalid_queue_report"):
        if from_plan:
            plan_report([row], [], 0, "unbudgeted_review")
        else:
            dispatch._report(io.BytesIO(json.dumps({"items": [row]}).encode()))


@pytest.mark.parametrize(
    "count, reserved, stop, tail",
    [
        (0, 0, "unbudgeted_review", None),
        (1, 0, None, None),
        (1, 0, "insufficient_slack", None),
        (1, 0, "unbudgeted_review", "checked"),
        (1, 0, "unbudgeted_review", "missing"),
        (1, 1, "unbudgeted_review", None),
        (2, 0, "unbudgeted_review", None),
        (2, 3, None, None),
    ],
)
@pytest.mark.parametrize("dedup", [True, False])
def test_report_rejects_impossible_per_job_reservations(count, reserved, stop, tail, dedup):
    rows = [
        {"task": f"item{i}", "status": "review", "route": "codex", "review": "reply"}
        for i in range(count)
    ]
    if tail == "checked":
        rows.append({"task": "last", "status": "checked", "route": "verified", "intent": "check"})
    with pytest.raises(Problem, match="invalid_queue_report"):
        plan_report(
            rows,
            ["reply"] if count else [],
            reserved,
            stop,
            missing=tail == "missing",
            deduplicate=dedup,
        )


def test_report_counts_review_cost_per_job_and_allows_immediate_stop_on_mismatch():
    checked = {
        "task": "one",
        "version": 1,
        "device": "lab",
        "status": "checked",
        "route": "verified",
        "intent": "check",
        "review": "first",
    }
    review = {
        "task": "two",
        "version": 1,
        "device": "lab",
        "status": "review",
        "route": "codex",
        "review": "reply",
    }
    stopped = plan_report([checked, review], ["reply"], 0, "unbudgeted_review")
    assert stopped["execution"]["unclaimed"] == 1
    assert stopped["pending_reviews"] == ["reply"]
    rows = [review, dict(review, task="three")]
    with pytest.raises(Problem, match="invalid_queue_report"):
        plan_report(rows, ["reply"], 4)
    paid = plan_report(rows, ["reply"], 4, deduplicate=False)
    assert paid["execution"]["reserved_review_ms"] == 4
    assert paid["pending_reviews"] == ["reply"] and paid["next_actions"] == {"verify": 2}
