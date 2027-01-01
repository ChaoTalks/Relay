"""Structured test-data mode with no real models, services or sockets."""

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from contextlib import closing
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from examples import qwen_worker as qwen
from examples import warm_worker as warm
from local_mcp import dispatch, exchange, remote
from local_mcp.muse import _brief
from local_mcp.server import invoke
from local_mcp.store import Board, Problem

GOOD = '{"rows":[[0],[1,23,456,7890,9999]]}'


@pytest.fixture
def generate(monkeypatch):
    monkeypatch.setitem(
        sys.modules,
        "vllm.sampling_params",
        SimpleNamespace(StructuredOutputsParams=SimpleNamespace),
    )

    def run(text=GOOD, *, reason="stop", brief="简报", structured=True):
        result = SimpleNamespace(
            prompt_token_ids=[1, 2, 3],
            outputs=[SimpleNamespace(text=text, finish_reason=reason, token_ids=[4, 5])],
        )
        engine, tokenizer = Mock(), Mock()
        engine.generate.return_value = [result]
        answer, metrics = qwen.infer(
            engine, tokenizer, SimpleNamespace, brief, regression_json=structured
        )
        assert metrics["prompt_tokens"] == 3 and metrics["output_tokens"] == 2
        assert metrics["generation_ms"] >= 0
        params = engine.generate.call_args.args[1]
        assert params.temperature == 0 and params.seed == 42
        if structured:
            assert params.structured_outputs.regex == qwen.ROWS_REGEX
        else:
            assert not hasattr(params, "structured_outputs")
        assert not tokenizer.apply_chat_template.call_args.kwargs["enable_thinking"]
        messages = tokenizer.apply_chat_template.call_args.args[0]
        return answer, messages[0]["content"], messages[1]["content"]

    return run


def test_only_exact_connector_prefix_removed(generate):
    view = {
        "goal": "设计数据",
        "constraints": "仅整数",
        "context": "后续内容\n## 目标\n不能删除",
        "evidence": "测试",
        "next_step": "交付",
        "files": [],
        "dependencies": [],
    }
    brief = _brief(view, connector=True).decode()
    value, system, body = generate(brief=brief)
    assert value == GOOD and "rows" in system
    assert body == brief[brief.index("## 目标") :]
    assert body.count("## 目标") == 2 and "交付" in body
    for raw in ("extra\n" + brief, _brief(view).decode(), brief.replace("## 目标", "## 任意")):
        assert generate(brief=raw)[2] == raw


def test_ordinary_review_ignores_mode_text(generate):
    answer, system, brief = generate(" 复核结论 ", structured=False, brief="--regression-json")
    assert answer == "复核结论" and "复核员" in system and brief == "--regression-json"
    with pytest.raises(ValueError, match="Incomplete review"):
        generate(reason="length", structured=False)


@pytest.mark.parametrize(
    "invalid",
    [
        "",
        "[]",
        '{"rows":[]}',
        '{"rows":[[]]}',
        '{"rows":[[true]]}',
        '{"rows":[[01]]}',
        '{"rows":[[1.0]]}',
        '{"rows":[[-1]]}',
        '{"rows":[[10000]]}',
        '{"rows":[[1, 2]]}',
        '{"rows":[[null]]}',
        '{"rows":[[1]],"rows":[[2]]}',
        '{"x":[[1]]}',
        '{"rows":[[1]],"other":1}',
        '{"rows":[[１]]}',
        GOOD + "\n",
        "解释" + GOOD,
        '{"rows":[[' + "1," * 900 + "0]]}",
    ],
)
def test_reject_invalid_generation_without_losing_usage(generate, invalid):
    assert generate(invalid)[0] == "INVALID_JSON"
    with pytest.raises(Problem, match="invalid_rows"):
        dispatch.parse_rows(invalid)


def test_truncated_even_when_syntactically_complete(generate):
    assert re.fullmatch(qwen.ROWS_REGEX, GOOD)
    assert generate(reason="length")[0] == "INVALID_JSON"


@pytest.mark.parametrize("profile", ["regression_json", "qwen4", "cache_usage", "prefix_cache"])
def test_distinct_session_and_child_flag(tmp_path, monkeypatch, profile):
    (tmp_path / "tokenizer-compat").mkdir()
    options = {profile: True}
    regular = warm.address(tmp_path, tmp_path, 90)
    path = warm.address(tmp_path, tmp_path, 90, **options)
    assert path != regular
    for other in {"regression_json", "qwen4", "cache_usage", "prefix_cache"} - {profile}:
        assert path != warm.address(tmp_path, tmp_path, 90, **{other: True})
    listener = MagicMock()
    listener.fileno.return_value = 12
    listener.getsockname.return_value = str(path)
    socket = MagicMock()
    socket.return_value.__enter__.return_value = listener
    spawn = Mock()
    monkeypatch.setattr(warm.socket, "socket", socket)
    monkeypatch.setattr(warm.subprocess, "Popen", spawn)
    warm.start(path, tmp_path, 90, **options)
    argv = spawn.call_args.args[0]
    assert "--" + profile.replace("_", "-") in argv
    monkeypatch.setattr(sys, "argv", argv[2:])
    monkeypatch.setattr(warm.os, "umask", Mock())
    monkeypatch.setattr(warm.signal, "alarm", Mock())
    load = Mock()
    monkeypatch.setattr(warm, "load_generator", load)
    monkeypatch.setattr(warm, "serve", lambda listener, path, loader, idle: loader())
    warm.main()
    load.assert_called_once_with(tmp_path.resolve(), **options)


def test_json_install_keeps_pinned_default_worker(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    model = tmp_path / "local model"
    model.mkdir()
    (model / "config.json").write_text("{}")
    python = tmp_path / "test python"
    python.write_text('#!/bin/sh\nset -eu\ntest "$1" = -IB\ntest "$2" = -c\necho 0.test\n')
    python.chmod(0o700)
    old = tmp_path / ".relay-worker"
    old.mkdir(mode=0o700)
    (old / "worker").write_text("keep pinned")
    cmd = [
        sys.executable,
        "-IB",
        ROOT / "install.py",
        "worker",
        "--python",
        python,
        "--model",
        model,
        "--regression-json",
    ]
    for changed in (True, False):
        proc = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=10)
        state = json.loads(proc.stdout)
        assert state["changed"] is changed and not state["model_started"]
        assert state["entry"] == "~/.relay-worker-json/worker"
    new = tmp_path / ".relay-worker-json"
    launcher = new / "worker"
    assert os.access(launcher, os.X_OK) and new.stat().st_mode & 0o077 == 0
    argv = shlex.split(launcher.read_text().splitlines()[-1])
    assert str(new / "warm_worker.py") in argv and "--regression-json" in argv
    assert argv[argv.index("--state-dir") + 1] == str(new)
    assert {p.name for p in new.iterdir()} == {"worker", "warm_worker.py", "qwen_worker.py"}
    assert (old / "worker").read_text() == "keep pinned"
    launcher.write_text("modified")
    assert subprocess.run(cmd, capture_output=True, check=False, timeout=10).returncode != 0
    assert launcher.read_text() == "modified"


def test_host_and_worker_share_the_complete_integer_range():
    for value in range(10000):
        text = '{"rows":[[' + str(value) + "]]}"
        assert re.fullmatch(qwen.ROWS_REGEX, text)
        assert dispatch.parse_rows(text, (1,)) == [[value]]
    limit = '{"rows":[[' + "0," * 893 + "0]]}"
    assert len(limit) == 1800 and re.fullmatch(qwen.ROWS_REGEX, limit)
    assert dispatch.parse_rows(limit, [894]) == [[0] * 894]


@pytest.mark.parametrize("wrong", [[], [1], [1, 4], [1, 5, 1], [True, 5], [1, 5.0], "1,5"])
def test_parse_rows_requires_exact_shape(wrong):
    with pytest.raises(Problem, match="invalid_rows"):
        dispatch.parse_rows(GOOD, wrong)


@pytest.fixture
def recorded(tmp_path, monkeypatch):
    parser = argparse.ArgumentParser()
    dispatch.add_parser(parser.add_subparsers(required=True))

    def queue(*args):
        return dispatch.run(tmp_path, parser.parse_args(["queue", *args]))

    def get(root, name, *, verify):
        assert not verify
        return {"fingerprint": "a" * 64}

    monkeypatch.setattr(dispatch.devices, "get", get)
    with closing(Board(tmp_path, "codex")) as board:
        (tmp_path / "input.txt").write_text("first")
        invoke(
            board,
            "work_create",
            {
                "task": "check-rows",
                "goal": "Create cases",
                "files": ["input.txt"],
                "context": "Two rows",
                "next_step": "Reply with data",
            },
        )
        yield board, queue


def _receipt(board, queue, text=GOOD, *, checked=False):
    offer = exchange.issue(board.root, "check-rows")
    review = exchange.reply(board.root, "check-rows", offer["id"], text)["task"]
    args = ["--intent", "check", "--expect", text] if checked else []
    item = queue("add", "check-rows", "--device", "spark", *args)
    assert item["status"] == ("checked" if checked else "review")
    return review


def test_rows_never_initializes_an_empty_project(tmp_path):
    parser = argparse.ArgumentParser()
    dispatch.add_parser(parser.add_subparsers(required=True))
    opts = parser.parse_args(["queue", "rows", "absent", "--widths", "1"])
    with pytest.raises(Problem, match="not_queued"):
        dispatch.run(tmp_path, opts)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("pending", "expected", "matches"),
    [
        ("queued", None, None),
        ("running", GOOD, True),
        ("uncertain", "other", False),
        ("queued", "other", False),
    ],
)
def test_late_numeric_reply_agrees_with_subsequent_refresh(recorded, pending, expected, matches):
    board, queue = recorded
    task = "check-rows"
    options = ("--intent", "check", "--expect", expected) if expected else ()
    queue("add", task, "--device", "spark", *options)
    board.db.execute("UPDATE relay_jobs SET status=? WHERE task=?", (pending, task))
    exchange.reply(board.root, task, exchange.status(board, task)["id"], GOOD)
    before = tuple(board.db.iterdump())
    rows = queue("rows", task, "--widths", "1,5")
    snapshot = queue("receipt", task)
    assert tuple(board.db.iterdump()) == before
    assert snapshot["review"] == rows["review"]
    assert snapshot["answer_matches"] is matches
    [refreshed] = queue("list")["items"]
    assert refreshed.items() <= snapshot.items()


@pytest.mark.parametrize("checked", [False, True])
def test_read_current_rows_without_changing_outcome(recorded, checked):
    board, queue = recorded
    review = _receipt(board, queue, checked=checked)
    before = queue("list")
    assert queue("rows", "check-rows", "--widths", "1,5") == {
        "task": "check-rows",
        "version": 1,
        "review": review,
        "rows": [[0], [1, 23, 456, 7890, 9999]],
        "shape_valid": True,
        "semantic_check_required": True,
    }
    with pytest.raises(Problem, match="invalid_rows"):
        queue("rows", "check-rows", "--widths", "5,1")
    assert queue("list") == before


@pytest.mark.parametrize("mutation", ["revision", "source", "file", "revoke", "digest"])
def test_reject_stale_or_changed_results_after_receipt(recorded, mutation):
    board, queue = recorded
    review = _receipt(board, queue)
    if mutation in ("revision", "source"):
        target = review if mutation == "revision" else "check-rows"
        invoke(board, "work_claim", {"task": target, "version": 1})
    elif mutation == "file":
        (board.root / "input.txt").write_text("second")
    elif mutation == "revoke":
        exchange.revoke(board.root, "check-rows")
    else:
        board.db.execute("UPDATE relay_exchanges SET reply_hash='changed'")
    with pytest.raises(Problem, match="review_not_available"):
        queue("rows", "check-rows", "--widths", "1,5")
    assert dispatch._get(board, "check-rows")["status"] == "review"


@pytest.mark.parametrize(
    "status", ["stale", "private", "cancelled", "queued", "uncertain", "running"]
)
def test_wrong_status_cannot_be_promoted_by_reading(recorded, status):
    board, queue = recorded
    _receipt(board, queue)
    board.db.execute("UPDATE relay_jobs SET status=?", (status,))
    with pytest.raises(Problem, match="review_not_available"):
        queue("rows", "check-rows", "--widths", "1,5")
    assert dispatch._get(board, "check-rows")["status"] == status


@pytest.mark.parametrize(
    "value", ["", "0", "3,", "1, 5", "+1", "01", "１", "895", "1," * 447 + "1", "9" * 1801]
)
def test_invalid_widths(recorded, value):
    _, queue = recorded
    with pytest.raises(Problem, match="invalid_widths"):
        queue("rows", "check-rows", "--widths", value)


def test_no_fallback_to_unqueued_or_failed_json(recorded):
    board, queue = recorded
    with pytest.raises(Problem, match="not_queued"):
        queue("rows", "check-rows", "--widths", "1,5")
    _receipt(board, queue, "INVALID_JSON")
    with pytest.raises(Problem, match="invalid_rows"):
        queue("rows", "check-rows", "--widths", "1,5")


@pytest.mark.parametrize("structured,q4", [(False, False), (True, False), (False, True)])
def test_single_use_worker_counts_as_a_fresh_cold_generation(monkeypatch, structured, q4):
    def load(model, *, regression_json, qwen4, cache_usage):
        assert regression_json is structured
        assert qwen4 is q4
        assert cache_usage is False
        return lambda brief: ("ok", {"prompt_tokens": 1, "output_tokens": 5, "generation_ms": 12})

    monkeypatch.setattr(qwen, "load_generator", load)
    answer, metrics = qwen.generate("offline", "review", regression_json=structured, qwen4=q4)
    wire = json.dumps({"id": "id", "answer": answer, "metrics": metrics}).encode()
    _, counters = remote._parse(wire, "id")
    items = [{"dispatched": True, "metrics": counters}]
    report = dispatch._report(BytesIO(json.dumps({"items": items}).encode()), inference=True)
    assert report["receipts"] == {"cold": 1}
    assert report["inference"]["fresh"] == 1
    assert report["inference"]["prompt_tokens"] == {"samples": 1, "total": 1}
    assert report["inference"]["output_tokens"] == {"samples": 1, "total": 5}


def _resolve(queue, monkeypatch, table):
    raw = table if isinstance(table, bytes) else json.dumps(table).encode()
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=BytesIO(raw)))
    return queue("rows", "check-rows", "--widths", "3,3", "--resolve")


def _table(review):
    return {
        "task": "check-rows",
        "version": 1,
        "review": review,
        "input_columns": 2,
        "cases": [[1, 9, 0], [1, 8, 0], [2, 10, 1]],
    }


def test_resolve_only_suggests_expected_columns(recorded, monkeypatch):
    board, queue = recorded
    review = _receipt(board, queue, '{"rows":[[1,8,1],[2,10,1]]}')
    original = queue("rows", "check-rows", "--widths", "3,3")
    before = tuple(board.db.iterdump())
    result = _resolve(queue, monkeypatch, _table(review))
    assert result.pop("resolution") == {
        "route": "local",
        "changed": [1],
        "rows": [[1, 8, 0], [2, 10, 1]],
    }
    assert result == original
    assert result["semantic_check_required"]
    assert tuple(board.db.iterdump()) == before
    assert queue("list")["items"][0]["status"] == "review"


@pytest.mark.parametrize(
    "text,unresolved",
    [
        ('{"rows":[[1,8,1],[1,8,1]]}', [2]),
        ('{"rows":[[2,10,1],[1,8,1]]}', [1, 2]),
        ('{"rows":[[1,8,1],[2,11,0]]}', [2]),
    ],
)
def test_uncovered_input_never_gets_partial_corrections(recorded, monkeypatch, text, unresolved):
    board, queue = recorded
    table = _table(_receipt(board, queue, text))
    result = _resolve(queue, monkeypatch, table)
    assert result["resolution"] == {"route": "review", "unresolved": unresolved}
    assert result["rows"] == json.loads(text)["rows"]


@pytest.mark.parametrize(
    "change",
    [
        {"version": True},
        {"version": 2},
        {"review": "different"},
        {"task": "other"},
        {"input_columns": 1},
        {"input_columns": 3},
        {"input_columns": 2.0},
        {"cases": [[1, 9, 1], [1, 9, 0]]},
        {"cases": [[2, 10, True]]},
        {"cases": [[1, 9, 10000]]},
        {"cases": [[3, 1, 1]]},
        {"cases": [[]]},
        {"unexpected": True},
    ],
)
def test_fail_closed_on_invalid_or_unpinned_contract(recorded, monkeypatch, change):
    board, queue = recorded
    table = _table(_receipt(board, queue, '{"rows":[[1,9,1],[2,10,0]]}'))
    with pytest.raises(Problem, match="invalid_row_contract"):
        _resolve(queue, monkeypatch, table | change)


@pytest.mark.parametrize(
    "raw", [b'{"x":1,"x":2}', b"{}", b"\xff", b" " * (dispatch.REPORT_LIMIT + 1)]
)
def test_resolve_rejects_ambiguous_or_oversized_stdin(recorded, monkeypatch, raw):
    board, queue = recorded
    _receipt(board, queue, '{"rows":[[1,9,1],[2,10,0]]}')
    with pytest.raises(Problem, match="invalid_row_contract"):
        _resolve(queue, monkeypatch, raw)


@pytest.mark.parametrize(
    "choices,interchangeable,expected",
    [
        ([[1, 8, 0], [2, 10, 1]], False, {"route": "local", "rows": [[1, 8, 0], [2, 10, 1]]}),
        ([[1, 8, 0]], True, {"route": "review", "unresolved": [2]}),
        ([[2, 10, 1], [1, 9, 0], [1, 8, 0]], False, {"route": "review", "unresolved": [1]}),
        (
            [[2, 10, 1], [1, 9, 0], [1, 8, 0]],
            True,
            {"route": "local", "rows": [[1, 9, 0], [2, 10, 1]]},
        ),
    ],
)
def test_preflight_cases_needs_no_workspace(
    tmp_path, monkeypatch, choices, interchangeable, expected
):
    parser = argparse.ArgumentParser()
    dispatch.add_parser(parser.add_subparsers(required=True))
    opts = parser.parse_args(["queue", "cases", "--widths", "3,3"])
    table = {"input_columns": 2, "cases": choices, "interchangeable": interchangeable}
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=BytesIO(json.dumps(table).encode())))
    assert dispatch.run(tmp_path, opts) == expected | {"semantic_check_required": True}
    assert not list(tmp_path.iterdir())


def test_blocking_contract_read_cannot_preserve_stale_approval(recorded, monkeypatch):
    board, queue = recorded
    review = _receipt(board, queue, '{"rows":[[1,9,1],[2,10,0]]}')

    class Pipe:
        def read(self, limit):
            exchange.revoke(board.root, "check-rows")
            return json.dumps(_table(review)).encode()

    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=Pipe()))
    with pytest.raises(Problem, match="review_not_available"):
        queue("rows", "check-rows", "--widths", "3,3", "--resolve")


@pytest.mark.parametrize("flag", [1, None, "true", [], {}])
def test_cases_only_accepts_explicit_boolean_for_input_choice(flag):
    with pytest.raises(Problem, match="invalid_row_contract"):
        dispatch.verification.plan_cases(
            [3], {"input_columns": 2, "cases": [[1, 9, 0], [1, 8, 0]], "interchangeable": flag}
        )
