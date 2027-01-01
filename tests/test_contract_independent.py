"""Independent offline contract checks. Run with pytest from a trusted Relay checkout."""

import io
import json
import sys
from contextlib import closing

import pytest

from local_mcp import devices, exchange, memory_service, pair, planner, remote
from local_mcp.server import invoke
from local_mcp.store import SPACE, Board


@pytest.fixture
def cli(tmp_path, monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected external action")

    monkeypatch.setattr(remote, "_request", forbidden)
    monkeypatch.setattr(remote, "_dispatch", forbidden)
    monkeypatch.setattr(memory_service, "manage", forbidden)
    monkeypatch.setattr(devices, "get", lambda *a, **kw: {"fingerprint": "a" * 64})

    def call(*args, rows=None, error=None):
        monkeypatch.setattr(sys, "argv", ["relay", "--project", str(tmp_path), *args])
        raw = json.dumps({"items": rows}).encode()
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
        code = 0
        try:
            pair.main()
        except SystemExit as exc:
            code = exc.code
        out, err = capsys.readouterr()
        if error:
            assert code == 2 and not out and err and "Traceback" not in err
            if error != "usage":
                assert json.loads(err)["error"] == error
            return
        assert code == 0 and not err, err
        return json.loads(out)

    return call


def test_compact_minimal_fields_and_private_filter():
    base = {"task": "x", "version": 4, "status": "review"}
    row = dict(base, device="spark", control="redact", reason="private details", review="id")
    rows = [dict(row, status="private"), dict(row, intent="private"), row]
    rows += [dict(row, status=status) for status in ("checked", "cancelled", "stale", "running")]
    assert planner.compact_jobs(rows) == [
        dict(base, review="id"),
        *[dict(base, status=r["status"]) for r in rows[-4:]],
    ]


def test_compact_reason_allowlist():
    base = {"task": "late", "status": "uncertain", "version": 1}
    reasons = ["worker_timeout", "inspect_interrupted_run", "internal text", None]
    rows = [dict(base, reason=value, review="old") for value in reasons]
    assert planner.compact_jobs(rows) == [
        dict(base, reason="worker_timeout"),
        dict(base, reason="inspect_interrupted_run"),
        base,
        base,
    ]


def test_compact_refresh_filter_and_default(tmp_path, cli):
    with closing(Board(tmp_path, "owner")) as board:
        for task in ["local", "resolved", "waiting", "arrived"]:
            args = {"task": task, "goal": "Test", "context": task, "next_step": "Review"}
            invoke(board, "work_create", args)
            options = ["--intent", "private"] if task == "local" else ["--device", "lab"]
            if task == "resolved":
                options += ["--intent", "check", "--expect", "ok"]
            cli("queue", "add", task, *options)
    for task in ("arrived", "resolved"):
        reply = exchange.reply(tmp_path, task, exchange.issue(tmp_path, task)["id"], "ok")
        if task == "arrived":
            target = reply["task"]
    pending = [
        {"task": "waiting", "status": "queued", "version": 1},
        {"task": "arrived", "status": "review", "version": 1, "review": target},
    ]
    assert cli("queue", "list", "--compact", "--pending") == {"items": pending}
    checked = {"task": "resolved", "version": 1, "status": "checked"}
    assert cli("queue", "list", "--compact") == {"items": [checked, *pending]}
    full = cli("queue", "list")["items"]
    assert full[0]["status"] == "private" and full[1]["review"] and full[-1]["device"] == "lab"


TARGET = {"task": "beta", "version": 1, "review": "relay-two"}
ROW = dict(TARGET, status="review", route="codex", device="lab")


def test_targets_order_and_opt_in(cli, tmp_path):
    other = {"task": "alpha", "version": 2**53 - 1, "review": "relay-one"}
    rows = [ROW, {"status": "cancelled"}, dict(ROW, **other), ROW]
    assert planner.review_targets([*rows, dict(ROW, route="local")]) == [TARGET, other]
    default = cli("queue", "report", rows=rows)
    assert "targets" not in default
    assert cli("queue", "report", "--targets", rows=rows) == default | {"targets": [TARGET, other]}
    assert not (tmp_path / SPACE).exists()


@pytest.mark.parametrize("change", [{"task": "new"}, {"version": 2}, {"review": "another"}])
def test_targets_conflict_rejects_both_orders(cli, change):
    for rows in ([ROW, dict(ROW, **change)], [dict(ROW, **change), ROW]):
        with pytest.raises(ValueError):
            planner.review_targets(rows)
        cli("queue", "report", "--targets", rows=rows, error="invalid_queue_report")
        cli("queue", "report", rows=rows, error="invalid_queue_report")
        cli(
            "queue",
            "report",
            "--no-deduplicate",
            "--targets",
            rows=rows,
            error="invalid_queue_report",
        )
        assert "targets" not in cli("queue", "report", "--no-deduplicate", rows=rows)


def test_legacy_receipts_need_an_explicit_opt_out(cli):
    row = {k: v for k, v in ROW.items() if k != "device"}
    cli("queue", "report", rows=[row], error="invalid_queue_report")
    legacy = cli("queue", "report", "--no-deduplicate", rows=[row, row])
    assert legacy["count"] == 2 and legacy["pending_reviews"] == ["relay-two"]
    cli("queue", "report", "--deduplicate", "--no-deduplicate", rows=[ROW], error="usage")


def test_targets_invalid_identity(cli):
    bad = [dict(ROW, version=v) for v in (False, True, 0, -1, 1.0, 2**53, "1", None)]
    bad += [
        dict(ROW, **{key: v})
        for key in TARGET
        if key != "version"
        for v in ("", "x/y", "x" * 65, 1)
    ]
    bad += [{k: v for k, v in ROW.items() if k != key} for key in TARGET]
    for row in bad:
        with pytest.raises(ValueError):
            planner.review_targets([row])
        cli("queue", "report", "--targets", rows=[row], error="invalid_queue_report")


def test_advice_freshness_overrides_snapshot():
    last = {"state": "current", "revision": "a" * 64}
    for report in ("stale", "inactive", "unobserved", "clock_changed", None):
        assert (
            memory_service.sync_advice({"sync_report": report, "last_sync": last})
            == "check_watcher"
        )


def test_advice_current_needs_revision():
    def action(revision):
        last = {"state": "current", "revision": revision}
        return memory_service.sync_advice({"sync_report": "recent", "last_sync": last})

    assert action("a0" * 32) == "compare_revisions"
    for malformed in (None, False, 5, "A" * 64, "a" * 63, "g" * 64, "b" * 64 + "\n"):
        assert action(malformed) == "no_snapshot"


def test_advice_no_false_delivery():
    for state, expected in [
        ("conflict", "inspect_conflict"),
        ("offline", "retry_later"),
        ("blocked", "stop"),
        ("forgotten", "stop"),
        ("unexpected", "stop"),
        (None, "stop"),
    ]:
        last = {"state": state, "revision": "a" * 64}
        assert memory_service.sync_advice({"sync_report": "recent", "last_sync": last}) == expected


def test_advice_unpaired_and_no_side_effects(tmp_path, cli, monkeypatch):
    args = ("memory", "service", "notes")
    for action in ("enable", "start", "stop", "disable"):
        cli(*args, action, "--advice", error="usage")
    monkeypatch.setattr(memory_service, "manage", lambda *args: {"running": False})
    default = cli(*args, "status")
    assert "advice" not in default
    assert cli(*args, "status", "--advice") == default | {"advice": "check_watcher"}
    assert not (tmp_path / SPACE).exists()
