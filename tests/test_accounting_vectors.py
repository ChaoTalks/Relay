"""Boundary pairs for Relay's queue report and bounded worker replies."""

import io
import json

import pytest

from local_mcp import dispatch, remote
from local_mcp.store import Problem


def report(*items):
    return dispatch._report(io.BytesIO(json.dumps({"items": items}).encode()))


def test_report_accepts_full_item_count_and_exact_byte_limit():
    assert report(*([{}] * 128))["count"] == 128
    with pytest.raises(Problem, match="invalid_queue_report"):
        report(*([{}] * 129))
    raw = b'{"items":[]}'.ljust(256 * 1024)
    assert dispatch._report(io.BytesIO(raw))["count"] == 0
    with pytest.raises(Problem, match="queue_report_too_large"):
        dispatch._report(io.BytesIO(raw + b" " * 1024))


def test_worker_reply_bytes_and_duration_bit_limit():
    raw = b'{"id":"probe","answer":"ok"}'.ljust(32 * 1024)
    assert remote._parse(raw, "probe") == ("ok", {})
    with pytest.raises(Problem, match="worker_response_too_large"):
        remote._parse(raw + b" " * 1024, "probe")

    def reply(exponent):
        data = {"id": "probe", "answer": "ok", "metrics": {"generation_ms": 2**exponent}}
        return remote._parse(json.dumps(data).encode(), "probe")

    assert reply(30) == ("ok", {"generation_ms": 2**30})
    with pytest.raises(Problem, match="invalid_worker_response"):
        reply(31)


def test_verified_route_does_not_turn_judgment_into_a_checked_result():
    row = {
        "task": "one",
        "version": 1,
        "device": "lab",
        "review": "r1",
        "status": "checked",
        "route": "verified",
        "intent": "check",
    }
    assert report(row)["next_actions"] == {"reuse": 1}
    with pytest.raises(Problem, match="invalid_queue_report"):
        report({**row, "intent": "judgment"})


def test_generation_time_sample_count_distinguishes_missing_from_zero():
    zero = {"metrics": {"generation_ms": 0}}
    assert report({"metrics": {}}, zero)["timings"]["generation_ms"] == {"total": 0, "samples": 1}
    assert report({"metrics": {"generation_ms": 3}}, zero)["timings"]["generation_ms"] == {
        "total": 3,
        "samples": 2,
    }


def test_missing_load_and_overspend_do_not_contribute_zero_residual_samples():
    incomplete = {"round_trip_ms": 3, "metrics": {"generation_ms": 1}}
    exact = {"round_trip_ms": 5, "metrics": {"generation_ms": 3, "load_ms": 2}}
    over = {"round_trip_ms": 5, "metrics": {"generation_ms": 4, "load_ms": 2}}
    assert report(exact, incomplete)["timings"]["residual_ms"] == {"total": 0, "samples": 1}
    assert report(over, incomplete)["timings"]["residual_ms"] == {"total": 0, "samples": 0}


def test_review_work_is_deduplicated_without_hiding_a_receipt():
    row = {
        "task": "one",
        "version": 1,
        "device": "lab",
        "status": "review",
        "route": "codex",
        "review": "review1",
    }
    same = report(row, row)
    different = report(row, dict(row, task="two", review="review2"))
    assert same["pending_reviews"] == ["review1"]
    assert different["pending_reviews"] == ["review1", "review2"]
    assert same["next_actions"] == {"verify": 1}
    assert different["next_actions"] == {"verify": 2}


@pytest.mark.parametrize("field", ["load_ms", "generation_ms"])
@pytest.mark.parametrize("value,valid", [(2**31 - 1, 1), (2**31, 0), (True, 0), (-1, 0)])
def test_worker_timing_boundaries_match_import_without_losing_other_fields(field, value, valid):
    metrics = {"load_ms": 1, "generation_ms": 1, field: value}
    wire = json.dumps({"id": "id", "answer": "ok", "metrics": metrics}).encode()
    if valid:
        remote._parse(wire, "id")
    else:
        with pytest.raises(Problem, match="invalid_worker_response"):
            remote._parse(wire, "id")
    row = {"round_trip_ms": 2**32, "metrics": metrics}
    times = report(row)["timings"]
    assert times[field]["samples"] == times["residual_ms"]["samples"] == valid
    assert times["round_trip_ms"]["total"] == 2**32
    assert times["load_ms"]["samples"] + times["generation_ms"]["samples"] == 1 + valid
