"""Local-only review accounting. The Codex stub emits no actual model calls."""

import argparse
import hashlib
import io
import json
import sys
from contextlib import closing

import pytest

from local_mcp import devices, dispatch, pair, remote, usage
from local_mcp.server import invoke
from local_mcp.store import SPACE, Board, Problem


def trace(thread="fresh-1", **updates):
    counts = {
        "input_tokens": 80,
        "cached_input_tokens": 60,
        "output_tokens": 6,
        "reasoning_output_tokens": 3,
        "cache_write_input_tokens": 0,
    }
    rows = [
        {"type": "thread.started", "thread_id": thread},
        {"type": "turn.started"},
        {"type": "item.completed", "item": {"text": "NEVER_SAVE_ME"}},
        {"type": "turn.completed", "usage": counts | updates},
    ]
    return b"".join(json.dumps(row).encode() + b"\n" for row in rows)


@pytest.fixture
def queue(tmp_path, monkeypatch):
    parser = argparse.ArgumentParser()
    dispatch.add_parser(parser.add_subparsers(required=True))

    def call(*args, raw=b""):
        with monkeypatch.context() as patch:
            patch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(raw)))
            return dispatch.run(tmp_path, parser.parse_args(["queue", *args]))

    def request(argv, payload, timeout):
        counters = {
            "prompt_tokens": 100,
            "output_tokens": 10,
            "replayed": 0,
            "cached_input_tokens": 40,
        }
        return json.dumps(
            {"id": json.loads(payload)["id"], "answer": "ok", "metrics": counters}
        ).encode()

    binding = {"host": "test", "worker": "/worker", "timeout": 1, "fingerprint": "a" * 64}
    monkeypatch.setattr(devices, "get", lambda *a, **kw: binding)
    monkeypatch.setattr(remote, "_request", request)
    with closing(Board(tmp_path, "owner")) as board:
        for task in ("left", "right"):
            invoke(
                board,
                "work_create",
                {"task": task, "goal": "review", "context": "counts", "next_step": "verify"},
            )
            call("add", task, "--device", "test")
    call("run")
    return call


def report(export, **opts):
    return dispatch._report(io.BytesIO(json.dumps(export).encode()), inference=True, **opts)


def test_pinned_usage_export_and_independent_codex_runs(queue, tmp_path):
    left = queue("receipt", "left", "--usage")
    review = left["review"]
    args = ("record-codex", "left", "--expect-version", "1", "--expect-review", review)
    assert queue(*args, raw=trace())["recorded"]
    assert not queue(*args, raw=trace())["recorded"]
    assert queue(*args, raw=trace("fresh-2"))["recorded"]
    with pytest.raises(Problem, match="codex_usage_conflict"):
        queue(*args, raw=trace(output_tokens=8))
    with pytest.raises(Problem, match="receipt_mismatch"):
        queue(*args[:-1], "wrong", raw=trace("fresh-3"))
    with pytest.raises(Problem, match="receipt_mismatch"):
        queue(*args[:3], "2", *args[4:], raw=trace("fresh-3"))
    other = queue("receipt", "right")["review"]
    with pytest.raises(Problem, match="codex_usage_conflict"):
        queue(
            "record-codex", "right", "--expect-version", "1", "--expect-review", other, raw=trace()
        )
    path = tmp_path / SPACE / "workspace.sqlite3"
    prior = path.read_bytes()
    assert b"NEVER_SAVE_ME" not in prior and b"fresh-1" not in prior
    first = queue("usage", "left")
    assert first["items"] == [left["usage"]] and len(first["codex"]) == 2
    assert first == queue("usage", "left", "left") and path.read_bytes() == prior
    assert queue("usage", "right")["codex"] == []
    assert queue("receipt", "left", "--usage") == left
    merged = {k: v * 3 for k, v in first.items()}
    totals = report(merged)
    assert totals["deduplication"] == {
        "input_rows": 3,
        "duplicate_rows": 2,
        "input_codex_runs": 6,
        "duplicate_codex_runs": 4,
    }
    assert totals["count"] == 1 and totals["pending_reviews"] == [review]
    assert totals["inference"] == report(first)["inference"]
    by = totals["inference"]["by_source"]
    assert by["worker"]["new_tokens"] == 70
    assert by["codex"]["records"] == 2 and by["codex"]["new_tokens"] == 52
    combined = totals["inference"]["combined"]
    assert combined == {
        "records": 3,
        "input_tokens": 260,
        "cached_input_tokens": 160,
        "uncached_input_tokens": 100,
        "output_tokens": 22,
        "total_tokens": 282,
        "new_tokens": 122,
        "cache_hit_rate": 160 / 260,
    }
    assert report(merged, deduplicate=False)["inference"]["combined"]["new_tokens"] == 366


@pytest.mark.parametrize(
    "bad",
    [
        b"",
        b"not-json",
        trace() + trace(),
        trace() + b"{}\n",
        trace().split(b"\n", 1)[1],
        trace().replace(b'"turn.started"', b'"turn.completed"'),
        trace(input_tokens=True),
        trace(cached_input_tokens=81),
        trace(cached_input_tokens=-1),
        trace(output_tokens=2**31),
        trace().replace(b'"output_tokens": 6', b'"output_tokens": 6, "output_tokens": 6'),
        trace().replace(b'"fresh-1"', b'"/private/file"'),
        pytest.param(b" " * (2 * 1024 * 1024 + 1), id="oversize"),
    ],
)
def test_invalid_or_multiple_turns_do_not_create_a_measurement(bad):
    with pytest.raises(Problem, match="invalid_codex_usage"):
        usage.codex_turn(io.BytesIO(bad))


def test_unknown_cache_and_replay_do_not_invent_token_savings():
    fresh = {
        "dispatched": True,
        "metrics": {"prompt_tokens": 100, "output_tokens": 14, "replayed": 0},
    }
    replay = {
        "dispatched": True,
        "metrics": {"replayed": 1, "prompt_tokens": 99, "output_tokens": 4},
    }
    data = report({"items": [fresh, replay]})["inference"]["combined"]
    assert data["records"] == 1 and data["total_tokens"] == 114
    assert data["cache_hit_rate"] is None and data["new_tokens"] is None
    counts = usage.codex_turn(io.BytesIO(trace(cached_input_tokens=None)))
    assert usage.summary([], [counts])["combined"]["new_tokens"] is None
    zero = usage.codex_turn(io.BytesIO(trace(cached_input_tokens=0)))
    assert usage.summary([], [zero])["combined"]["new_tokens"] == 86
    assert usage.summary([replay], [zero])["combined"]["cache_hit_rate"] == 0
    unknown = usage.codex_turn(
        io.BytesIO(trace().split(b'{"type": "turn.completed"')[0] + b'{"type":"turn.failed"}\n')
    )
    assert usage.summary([fresh], [unknown])["combined"]["total_tokens"] is None
    assert usage.summary([{"dispatched": True}], [zero])["combined"]["new_tokens"] is None


def test_report_rejects_conflicts_unlinked_rows_and_unbounded_inputs(queue):
    row = queue("usage", "left")["items"][0]
    rec = usage.codex_turn(io.BytesIO(trace())) | {k: row[k] for k in ("task", "review", "version")}
    for change in (
        {"task": "other"},
        {"version": True},
        {"review": "unused"},
        {"extra": "private"},
        {"run_id": "x"},
        {"cached_input_tokens": 81},
        {"output_tokens": 3},
    ):
        with pytest.raises(Problem, match="invalid_queue_report"):
            report({"items": [row], "codex": [rec, rec | change]})
    with pytest.raises(Problem, match="invalid_queue_report"):
        report({"items": [row], "codex": [rec] * 128})
    bad = dict(row, metrics=dict(row["metrics"], cached_input_tokens=101))
    with pytest.raises(Problem, match="invalid_queue_report"):
        report({"items": [bad]})


@pytest.mark.parametrize("valid", [True, False])
def test_explicit_queue_review_collects_only_counters_and_never_restarts(
    queue, tmp_path, capsys, monkeypatch, valid
):
    review = queue("receipt", "left")["review"]
    scoped = pair.imported_review(tmp_path, review)
    assert "--ephemeral" in scoped and "--ignore-user-config" in scoped
    stub = tmp_path / "stub.py"
    stub.write_text(
        "import pathlib,sys\n"
        "assert '--json' in sys.argv and 'read-only' in sys.argv\n"
        "pathlib.Path(sys.argv[sys.argv.index('-o')+1]).write_text('Final answer')\n"
        f"sys.stdout.buffer.write({trace() if valid else b'private trace'!r})\n"
    )
    monkeypatch.setattr(
        sys, "argv", ["relay", "--project", str(tmp_path), "codex", "--task", review]
    )
    monkeypatch.setattr(
        pair, "imported_review", lambda *a: [sys.executable, "-IB", str(stub), *scoped[2:]]
    )
    with pytest.raises(SystemExit) as done:
        pair.main()
    assert done.value.code == 0
    stdout, stderr = capsys.readouterr()
    assert stdout.strip() == "Final answer" and ("unavailable" in stderr) == (not valid)
    calls = queue("usage", "left")["codex"]
    assert len(calls) == int(valid)
    if valid:
        assert calls[0]["run_id"] == hashlib.sha256(b"fresh-1").hexdigest()


@pytest.mark.parametrize("state", ["uncertain", "checked", "review"])
def test_missing_dispatch_measurement_invalidates_combined_total(state):
    codex = [usage.codex_turn(io.BytesIO(trace()))]
    res = usage.summary([{"status": state}], codex)
    assert res["combined"]["new_tokens"] is None
    assert res["by_source"]["codex"]["new_tokens"] == 26
    res = usage.summary([{"status": state, "dispatched": False}], codex)
    assert res["combined"]["new_tokens"] == 26
