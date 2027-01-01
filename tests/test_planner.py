"""Offline accounting and advisory decisions for approved Relay queue entries."""

import argparse
import io
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_mcp import devices, dispatch, exchange, planner, remote
from local_mcp.server import invoke
from local_mcp.store import SPACE, Board, Problem


@pytest.mark.parametrize(
    "sent,replayed,reused,kind",
    [
        (False, 1, 1, "local"),
        (None, 0, 0, "unknown"),
        (1, 0, 1, "unknown"),
        (True, 1, 1, "replay"),
        (True, 1, None, "replay"),
        (True, 0, 1, "warm"),
        (True, 0, 0, "cold"),
        (True, 0, None, "unknown"),
        (True, 0, False, "unknown"),
        (True, 0, 2, "unknown"),
        (True, True, 1, "unknown"),
        (True, 0.0, 1, "unknown"),
    ],
)
def test_worker_replay_is_not_warm_generation(sent, replayed, reused, kind):
    assert planner.receipt_kind(sent, replayed, reused) == kind


@pytest.mark.parametrize("value", [None, False, True, 1.0, -1, "3"])
def test_invalid_costs_are_not_free(value):
    for function, args, fallback in (
        (planner.residual_ms, [12, 1, 2], None),
        (planner.break_even, [1, 9, 2, 1], None),
        (planner.choose, [2, 1, 9, 2, 1, 7], "codex"),
    ):
        for i in range(len(args)):
            assert function(*args[:i], value, *args[i + 1 :]) == fallback


def test_strict_break_even_and_inclusive_slack():
    assert planner.residual_ms(80, 65, 12) == 3
    assert planner.residual_ms(77, 65, 12) == 0
    assert planner.residual_ms(76, 65, 12) is None
    assert planner.break_even(20, 15, 3, 2) == 3
    assert planner.break_even(0, 5, 3, 2) is None
    assert planner.break_even(1, 4, 3, 2) is None
    assert planner.break_even(0, 1, 0, 0) == 1
    assert planner.break_even(2**60, 2, 1, 0) == 2**60 + 1
    assert planner.choose(3, 20, 15, 3, 2, 35) == "remote"
    assert planner.choose(3, 20, 15, 3, 2, 34) == "codex"
    assert planner.choose(2, 20, 15, 3, 2, 100) == "codex"
    assert planner.choose(0, 0, 15, 3, 2, 100) == "codex"


def test_status_triage_and_review_ids():
    groups = {
        "wait": ("queued", "running"),
        "inspect": (None, "new_state", "uncertain"),
        "local": ("stale", "private", "cancelled"),
        "reuse": ("checked",),
        "verify": ("review",),
    }
    for action, statuses in groups.items():
        assert {planner.next_action(s) for s in statuses} == {action}
    row = {"status": "review", "route": "codex", "review": "second"}
    rows = [dict(row, status="stale"), dict(row, route="verified")]
    rows += [dict(row, review=k) for k in ("", None, 1, "first", "second", "first")]
    assert planner.pending_reviews(rows) == ["first", "second"]


def test_report_stdin_does_not_open_the_workspace(tmp_path):
    row = {"status": "review", "route": "codex", "review": "relay-ab", "dispatched": True}
    metrics = {"load_ms": 800, "generation_ms": 40, "engine_reused": 0, "replayed": 0}
    rows = [
        dict(row, round_trip_ms=900, metrics=metrics),
        dict(row, round_trip_ms=30, metrics={"replayed": 1, "engine_reused": 1}),
        {"dispatched": False, "status": "checked", "route": "verified", "intent": "check"},
        {"status": "uncertain"},
    ]
    result = subprocess.run(
        [
            sys.executable,
            "-IB",
            str(Path(dispatch.__file__).with_name("pair.py")),
            "queue",
            "report",
            "--no-deduplicate",  # Legacy rows omit the task, device and version.
        ],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        input=json.dumps({"items": rows}),
        check=True,
        timeout=5,
    )
    data = json.loads(result.stdout)
    assert data["receipts"] == {"cold": 1, "replay": 1, "local": 1, "unknown": 1}
    assert data["next_actions"] == {"verify": 2, "reuse": 1, "inspect": 1}
    assert data["pending_reviews"] == ["relay-ab"]
    assert data["timings"] == {
        "round_trip_ms": {"total": 930, "samples": 2},
        "load_ms": {"total": 800, "samples": 1},
        "generation_ms": {"total": 40, "samples": 1},
        "residual_ms": {"total": 60, "samples": 1},
    }
    assert not (tmp_path / SPACE).exists()


@pytest.mark.parametrize(
    "raw",
    [
        b"{}",
        b'{"items":[null]}',
        b'{"items":[{"status":"checked","route":"codex"}]}',
        b'{"items":[],"items":[]}',
        b'{"items":[{"metrics":true}]}',
        b'{"items":[{"review":"\xff"}]}',
        b'{"items":[]} {}',
        json.dumps({"items": [{}] * 129}).encode(),
        b" " * (dispatch.REPORT_LIMIT + 1),
    ],
)
def test_report_rejects_invalid_or_excessive_input(raw):
    with pytest.raises(Problem):
        dispatch._report(io.BytesIO(raw))


def test_only_review_bound_copies_are_collapsed():
    row = {
        "task": "job",
        "version": 1,
        "device": "lab",
        "status": "checked",
        "route": "verified",
        "intent": "check",
        "review": "reply",
        "metrics": {"replayed": 0, "output_tokens": 2},
    }
    retry = dict(row, task="retry", review="second")
    failed = dict(row, status="uncertain", route="local", review=None)
    copy = dict(reversed(row.items()))
    copy["metrics"] = dict(reversed(row["metrics"].items()))
    rows = [failed, row, failed, retry, copy, retry]
    assert planner.deduplicate(rows) == [failed, row, failed, retry]
    assert len(rows) == 6


@pytest.mark.parametrize(
    "change",
    [
        {"task": "other"},
        {"version": True},
        {"version": 2},
        {"review": "other"},
        {"device": "elsewhere"},
        {"device": "bad/name"},
        {"dispatched": 1},
        {"metrics": {"output_tokens": 1.0}},
        {"metrics": {"output_tokens": True}},
        {"metrics": {"output_tokens": 2}},
        {"metrics": {}},
        {"status": "checked", "route": "verified", "intent": "check"},
    ],
)
def test_conflicting_receipts_fail_without_target_reporting(change):
    row = {
        "task": "job",
        "version": 1,
        "device": "lab",
        "review": "reply",
        "status": "review",
        "route": "codex",
        "dispatched": True,
        "metrics": {"output_tokens": 1},
    }
    for rows in ([row, dict(row, **change)], [dict(row, **change), row]):
        raw = json.dumps({"items": rows}).encode()
        with pytest.raises(Problem, match="invalid_queue_report"):
            dispatch._report(io.BytesIO(raw))


@pytest.fixture
def queue(tmp_path, monkeypatch):
    parser = argparse.ArgumentParser()
    dispatch.add_parser(parser.add_subparsers(required=True))
    device = {"fingerprint": "a" * 64}

    def get(root, name, *, verify=True):
        assert root == tmp_path and not verify
        return device

    monkeypatch.setattr(devices, "get", get)
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("External call"))

    def call(*args):
        return dispatch.run(tmp_path, parser.parse_args(["queue", *args]))

    def plan(*args):
        return call(
            "plan",
            "--device",
            "spark",
            "--load-ms",
            "20",
            "--local-ms",
            "15",
            "--hot-ms",
            "3",
            "--review-ms",
            "2",
            "--slack-ms",
            "35",
            *args,
        )

    def add(task, *args):
        with closing(Board(tmp_path, "test")) as b:
            invoke(
                b,
                "work_create",
                {"task": task, "goal": "Review", "context": "One case", "next_step": "Check"},
            )
        call("add", task, "--device", "spark", *args)

    return call, plan, add, device


def test_plan_respects_current_device_intent_and_offer_without_claiming(tmp_path, queue):
    call, plan, add, device = queue
    assert plan()["choice"] is None
    assert not (tmp_path / SPACE).exists()
    add("cancelled")
    call("cancel", "cancelled")
    add("private", "--intent", "private")
    add("other", "--device", "elsewhere")
    add("revoked")
    exchange.revoke(tmp_path, "revoked")
    add("answered")
    key = exchange.issue(tmp_path, "answered")["id"]
    exchange.reply(tmp_path, "answered", key, "An existing opinion")
    add("changed")
    with closing(Board(tmp_path, "editor")) as b:
        invoke(b, "work_claim", {"task": "changed", "version": 1})
    add("one", "--intent", "check", "--expect", "ok")
    add("two")
    add("three", "--intent", "check")
    path = tmp_path / SPACE / "workspace.sqlite3"
    before = path.read_bytes()
    result = plan()
    assert result["eligible"] == ["one", "two", "three"]
    assert result["intents"] == {"check": 2, "judgment": 1}
    assert result["review_required"] == 2
    assert result["dry_run"] and result["choice"] == "remote"
    assert result["estimated_local_ms"] == 45
    assert result["estimated_remote_ms"] == 35
    assert result["break_even_batch"] == 3
    assert plan("--limit", "2")["reason"] == "no_strict_saving"
    assert plan("--slack-ms", "34")["reason"] == "insufficient_slack"
    assert plan("--intent", "check")["eligible"] == ["one", "three"]
    assert plan("--review-ms", "0")["reason"] == "unbudgeted_review"
    device["fingerprint"] = "b" * 64
    assert plan()["reason"] == "no_eligible_jobs"
    assert path.read_bytes() == before


@pytest.mark.parametrize("args", [("--limit", "129"), ("--load-ms", "-1"), ("--limit", "0")])
def test_plan_rejects_bad_limits(queue, args):
    with pytest.raises(Problem, match="invalid_plan_limits"):
        queue[1](*args)


def test_one_shot_worker_cannot_amortize_loading_across_jobs(queue):
    _, plan, add, _ = queue
    for name in ("one", "two", "three"):
        add(name)
    shared = plan("--slack-ms", "100", "--explain")
    assert "load_per_job" not in shared
    assert shared["choice"] == "remote" and shared["estimated_remote_ms"] == 35
    assert shared["break_even_batch"] == 3
    separate = plan("--slack-ms", "100", "--load-per-job", "--explain")
    assert separate["load_per_job"] and separate["estimated_remote_ms"] == 75
    assert separate["choice"] == "codex" and separate["reason"] == "no_strict_saving"
    assert separate["break_even_batch"] is None
    assert separate["economics"] == {"deadline_capacity": 3, "max_review_ms": None}


@pytest.mark.parametrize(
    "slack,capacity,review,choice", [(49, 1, 1, "codex"), (50, 2, 2, "remote")]
)
def test_one_shot_deadline_and_review_budget(queue, slack, capacity, review, choice):
    _, plan, add, _ = queue
    add("one")
    add("two")
    result = plan("--load-per-job", "--explain", "--local-ms", "30", "--slack-ms", str(slack))
    assert result["estimated_remote_ms"] == 50
    assert result["break_even_batch"] == 1 and result["choice"] == choice
    assert result["economics"] == {"deadline_capacity": capacity, "max_review_ms": review}


@pytest.fixture
def runner(queue, monkeypatch):
    """A fake device around the actual approval, claim, import and review paths."""
    call, plan, add, device = queue
    device.update(host="approved", worker="/opt/reviewer", timeout=120)
    trial = SimpleNamespace(
        ms=0,
        probes=[],
        sent=[],
        probe=lambda: None,
        send=lambda: None,
        call=call,
        plan=plan,
        add=add,
        device=device,
    )

    def probe(binding):
        trial.probes.append(binding["host"])
        trial.probe()
        return binding["fingerprint"]

    def send(root, opts, offer):
        assert opts.host == "approved"
        trial.sent.append(opts.task)
        trial.send()
        return {
            **exchange.reply(root, opts.task, offer, "ok"),
            "dispatched": True,
            "metrics": {"replayed": 0, "engine_reused": 1},
        }

    monkeypatch.setattr(devices, "_fingerprint", probe)
    monkeypatch.setattr(remote, "_dispatch", send)
    clock = SimpleNamespace(time=dispatch.time.time, monotonic_ns=lambda: trial.ms * 1_000_000)
    monkeypatch.setattr(dispatch, "time", clock)
    return trial


def test_execute_never_falls_through_to_the_generic_runner(runner):
    r = runner
    assert r.plan("--execute")["execution"]["stop_reason"] == "no_eligible_jobs"
    r.add("only")
    result = r.plan("--execute")
    assert not result["dry_run"] and result["choice"] == "codex"
    assert result["execution"]["stop_reason"] == "no_strict_saving"
    assert result["execution"]["unclaimed"] == ["only"]
    assert not r.probes and not r.sent
    assert r.call("list")["items"][0]["status"] == "queued"


@pytest.mark.parametrize("elapsed,allowed", [(23, True), (24, False)])
def test_one_shot_execution_reserves_next_load_even_after_fresh_receipt(runner, elapsed, allowed):
    runner.add("one")
    runner.add("two")
    runner.send = lambda: setattr(runner, "ms", elapsed)
    result = runner.plan("--load-per-job", "--local-ms", "30", "--slack-ms", "50", "--execute")
    execution = result["execution"]
    # The next request still needs a 20 ms load, plus 3 ms hot, 2 ms review and 2 ms reserved.
    assert result["choice"] == "remote"
    assert runner.sent == (["one", "two"] if allowed else ["one"])
    assert execution["stop_reason"] == (None if allowed else "insufficient_slack")
    assert execution["unclaimed"] == ([] if allowed else ["two"])
    assert len(runner.probes) == len(runner.sent)


@pytest.mark.parametrize(
    "replayed,can_continue", [(0, True), (False, False), (0.0, False), (1, False)]
)
def test_execute_waives_next_load_only_for_confirmed_generation(
    runner, monkeypatch, replayed, can_continue
):
    send = remote._dispatch

    def reply(*args):
        receipt = send(*args)
        receipt["metrics"]["replayed"] = replayed
        return receipt

    monkeypatch.setattr(remote, "_dispatch", reply)
    runner.add("one")
    runner.add("two")
    # After 10 ms the remaining 25 ms covers the second job and both reviews only if warm.
    runner.send = lambda: setattr(runner, "ms", 10)
    execution = runner.plan("--execute", "--local-ms", "30")["execution"]
    assert runner.sent == (["one", "two"] if can_continue else ["one"])
    assert execution["unclaimed"] == ([] if can_continue else ["two"])


def test_execute_pins_batch_without_substituting_other_approvals(runner):
    r = runner
    r.add("private", "--intent", "private")
    r.add("elsewhere", "--device", "other", "--intent", "check")
    r.add("judgment")
    for name in ("one", "two", "beyond-limit"):
        r.add(name, "--intent", "check", "--expect", "ok")
    r.send = lambda: r.add("new", "--intent", "check") if len(r.sent) == 1 else None
    result = r.plan("--execute", "--intent", "check", "--limit", "2", "--load-ms", "0")
    execution = result["execution"]
    assert r.sent == result["eligible"] == ["one", "two"]
    assert r.probes == ["approved", "approved"]
    assert execution["stop_reason"] is None and execution["unclaimed"] == []
    assert [item["status"] for item in execution["items"]] == ["checked", "checked"]
    assert execution["pending_reviews"] == []
    assert not r.plan("--execute", "--intent", "check", "--limit", "2")["execution"]["items"]
    assert r.sent == ["one", "two"]


@pytest.mark.parametrize(
    "change,reason",
    [
        ("cancel", "approval_changed"),
        ("claimed", "approval_changed"),
        ("reply", "already_answered"),
        ("version", "workspace_changed"),
        ("device", "device_binding_changed"),
    ],
)
def test_execute_rechecks_approval_after_probe(tmp_path, runner, change, reason):
    r = runner
    r.add("one")
    r.add("two")

    def interfere():
        if change == "cancel":
            r.call("cancel", "one")
        elif change == "claimed":
            dispatch._claim(tmp_path, "one")
        elif change == "reply":
            key = exchange.issue(tmp_path, "one")["id"]
            exchange.reply(tmp_path, "one", key, "already here")
        elif change == "version":
            with closing(Board(tmp_path, "editor")) as board:
                invoke(board, "work_claim", {"task": "one", "version": 1})
        else:
            r.device["host"] = "other-host"

    r.probe = interfere
    execution = r.plan("--execute", "--load-ms", "0")["execution"]
    assert execution["stop_reason"] == reason
    assert execution["unclaimed"] == ["one", "two"]
    assert not r.sent and r.probes == ["approved"]
    assert r.call("list")["items"][1]["status"] == "queued"


@pytest.mark.parametrize(
    "elapsed,expected",
    [
        (28, ["one", "two"]),  # 28 elapsed + 2 review reserved + 3 hot + 2 new review.
        (29, ["one"]),
    ],
)
def test_execute_reserves_time_for_pending_reviews(runner, elapsed, expected):
    r = runner
    for name in ("one", "two", "three"):
        r.add(name)
    r.send = lambda: setattr(r, "ms", elapsed)
    execution = r.plan("--execute")["execution"]
    assert r.sent == expected
    assert len(r.probes) == len(expected)
    assert len(execution["pending_reviews"]) == len(expected)
    assert execution["reserved_review_ms"] == 2 * len(expected)
    assert execution["stop_reason"] == "insufficient_slack"
    assert execution["unclaimed"] == ["one", "two", "three"][len(expected) :]
    assert r.call("list")["items"][-1]["status"] == "queued"


def test_slow_probe_exhausts_admission_budget_before_claim(runner):
    r = runner
    for name in ("one", "two", "three"):
        r.add(name)
    r.probe = lambda: setattr(r, "ms", 11)
    execution = r.plan("--execute")["execution"]
    assert execution["stop_reason"] == "insufficient_slack"
    assert len(execution["unclaimed"]) == 3 and not r.sent
    assert all(item["status"] == "queued" for item in r.call("list")["items"])


def test_late_preflight_restores_the_claim_before_sending(runner, monkeypatch):
    r = runner
    r.add("one")
    original = dispatch._refresh

    def slow(board, row):
        if row["status"] == "running":
            r.ms = 31
        return original(board, row)

    monkeypatch.setattr(dispatch, "_refresh", slow)
    execution = r.plan("--execute", "--load-ms", "0")["execution"]
    assert execution["stop_reason"] == "insufficient_slack"
    assert execution["unclaimed"] == ["one"] and not execution["items"]
    assert not r.sent and r.call("list")["items"][0]["status"] == "queued"


def test_execute_stops_after_uncertain_worker_outcome(runner):
    r = runner
    r.add("one")
    r.add("two")

    def timeout():
        r.ms = 50
        raise Problem("worker_timeout")

    r.send = timeout
    execution = r.plan("--execute", "--load-ms", "0")["execution"]
    assert r.sent == ["one"] and execution["stop_reason"] == "worker_timeout"
    assert execution["items"][0]["status"] == "uncertain"
    assert execution["unclaimed"] == ["two"]
    assert execution["over_budget_ms"] == 15
    assert r.call("list")["items"][1]["status"] == "queued"


def test_report_accepts_a_plan_blocked_before_any_review(runner):
    runner.add("one")
    plan = runner.plan("--execute", "--load-ms", "0", "--review-ms", "0")
    assert plan["execution"]["stop_reason"] == "unbudgeted_review"
    report = dispatch._report(io.BytesIO(json.dumps(plan).encode()), from_plan=True)
    assert report["pending_reviews"] == [] and report["execution"]["unclaimed"] == 1
    assert not runner.sent


def test_deduplication_validates_the_whole_plan_first(runner):
    runner.add("one")
    plan = runner.plan("--execute", "--load-ms", "0")
    execution = plan["execution"]
    raw = json.dumps(plan).encode()
    original = dispatch._report(io.BytesIO(raw), from_plan=True, deduplicate=False)
    result = dispatch._report(io.BytesIO(raw), from_plan=True)
    assert result.pop("deduplication") == {"input_rows": 1, "duplicate_rows": 0}
    assert result == original
    assert result["execution"]["reserved_review_ms"] == 2
    for change in ({"items": execution["items"] * 2}, {"reserved_review_ms": 0}):
        raw = json.dumps(dict(plan, execution=dict(execution, **change))).encode()
        with pytest.raises(Problem, match="invalid_queue_report"):
            dispatch._report(io.BytesIO(raw), from_plan=True, deduplicate=True)


def test_unbudgeted_mismatch_stops_before_next_remote_call(runner):
    r = runner
    for name in ("one", "two"):
        r.add(name, "--intent", "check", "--expect", "other")
    plan = r.plan("--execute", "--load-ms", "0", "--review-ms", "0")
    execution = plan["execution"]
    assert r.sent == ["one"] and execution["stop_reason"] == "unbudgeted_review"
    assert len(execution["pending_reviews"]) == 1 and execution["unclaimed"] == ["two"]
    report = dispatch._report(io.BytesIO(json.dumps(plan).encode()), from_plan=True)
    assert report["pending_reviews"] == execution["pending_reviews"]
    assert report["execution"]["reserved_review_ms"] == 0


def test_two_approvals_pay_one_or_two_loads(queue):
    _, plan, add, _ = queue
    add("first")
    add("second")
    costs = ("--load-ms", "1", "--hot-ms", "2", "--review-ms", "1")
    assert plan(*costs)["estimated_remote_ms"] == 7
    assert plan(*costs, "--load-per-job")["estimated_remote_ms"] == 8


@pytest.mark.parametrize("elapsed,unclaimed,over", [(43, 0, 0), (44, 1, 1)])
def test_review_reservation_at_the_exact_execution_deadline(runner, elapsed, unclaimed, over):
    runner.add("first")
    if unclaimed:
        runner.add("second")
    runner.send = lambda: setattr(runner, "ms", elapsed)
    plan = runner.plan(
        "--execute", "--slack-ms", "50", "--load-ms", "0", "--review-ms", "7", "--hot-ms", "2"
    )
    report = dispatch._report(io.BytesIO(json.dumps(plan).encode()), from_plan=True, inference=True)
    assert report["execution"]["elapsed_ms"] == elapsed
    assert report["execution"]["reserved_review_ms"] == 7
    assert report["execution"]["unclaimed"] == unclaimed
    assert report["execution"]["over_budget_ms"] == over
    assert report["inference"]["fresh"] == 1
