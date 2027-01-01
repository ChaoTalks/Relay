"""Exercise a pinned review without SSH, accounts or models. Child processes use Python only."""

import argparse
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
from pathlib import Path
from threading import Event

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from examples.qwen_worker import read_offer
from local_mcp import devices, dispatch, exchange, muse, remote
from local_mcp.server import invoke
from local_mcp.store import SPACE, Board, Problem

TASK = "private-release-id"
ANSWER = "只能确认本地测试通过。"
METRICS = {"prompt_tokens": 256, "output_tokens": 40, "load_ms": 1200, "generation_ms": 345}


def options(**overrides):
    return argparse.Namespace(
        **{
            "host": "my-spark",
            "worker": "/opt/relay/qwen-review",
            "task": TASK,
            "timeout": 45,
            **overrides,
        }
    )


@pytest.fixture
def host(tmp_path, monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("Unexpected SSH call")

    monkeypatch.setattr(remote, "_request", offline)
    (tmp_path / "internal.txt").write_text("UNSHARED FILE CONTENT")
    with closing(Board(tmp_path, "owner")) as board:
        invoke(
            board,
            "work_create",
            {
                "task": TASK,
                "goal": "Check release claims",
                "context": "OLD HISTORY",
                "next_step": "Review wording",
                "files": ["internal.txt"],
            },
        )
        invoke(board, "work_claim", {"task": TASK, "version": 1})
        invoke(
            board,
            "work_update",
            {
                "task": TASK,
                "version": 2,
                "state": "open",
                "context": "仅单机验证",
                "next_step": "Review wording",
                "evidence": "Two temporary directories",
            },
        )
        yield board


def response(payload, **fields):
    return json.dumps(
        {"id": json.loads(payload)["id"], "answer": ANSWER, **fields}, ensure_ascii=False
    ).encode()


def test_one_brief_on_stdin_and_one_local_review(host, monkeypatch):
    opts = options()
    before = invoke(host, "work_read", {"task": TASK})
    calls = []

    def worker(argv, payload, timeout):
        calls.append(argv)
        assert isinstance(argv, list) and Path(argv[0]).name == "ssh"
        assert argv[-3:] == ["--", opts.host, opts.worker]
        assert {"BatchMode=yes", "StrictHostKeyChecking=yes", "ForwardAgent=no", "-T"} <= set(argv)
        assert timeout == opts.timeout and isinstance(payload, bytes)
        item = read_offer(BytesIO(payload))
        assert set(item) == {"id", "version", "brief"}
        assert item["version"] == 3 and item["id"] == exchange.status(host, TASK)["id"]
        assert "仅单机验证" in item["brief"] and "Two temporary directories" in item["brief"]
        for text in (item["id"], "仅单机验证", "Two temporary directories"):
            assert text not in str(argv)
        for text in (
            str(host.root),
            TASK,
            "OLD HISTORY",
            "internal.txt",
            "UNSHARED FILE CONTENT",
            ".agent-space",
            host.session,
        ):
            assert text not in str(item) and text not in str(argv)
        return response(payload, metrics=METRICS)

    monkeypatch.setattr(remote, "_request", worker)
    result = remote.run(host.root, opts)
    assert result["dispatched"] is True and result["status"] == "answered"
    assert "reply_rejection" not in result
    assert result["metrics"] == METRICS and result["task"].startswith("relay-")
    assert ANSWER not in str(result)
    again = remote.run(host.root, opts)
    assert again["dispatched"] is False and again["status"] == "answered"
    assert again["task"] == result["task"] and len(calls) == 1
    review = invoke(host, "work_read", {"task": result["task"]})
    assert review["context"].endswith(ANSWER) and review["to"] == "codex"
    assert invoke(host, "work_read", {"task": TASK}) == before


@pytest.mark.parametrize(
    "bad",
    [
        {"host": ""},
        {"host": None},
        {"host": "-oForwardAgent=yes"},
        {"host": "worker.example extra"},
        {"host": "a@b@c"},
        {"host": "worker\nnext"},
        {"worker": ""},
        {"worker": 42},
        {"worker": "-c"},
        {"worker": "relative/review"},
        {"worker": "/opt/../review.py"},
        {"worker": "/opt/review.py extra"},
        {"worker": "/opt/review.py;other"},
        {"worker": "/opt/review.py\n"},
        {"timeout": 0},
        {"timeout": 3601},
        {"timeout": True},
        {"timeout": 2.5},
    ],
)
def test_invalid_destination_or_limit_never_dispatches(host, bad):
    with pytest.raises(Problem, match="invalid_ssh_options"):
        remote.run(host.root, options(**bad))
    assert exchange.status(host, TASK) == {"status": "unshared"}


@pytest.mark.parametrize("field,limit", [("host", 512), ("worker", 4096)])
def test_direct_and_paired_destinations_share_length_limits(host, field, limit):
    value = ("a" * limit) if field == "host" else "/" + "a" * (limit - 1)
    exact = options(**{field: value})
    assert remote._command(exact)[-2:] == [exact.host, exact.worker]
    assert devices._command(vars(exact))[-2] == exact.host

    too_long = options(**{field: value + "b"})
    for entry in (remote.run, remote.server_config):
        with pytest.raises(Problem, match="invalid_ssh_options"):
            entry(host.root, too_long)
    with pytest.raises(Problem, match="invalid_ssh_options"):
        devices._command(vars(too_long))
    assert exchange.status(host, TASK) == {"status": "unshared"}


@pytest.mark.parametrize("timeout", [1, 3600])
def test_optional_metrics_at_timeout_boundaries(host, monkeypatch, timeout):
    monkeypatch.setattr(remote, "_request", lambda argv, payload, timeout: response(payload))
    result = remote.run(host.root, options(timeout=timeout))
    assert result["dispatched"] is True and result["status"] == "answered"


def test_changed_files_block_publication_before_dispatch(host):
    (host.root / "internal.txt").write_text("Unreviewed edit")
    with pytest.raises(Problem):
        remote.run(host.root, options())
    assert exchange.status(host, TASK) == {"status": "unshared"}


@pytest.mark.parametrize("kind", ["symlink", "hardlink", "directory"])
def test_unsafe_lock_never_dispatches_or_changes_its_target(host, kind):
    key = exchange.issue(host.root, TASK)["id"]
    lock = host.root / SPACE / f"dispatch-{key}.lock"
    target = host.root / "keep.txt"
    target.write_text("Unrelated data")
    if kind == "symlink":
        lock.symlink_to(target)
    elif kind == "hardlink":
        lock.hardlink_to(target)
    else:
        lock.mkdir()
    with pytest.raises(Problem, match="invalid_dispatch_lock"):
        remote.run(host.root, options())
    assert target.read_text() == "Unrelated data"
    assert exchange.status(host, TASK)["status"] == "open"


def test_retry_same_offer_rejects_well_formed_reply_for_another_id(host, monkeypatch):
    calls = []

    def worker(argv, payload, timeout):
        key = json.loads(payload)["id"]
        calls.append(key)
        if len(calls) == 1:
            raise Problem("transport_unavailable")
        if len(calls) == 2:
            wrong = ("0" if key[0] != "0" else "1") + key[1:]
            return response(payload, id=wrong)
        return response(payload)

    monkeypatch.setattr(remote, "_request", worker)
    for _ in range(2):
        with pytest.raises(Problem):
            remote.run(host.root, options())
        assert exchange.status(host, TASK)["status"] == "open"
    assert remote.run(host.root, options())["status"] == "answered"
    assert len(calls) == 3 and len(set(calls)) == 1


@pytest.mark.parametrize(
    "bad",
    [
        b"\xff",
        b"[]",
        b"{}",
        b'{"id":"truncated"',
        b"{}\n{}",
        {"id": "not-the-issued-id"},
        {"answer": None},
        {"answer": " "},
        {"answer": "password=example"},
        {"answer": "a" * 1801},
        {"extra": "unrecognized"},
        {"metrics": []},
        {"metrics": {"unrecognized": 4}},
        {"metrics": {"prompt_tokens": "12"}},
        {"metrics": {"cached_input_tokens": 0}},
        {"metrics": {"cached_input_tokens": True, "prompt_tokens": 3}},
        {"metrics": {"cached_input_tokens": -1, "prompt_tokens": 3}},
        {"metrics": {"cached_input_tokens": 4, "prompt_tokens": 3}},
        {"metrics": {"output_tokens": True}},
        {"metrics": {"generation_ms": 2.5}},
        {"metrics": {"load_ms": -1}},
        {"metrics": {"generation_ms": 2**31}},
    ],
)
def test_invalid_worker_reply_preserves_offer(host, monkeypatch, bad):
    def worker(argv, payload, timeout):
        return bad if isinstance(bad, bytes) else response(payload, **bad)

    monkeypatch.setattr(remote, "_request", worker)
    with pytest.raises(Problem):
        remote.run(host.root, options())
    assert exchange.status(host, TASK)["status"] == "open"
    assert len(invoke(host, "workspace_brief", {})["tasks"]) == 1


@pytest.mark.parametrize(
    "answer",
    ["字" * 1800, "1/2", "２０/３０", "1/2/3", "\r\n通过\t"],
)
def test_valid_answers_have_no_rejection_category(answer):
    assert muse.reply_rejection(answer) is None


@pytest.mark.parametrize(
    "answer, category",
    [
        (" \r\n", "invalid_text"),
        ("a\x00b", "invalid_text"),
        ("字" * 1801, "length"),
        ("a" * 2401, "length"),
        ("a/b", "path_separator"),
        ("1/a", "path_separator"),
        ("a/1", "path_separator"),
        (r"a\b", "path_separator"),
        ("password=example", "sensitive"),
        ("a/b and password=example", "sensitive"),
        ("a/b.env", "sensitive"),
    ],
)
def test_rejected_answer_keeps_category_out_of_public_errors(host, monkeypatch, answer, category):
    def worker(argv, payload, timeout):
        return response(payload, answer=answer, metrics=METRICS)

    monkeypatch.setattr(remote, "_request", worker)
    with pytest.raises(remote.RejectedReply) as exc:
        remote.run(host.root, options())
    assert exc.value.details == {"error": "invalid_reply"}
    assert str(exc.value) == "invalid_reply"
    usage = exc.value.accounting
    assert set(usage) == {
        "dispatched",
        "metrics",
        "request_bytes",
        "round_trip_ms",
        "reply_rejection",
    }
    assert usage["reply_rejection"] == category and usage["metrics"] == METRICS
    assert exchange._get(host, TASK)["reply_hash"] is None


def test_unclassified_import_error_cannot_supply_a_category(host, monkeypatch):
    def reject(*args):
        raise Problem("invalid_reply", reply_rejection="untrusted")

    monkeypatch.setattr(remote, "_request", lambda argv, payload, timeout: response(payload))
    monkeypatch.setattr(exchange, "reply", reject)
    with pytest.raises(remote.RejectedReply) as exc:
        remote.run(host.root, options())
    assert exc.value.details == {"error": "invalid_reply"}
    assert "reply_rejection" not in exc.value.accounting


@pytest.fixture
def queued(host, monkeypatch):
    parser = argparse.ArgumentParser()
    dispatch.add_parser(parser.add_subparsers(required=True))
    binding = {"host": "offline", "worker": "/worker", "timeout": 1, "fingerprint": "a" * 64}

    def queue(*args):
        return dispatch.run(host.root, parser.parse_args(["queue", *args]))

    monkeypatch.setattr(devices, "get", lambda root, name, *, verify: binding)
    queue("add", TASK, "--device", "offline")
    return queue


@pytest.mark.parametrize("replay", [0, 1, None])
def test_usage_survives_interrupted_refresh_and_never_counts_a_read(
    host, queued, monkeypatch, replay
):
    metrics = METRICS | {"engine_reused": 1, "replayed": replay} if replay is not None else {}
    if replay == 0:
        metrics["cached_input_tokens"] = 128
    sent = []

    def worker(argv, payload, timeout):
        sent.append(payload)
        return response(payload, metrics=metrics)

    monkeypatch.setattr(remote, "_request", worker)
    # Simulate an exit between exchange commit and queue reconciliation.
    row = dispatch._claim(host.root, TASK)
    binding = devices.get(host.root, "offline", verify=True)
    opts = options(queue_device="offline", **binding)
    first = remote._dispatch(host.root, opts, row["offer"])
    assert first["created"]
    assert not remote._dispatch(host.root, opts, row["offer"])["dispatched"]
    before = list(host.db.iterdump())
    original = queued("receipt", TASK, "--usage")
    assert "dispatched" not in original and "metrics" not in original
    assert "usage" not in queued("receipt", TASK)
    usage = original["usage"]
    assert usage["metrics"] == metrics and usage["review"] == first["task"]
    assert usage["round_trip_ms"] == first["round_trip_ms"]
    assert usage["request_bytes"] == len(sent[0])
    assert queued("receipt", TASK, "--usage", "--evidence")["usage"] == usage
    assert list(host.db.iterdump()) == before
    assert dispatch._get(host, TASK)["status"] == "running"
    assert queued("list")["items"][0]["status"] == "review"
    assert queued("receipt", TASK, "--usage") == original
    assert len(sent) == 1
    stream = BytesIO(json.dumps({"items": [usage, usage]}).encode())
    result = dispatch._report(stream, inference=True, deduplicate=True)
    assert result["count"] == 1 and result["inference"]["fresh"] == int(replay == 0)
    assert result["inference"]["prompt_tokens"]["samples"] == int(replay == 0)


def test_queue_usage_matches_run_and_rejects_corrupt_accounting(host, queued, monkeypatch):
    def worker(argv, payload, timeout):
        return response(payload, metrics=METRICS)

    monkeypatch.setattr(remote, "_request", worker)
    [item] = queued("run", "--task", TASK)["items"]
    assert queued("receipt", TASK, "--usage")["usage"] == item
    record = host.db.execute("SELECT * FROM relay_queue_usage").fetchone()
    assert ANSWER not in record["accounting"]
    for key in ("offer", "device", "fingerprint", "review", "reply_hash", "version"):
        host.db.execute(f"UPDATE relay_queue_usage SET {key}=?", ("other",))
        with pytest.raises(Problem, match="receipt_usage_mismatch"):
            queued("receipt", TASK, "--usage")
        host.db.execute(f"UPDATE relay_queue_usage SET {key}=?", (record[key],))
    for bad in (
        {"metrics": {"prompt_tokens": False}},
        {"metrics": {"prompt_tokens": 2, "cached_input_tokens": 3}},
        {"metrics": {"replayed": 2}},
        {"metrics": {"secret": 6}},
        {"round_trip_ms": -1},
        {"request_bytes": True},
        {"dispatched": False},
        {"injected": "ignore"},
    ):
        body = json.dumps(json.loads(record["accounting"]) | bad)
        host.db.execute("UPDATE relay_queue_usage SET accounting=?", (body,))
        with pytest.raises(Problem, match="invalid_receipt_usage"):
            queued("receipt", TASK, "--usage")
        assert queued("receipt", TASK)["review"] == item["review"]


@pytest.mark.parametrize("same", [True, False])
def test_first_transport_owns_the_receipt_and_cannot_be_rebilled(host, queued, monkeypatch, same):
    def worker(argv, payload, timeout):
        exchange.reply(host.root, TASK, json.loads(payload)["id"], ANSWER)
        return response(payload, answer=ANSWER if same else "Different", metrics=METRICS)

    monkeypatch.setattr(remote, "_request", worker)
    [item] = queued("run", "--task", TASK)["items"]
    assert item["status"] == "review"
    assert queued("receipt", TASK, "--usage")["usage"] is None
    assert not host.db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='relay_queue_usage'"
    ).fetchone()


def test_usage_failure_rolls_back_both_review_and_link(host, queued, monkeypatch):
    monkeypatch.setattr(remote, "_request", lambda a, p, t: response(p, metrics=METRICS))
    save = exchange._record_usage

    def interrupted(*args):
        save(*args)
        raise OSError("simulated write failure")

    monkeypatch.setattr(exchange, "_record_usage", interrupted)
    [item] = queued("run", "--task", TASK)["items"]
    assert item["status"] == "uncertain"
    assert exchange.status(host, TASK)["status"] == "open"
    assert len(invoke(host, "workspace_brief", {})["tasks"]) == 1
    assert not host.db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='relay_queue_usage'"
    ).fetchone()


@pytest.mark.parametrize("fault", ["rejected", "mismatched_id", "bad_counter", "forged_category"])
def test_queue_counts_only_valid_frames_after_reply_rejection(host, monkeypatch, fault):
    parser = argparse.ArgumentParser()
    dispatch.add_parser(parser.add_subparsers(required=True))
    binding = {"host": "offline", "worker": "/worker", "timeout": 1, "fingerprint": "a" * 64}
    counters = dict(METRICS, prompt_tokens=1, engine_reused=0, replayed=0)
    sizes = []

    def queue(*args):
        return dispatch.run(host.root, parser.parse_args(["queue", *args]))

    def worker(argv, payload, timeout):
        sizes.append(len(payload))
        fields = {"answer": "password=private-marker", "metrics": counters}
        if fault == "mismatched_id":
            fields["id"] = "different"
        elif fault == "bad_counter":
            fields["metrics"] = dict(counters, load_ms=True)
        elif fault == "forged_category":
            fields["reply_rejection"] = "path_separator"
        return response(payload, **fields)

    monkeypatch.setattr(devices, "get", lambda root, name, *, verify: binding)
    monkeypatch.setattr(remote, "_request", worker)
    queue("add", TASK, "--device", "offline")
    result = queue("run", "--task", TASK)
    (item,) = result["items"]
    assert item["status"] == "uncertain" and item["review"] is None
    assert exchange.status(host, TASK)["status"] == "open"
    assert len(invoke(host, "workspace_brief", {})["tasks"]) == 1
    assert "private-marker" not in json.dumps(result)
    with pytest.raises(Problem, match="review_not_available"):
        queue("receipt", TASK, "--usage")
    assert not host.db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='relay_queue_usage'"
    ).fetchone()
    assert "private-marker" not in "\n".join(host.db.iterdump())
    assert "reply_rejection" not in queue("list")["items"][0]
    assert queue("run", "--task", TASK) == {"items": []}
    assert len(sizes) == 1
    report = dispatch._report(BytesIO(json.dumps(result).encode()), inference=True)
    usage = report["inference"]
    if fault == "rejected":
        assert item["reason"] == "invalid_reply" and item["dispatched"] is True
        assert item["reply_rejection"] == "sensitive"
        assert item["metrics"] == counters and item["request_bytes"] == sizes[0]
        assert item["round_trip_ms"] >= 0
        assert report["receipts"] == {"cold": 1} and usage["fresh"] == 1
        assert usage["prompt_tokens"] == {"total": 1, "samples": 1}
        assert usage["output_tokens"] == {"total": 40, "samples": 1}
    else:
        assert item["reason"] == "invalid_worker_response"
        assert "reply_rejection" not in item
        assert not {"metrics", "dispatched", "request_bytes", "round_trip_ms"} & item.keys()
        assert report["receipts"] == {"unknown": 1} and usage["fresh"] == 0
        assert usage["prompt_tokens"] == {"total": 0, "samples": 0}
        assert usage["output_tokens"]["samples"] == 0


@pytest.mark.parametrize("reason", ["duplicate_json_key", "worker_response_too_large"])
def test_reject_ambiguous_or_oversized_but_parseable_json(host, monkeypatch, reason):
    def worker(argv, payload, timeout):
        raw = response(payload)
        if reason == "duplicate_json_key":
            return raw[:-1] + b', "answer": "second"}'
        return raw.ljust(32769)

    monkeypatch.setattr(remote, "_request", worker)
    with pytest.raises(Problem, match=reason):
        remote.run(host.root, options())
    assert exchange.status(host, TASK)["status"] == "open"


@pytest.mark.parametrize("change", ["revocation", "version", "source"])
def test_recheck_after_dispatch(host, monkeypatch, change):
    def worker(argv, payload, timeout):
        if change == "revocation":
            exchange.revoke(host.root, TASK)
        elif change == "version":
            invoke(host, "work_claim", {"task": TASK, "version": 3})
        else:
            (host.root / "internal.txt").write_text("Changed during inference")
        return response(payload)

    monkeypatch.setattr(remote, "_request", worker)
    with pytest.raises(Problem):
        remote.run(host.root, options())
    expect = "revoked" if change == "revocation" else "stale"
    assert exchange.status(host, TASK)["status"] == expect
    assert len(invoke(host, "workspace_brief", {})["tasks"]) == 1


def test_concurrent_dispatch_keeps_one_receipt(host, monkeypatch):
    started, resume = Event(), Event()
    calls = []

    def worker(argv, payload, timeout):
        calls.append(json.loads(payload)["id"])
        started.set()
        assert resume.wait(timeout=5)
        return response(payload)

    monkeypatch.setattr(remote, "_request", worker)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(remote.run, host.root, options())
        try:
            assert started.wait(timeout=5)
            with pytest.raises(Problem, match="dispatch_in_progress"):
                remote.run(host.root, options())
        finally:
            resume.set()
        result = first.result(timeout=5)
    state = exchange.status(host, TASK)
    assert state["status"] == "answered" and calls == [state["id"]]
    assert result["task"] == state["review"]
    assert len(invoke(host, "workspace_brief", {})["tasks"]) == 2


def test_reply_on_another_transport_wins_while_worker_is_running(host, monkeypatch):
    def worker(argv, payload, timeout):
        exchange.reply(host.root, TASK, json.loads(payload)["id"], "First review from the folder")
        return response(payload)

    monkeypatch.setattr(remote, "_request", worker)
    with pytest.raises(Problem, match="reply_conflict"):
        remote.run(host.root, options())
    state = exchange.status(host, TASK)
    assert state["status"] == "answered"
    review = invoke(host, "work_read", {"task": state["review"]})
    assert review["context"].endswith("First review from the folder")
    assert len(invoke(host, "workspace_brief", {})["tasks"]) == 2


def local(program, payload=b"", timeout=5):
    return remote._request([sys.executable, "-IB", "-c", program], payload, timeout)


def test_real_request_uses_pipes_and_keeps_diagnostics_separate():
    payload = "双向接力".encode()
    program = (
        "import sys; print('diagnostic', file=sys.stderr); "
        "sys.stdout.buffer.write(sys.stdin.buffer.read())"
    )
    assert local(program, payload) == payload


def test_largest_allowed_pipes_can_progress_in_both_directions():
    # A child may fill its stdout pipe before reading the entire brief from stdin.
    program = (
        "import sys; sys.stdout.buffer.write(b'x' * 32768); sys.stdout.buffer.flush(); "
        "sys.exit(len(sys.stdin.buffer.read()) != 65536)"
    )
    assert local(program, b"a" * 65536) == b"x" * 32768


@pytest.mark.parametrize(
    "program, reason",
    [
        ("import sys; sys.stdout.write('x' * 32769)", "worker_response_too_large"),
        ("import sys; sys.exit('private diagnostic')", "worker_failed"),
        ("import time; time.sleep(5)", "worker_timeout"),
    ],
)
def test_process_limits_and_redaction(program, reason):
    with pytest.raises(Problem, match=reason) as exc:
        local(program, timeout=1 if reason == "worker_timeout" else 5)
    assert "private diagnostic" not in str(exc.value.details)


OFFER = {"id": "0123456789abcdef" * 2, "version": 1, "brief": "仅供复核"}


def test_example_worker_offer_limit_is_in_bytes():
    frame = json.dumps(OFFER, ensure_ascii=False).encode().ljust(65536)
    assert read_offer(BytesIO(frame)) == OFFER
    stream = BytesIO(frame + b" " * 1024)
    with pytest.raises(ValueError):
        read_offer(stream)
    assert stream.tell() == 65537


@pytest.mark.parametrize(
    "bad",
    [
        b"\xff",
        b"[]",
        b'{"brief":',
        b'{"version":1}',
        {"id": None},
        {"id": "A" * 32},
        {"id": "a" * 31},
        {"version": 0},
        {"version": True},
        {"version": 1.0},
        {"brief": " \n"},
        {"brief": ["text"]},
        {"files": ["unrelated.txt"]},
    ],
)
def test_example_worker_rejects_invalid_frames_before_generation(bad):
    frame = bad if isinstance(bad, bytes) else json.dumps({**OFFER, **bad}).encode()
    with pytest.raises(ValueError):
        read_offer(BytesIO(frame))


def configured(host):
    cfg = remote.server_config(host.root, options())
    return cfg, exchange.status(host, TASK)["id"]


def test_mcp_config_binds_a_single_offer_without_dispatch_or_credentials(host):
    cfg, key = configured(host)
    assert set(cfg) == {"command", "args"}
    assert Path(cfg["command"]).samefile(sys.executable)
    assert re.fullmatch("[a-f0-9]{32}", key)
    assert cfg["args"][cfg["args"].index("--project") - 1 :] == [
        str(ROOT / "local_mcp" / "pair.py"),
        "--project",
        str(host.root),
        "ssh",
        "--host",
        "my-spark",
        "--worker",
        "/opt/relay/qwen-review",
        "--task",
        TASK,
        "--timeout",
        "45",
        "--serve-offer",
        key,
    ]
    for hidden in (host.session, "仅单机验证", "internal.txt", "OLD HISTORY"):
        assert hidden not in str(cfg)
    assert configured(host) == (cfg, key)
    assert exchange.status(host, TASK)["status"] == "open"


def test_mcp_review_requires_preview_and_never_accepts_overrides(host, monkeypatch):
    _, key = configured(host)
    reviewer = remote.Reviewer(host.root, options(), key)
    tools = {tool["name"]: tool for tool in reviewer.tools}
    assert set(tools) == {"relay_preview", "relay_review"}
    for name, tool in tools.items():
        schema = tool["inputSchema"]
        assert schema["properties"] == {} and schema["additionalProperties"] is False
        assert tool["annotations"]["readOnlyHint"] is (name == "relay_preview")
        assert tool["annotations"]["openWorldHint"] is (name == "relay_review")
        for bad in (None, [], {"id": key}, {"task": TASK}, {"host": "other"}, {"brief": "new"}):
            with pytest.raises(Problem):
                reviewer.call(name, bad)
    with pytest.raises(Problem):
        reviewer.call("work_read", {"task": TASK})
    with pytest.raises(Problem):
        reviewer.call("relay_review", {})
    preview = reviewer.call("relay_preview", {})
    assert preview == exchange.read(host.root, TASK, key)
    with pytest.raises(Problem):
        reviewer.call("relay_review", {"worker": "/opt/other"})

    calls = []

    def worker(argv, payload, timeout):
        calls.append(json.loads(payload))
        return response(payload, metrics=METRICS)

    monkeypatch.setattr(remote, "_request", worker)
    result = reviewer.call("relay_review", {})
    assert result["dispatched"] is True and result["answer"] == ANSWER
    assert result["untrusted"] is True
    assert result["task"] == exchange.status(host, TASK)["review"]
    for client in (reviewer, remote.Reviewer(host.root, options(), key)):
        if client is not reviewer:
            with pytest.raises(Problem):
                client.call("relay_review", {})
            assert client.call("relay_preview", {})["status"] == "answered"
        cached = client.call("relay_review", {})
        assert cached["dispatched"] is False and cached["answer"] == ANSWER
        assert cached["task"] == result["task"]
    assert calls == [{field: preview[field] for field in ("id", "version", "brief")}]


@pytest.mark.parametrize("change", ["revoke", "rotate", "edit", "drift", "revoke_answered"])
def test_mcp_pinned_offer_never_refreshes_itself(host, change):
    _, key = configured(host)
    if change == "revoke_answered":
        exchange.reply(host.root, TASK, key, ANSWER)
    client = remote.Reviewer(host.root, options(), key)
    assert client.call("relay_preview", {})["id"] == key
    if change == "edit":
        invoke(host, "work_claim", {"task": TASK, "version": 3})
    elif change == "drift":
        (host.root / "internal.txt").write_text("New evidence")
    else:
        exchange.revoke(host.root, TASK)
        if change == "rotate":
            assert exchange.issue(host.root, TASK)["id"] != key
    before = exchange.status(host, TASK)
    for name in ("relay_review", "relay_preview"):
        with pytest.raises(Problem):
            client.call(name, {})
    assert exchange.status(host, TASK) == before


def test_mcp_an_offer_for_a_different_task_is_out_of_scope(host):
    _, key = configured(host)
    invoke(
        host,
        "work_create",
        {"task": "other", "goal": "Private", "context": "Not shared", "next_step": "Review"},
    )
    other = exchange.issue(host.root, "other")["id"]
    with pytest.raises(Problem):
        remote.Reviewer(host.root, options(), other).call("relay_preview", {})
    assert exchange.status(host, TASK)["id"] == key
    assert exchange.status(host, "other")["id"] == other


@pytest.mark.parametrize("bad", [None, "../file", "f" * 31, "A" * 32])
def test_mcp_invalid_offer_cannot_create_a_link(host, bad):
    with pytest.raises(Problem, match="invalid_id"):
        remote.Reviewer(host.root, options(), bad)
    assert exchange.status(host, TASK) == {"status": "unshared"}


def test_mcp_does_not_automatically_retry_an_uncertain_dispatch(host, monkeypatch):
    _, key = configured(host)
    client = remote.Reviewer(host.root, options(), key)
    calls = []

    def failure(argv, payload, timeout):
        calls.append(json.loads(payload)["id"])
        raise Problem("worker_timeout")

    monkeypatch.setattr(remote, "_request", failure)
    client.call("relay_preview", {})
    with pytest.raises(Problem, match="worker_timeout"):
        client.call("relay_review", {})
    client.call("relay_preview", {})
    with pytest.raises(Problem, match="inspect_before_retry"):
        client.call("relay_review", {})
    assert calls == [key]
    # A late answer received through an authorized channel remains readable.
    exchange.reply(host.root, TASK, key, ANSWER)
    assert client.call("relay_review", {})["answer"] == ANSWER
    assert calls == [key]


def test_mcp_cannot_read_private_edits_to_an_imported_review(host):
    _, key = configured(host)
    review = exchange.reply(host.root, TASK, key, ANSWER)["task"]
    client = remote.Reviewer(host.root, options(), key)
    client.call("relay_preview", {})
    with closing(Board(host.root, "codex")) as owner:
        invoke(owner, "work_claim", {"task": review, "version": 1})
        invoke(
            owner,
            "work_update",
            {"task": review, "version": 2, "context": "PRIVATE EDIT", "next_step": "Inspect"},
        )
    with pytest.raises(Problem, match="review_changed") as exc:
        client.call("relay_review", {})
    assert "PRIVATE EDIT" not in str(exc.value.details)


@pytest.mark.parametrize("answered", [False, True])
def test_generated_mcp_config_handshake_is_offline(host, answered):
    cfg, key = configured(host)
    if answered:
        review = exchange.reply(host.root, TASK, key, ANSWER)["task"]
    # The child can only resolve a local tripwire as "ssh", never a network client.
    cwd = host.root / "independent client"
    cwd.mkdir()
    trap = cwd / "ssh"
    trap.write_text("#!/bin/sh\necho called > unexpected_dispatch\nexit 42\n")
    trap.chmod(0o700)
    env = {"PATH": str(cwd), "HOME": str(cwd)}
    generated = subprocess.run(
        [cfg["command"], *cfg["args"][:-2], "--mcp-config"],
        cwd=cwd,
        env=env,
        capture_output=True,
        encoding="utf-8",
        timeout=10,
        check=True,
    )
    assert not generated.stderr and json.loads(generated.stdout) == cfg
    messages = [
        {
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "offline-test", "version": "1"},
            },
        },
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
    ]
    names = ["relay_review", "relay_preview"]
    if answered:
        names.append("relay_review")
    for i, name in enumerate(names, start=3):
        messages.append(
            {"id": i, "method": "tools/call", "params": {"name": name, "arguments": {}}}
        )
    wire = "".join(json.dumps({"jsonrpc": "2.0", **msg}) + "\n" for msg in messages)
    child = subprocess.run(
        [cfg["command"], *cfg["args"]],
        cwd=cwd,
        env=env,
        input=wire,
        capture_output=True,
        encoding="utf-8",
        timeout=10,
        check=True,
    )
    assert not child.stderr and not (cwd / "unexpected_dispatch").exists()
    assert not (cwd / SPACE).exists()
    rows = [json.loads(line) for line in child.stdout.splitlines()]
    assert [r["id"] for r in rows] == list(range(1, len(names) + 3))
    init, listing, denied, preview, *rest = [r["result"] for r in rows]
    assert init["protocolVersion"] == "2025-06-18" and "tools" in init["capabilities"]
    assert init["serverInfo"]["name"] == "relay_remote"
    assert {s["name"] for s in listing["tools"]} == {"relay_preview", "relay_review"}
    assert denied["isError"] is True
    assert json.loads(denied["content"][0]["text"]) == {"error": "read_first"}
    assert preview["isError"] is False
    assert json.loads(preview["content"][0]["text"]) == exchange.read(host.root, TASK, key)
    if answered:
        assert rest[0]["isError"] is False
        cached = json.loads(rest[0]["content"][0]["text"])
        assert cached["answer"] == ANSWER and cached["task"] == review
        assert cached["dispatched"] is False


def test_new_receipt_launches_only_scoped_codex_once(host, monkeypatch, capsys):
    from local_mcp import pair

    calls = []
    monkeypatch.setattr(remote, "_request", lambda argv, payload, timeout: response(payload))
    monkeypatch.setattr(pair, "run_review", lambda cmd: calls.append(cmd) or 0)
    opts = options()
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "relay-space",
            "--project",
            str(host.root),
            "ssh",
            "--task",
            TASK,
            "--host",
            opts.host,
            "--worker",
            opts.worker,
            "--codex",
        ],
    )
    with pytest.raises(SystemExit) as exc:
        pair.main()
    assert exc.value.code == 0
    first = json.loads(capsys.readouterr().out)
    assert first["dispatched"] and first["created"] and len(calls) == 1
    cmd = calls[0]
    assert "--ignore-user-config" in cmd and "read-only" in cmd
    assert "--task=" + TASK in str(cmd) and "--task=" + first["task"] in str(cmd)
    assert ANSWER not in str(cmd) and "internal.txt" not in str(cmd)
    pair.main()
    assert json.loads(capsys.readouterr().out)["dispatched"] is False
    assert len(calls) == 1


def test_pinned_config_supports_leading_dash_task(host):
    invoke(
        host,
        "work_create",
        {"task": "-draft", "goal": "Test", "context": "OK", "next_step": "Review"},
    )
    cfg = remote.server_config(host.root, options(task="-draft"))
    assert "--task=-draft" in cfg["args"]


def test_versioned_worker_reply_matches_the_exact_dispatched_offer(host, monkeypatch):
    def worker(argv, payload, timeout):
        return response(payload, version=json.loads(payload)["version"])

    monkeypatch.setattr(remote, "_request", worker)
    assert remote.run(host.root, options())["status"] == "answered"


def test_versioned_reply_needs_a_known_version_and_strict_integer():
    raw = response(b'{"id":"x"}', version=1)
    assert remote._parse(raw, "x", 1) == (ANSWER, {})
    with pytest.raises(Problem, match="invalid_worker_response"):
        remote._parse(raw, "x")
    with pytest.raises(Problem, match="invalid_worker_response"):
        remote._parse(response(b'{"id":"x"}', version=True), "x", 1)


@pytest.mark.parametrize("bad", [True, False, None, "3", 3.0, 0, -1, 1, 4])
def test_invalid_reply_version_keeps_the_offer_open(host, monkeypatch, bad):
    def worker(argv, payload, timeout):
        assert json.loads(payload)["version"] == 3
        return response(payload, version=bad)

    monkeypatch.setattr(remote, "_request", worker)
    with pytest.raises(Problem, match="invalid_worker_response"):
        remote.run(host.root, options())
    assert exchange.status(host, TASK)["status"] == "open"
