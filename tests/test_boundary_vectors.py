"""Accepted first-round cases from the mixed Relay boundary-test trial."""

import json
from contextlib import closing

import pytest

from local_mcp import devices, pair, remote, server
from local_mcp.store import Board, Problem


def test_schema_boundaries_for_claims_and_task_inputs():
    assert not server.valid(9, server.TTL["ttl_seconds"])
    assert not server.valid(7201, server.TTL["ttl_seconds"])
    assert server.valid("a" * 64, server.KEY["task"])
    assert not server.valid("a" * 65, server.KEY["task"])
    assert server.valid(["a"] * 8, server.BODY["files"])
    assert not server.valid(["a"] * 9, server.BODY["files"])


def test_device_and_task_names_have_distinct_rules():
    assert devices._name("a" * 48) == "a" * 48
    assert devices._name("a.") == "a."
    for invalid in (".a", "a" * 49):
        with pytest.raises(Problem, match="invalid_device_name"):
            devices._name(invalid)
    assert not server.valid("a.", server.KEY["task"])
    assert server.valid("a-", server.KEY["task"])


def test_worker_flag_is_not_a_duration():
    def parse(field):
        packet = {"id": "test", "answer": "ok", "metrics": {field: 2}}
        return remote._parse(json.dumps(packet).encode(), "test")

    assert parse("generation_ms") == ("ok", {"generation_ms": 2})
    with pytest.raises(Problem, match="invalid_worker_response"):
        parse("replayed")


def test_scoped_participant_cannot_disable_history_for_other_clients():
    def can_read_history(limited):
        tools = server.tools("participant", limited)
        read = next(tool for tool in tools if tool["name"] == "work_read")
        return "before" in read["inputSchema"]["properties"]

    assert not can_read_history(True)
    assert can_read_history(False)


def create(board, task):
    fields = {"task": task, "goal": "test", "context": "draft", "next_step": "review"}
    server.invoke(board, "work_create", fields)


def test_owner_loses_lease_on_exact_expiry_second(tmp_path):
    now = 1000
    with closing(Board(tmp_path, "tester", lambda: now)) as board:
        create(board, "item")
        server.invoke(board, "work_claim", {"task": "item", "version": 1, "ttl_seconds": 30})
        now += 29
        assert server.invoke(board, "work_read", {"task": "item"})["mine"]
        now += 1
        assert not server.invoke(board, "work_read", {"task": "item"})["mine"]


def test_nonzero_cursor_survives_idle_poll_and_does_not_skip_overflow(tmp_path):
    with closing(Board(tmp_path, "tester")) as board:
        create(board, "item1")
        idle = server.invoke(board, "workspace_brief", {"after": 1})
        assert idle["cursor"] == 1 and not idle["tasks"] and not idle["more"]
        for i in range(2, 23):
            create(board, f"item{i}")
        page = server.invoke(board, "workspace_brief", {"after": idle["cursor"]})
        assert page["cursor"] == 21 and len(page["tasks"]) == 20 and page["more"]
        last = server.invoke(board, "workspace_brief", {"after": page["cursor"]})
        assert [task["task"] for task in last["tasks"]] == ["item22"]


def test_publication_hold_then_file_drift_take_priority_over_rechecking():
    item = {
        "task": "test",
        "version": 1,
        "input_digest": "fixture",
        "publication": "hold",
        "dependency_status": "ready",
        "dependencies": [],
        "changed_files": ["input.txt"],
        "missing_files": [],
        "state": "done",
        "verification": "required",
        "receipt": None,
        "rechecking": False,
    }
    assert pair.preflight(item)["decision"] == "wait"
    item["publication"] = "ready"
    assert pair.preflight(item)["decision"] == "review"


def test_partial_dependency_grant_removes_review_token_only_for_scoped_view():
    item = {
        "dependencies": [{"task": "alpha"}, {"task": "beta"}],
        "review_token": "fixture",
    }
    partial = server.shared_item(item, False, {"alpha"})
    assert partial["dependencies"] == [{"task": "alpha"}]
    assert partial["unshared_dependencies"] and "review_token" not in partial
    complete = server.shared_item(item, False, {"alpha", "beta"})
    assert complete["review_token"] == "fixture" and not complete.get("unshared_dependencies")
