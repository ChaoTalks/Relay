"""Offline warm-worker checks. All engine calls use an in-memory test double."""

import errno
import io
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from examples import qwen_worker as qwen
from examples import warm_worker as warm
from examples.warm_worker import Session, serve


@pytest.mark.parametrize("qwen4", [False, True])
def test_offline_review_config_and_prompt(tmp_path, monkeypatch, qwen4):
    tokenizer = tmp_path / "tokenizer-compat"
    tokenizer.mkdir()
    env = {"PATH": "/bin", "VLLM_ENABLE_V1_MULTIPROCESSING": "0"}
    monkeypatch.setattr(qwen.os, "environ", env)
    llm = Mock()
    sample = SimpleNamespace(text="ok", finish_reason="stop", token_ids=[1])
    llm.return_value.generate.return_value = [
        SimpleNamespace(prompt_token_ids=[2, 3], outputs=[sample])
    ]
    monkeypatch.setitem(
        sys.modules, "vllm", SimpleNamespace(LLM=llm, SamplingParams=SimpleNamespace)
    )
    review = qwen.load_generator(tmp_path, **({"qwen4": True} if qwen4 else {}))
    assert review("brief")[0] == "ok"
    assert env["HF_HUB_OFFLINE"] == env["TRANSFORMERS_OFFLINE"] == "1"
    config = llm.call_args.kwargs
    assert config["enable_prefix_caching"] is False
    template = llm.return_value.get_tokenizer.return_value.apply_chat_template.call_args
    assert not template.kwargs["enable_thinking"]
    messages = template.args[0]
    assert "独立复核员" in messages[0]["content"] and messages[-1]["content"].endswith("brief")
    assert ("只回复一个整数" in messages[0]["content"]) is qwen4
    if qwen4:
        assert env["VLLM_ENABLE_V1_MULTIPROCESSING"] == "1"
        assert config["tokenizer"] == str(tokenizer) and config["tokenizer_mode"] == "hf"
        assert config["kv_cache_dtype"] == "nvfp4"
        assert config["attention_config"] == {"indexer_kv_dtype": "fp8"}
        assert config["gpu_memory_utilization"] == 0.75
        assert "num_gpu_blocks_override" not in config
        assert [m["role"] for m in messages] == ["user"]
    else:
        assert env["VLLM_ENABLE_V1_MULTIPROCESSING"] == "0"
        assert config["gpu_memory_utilization"] == 0.60 and config["num_gpu_blocks_override"] == 256
        assert "tokenizer" not in config and "kv_cache_dtype" not in config
        assert [m["role"] for m in messages] == ["system", "user"]


@pytest.mark.parametrize("cache_usage", [False, True])
@pytest.mark.parametrize("prefix_cache", [False, True])
def test_cache_reporting_is_independent_of_prefix_caching(
    tmp_path, monkeypatch, cache_usage, prefix_cache
):
    llm = Mock()
    monkeypatch.setattr(qwen.os, "environ", {"PATH": "/bin"})
    monkeypatch.setitem(
        sys.modules, "vllm", SimpleNamespace(LLM=llm, SamplingParams=SimpleNamespace)
    )
    sample = SimpleNamespace(text="ok", finish_reason="stop", token_ids=[3])
    result = SimpleNamespace(prompt_token_ids=[1, 2], outputs=[sample])
    llm.return_value.generate.return_value = [result]
    review = qwen.load_generator(tmp_path, cache_usage=cache_usage, prefix_cache=prefix_cache)
    assert llm.call_args.kwargs["enable_prefix_caching"] is prefix_cache
    assert "cached_input_tokens" not in review("brief")[1]
    for cached in (None, -1, True, 1.0, "1", 3):
        result.num_cached_tokens = cached
        assert "cached_input_tokens" not in review("brief")[1]
    for cached in (0, 1, 2):
        result.num_cached_tokens = cached
        metrics = review("brief")[1]
        assert metrics["prompt_tokens"] == 2 and metrics["output_tokens"] == 1
        if cache_usage:
            assert metrics["cached_input_tokens"] == cached
        else:
            assert "cached_input_tokens" not in metrics


@pytest.mark.parametrize("header", [True, False])
def test_qwen4_keeps_user_fields_and_never_repairs_an_unsafe_reply(header):
    engine, tokenizer = Mock(), Mock()
    fields = "## 目标\n\n    核对游标\n\n## 现状\n\n    " + qwen._REVIEW_PREFIX.strip()
    brief = (qwen._REVIEW_PREFIX if header else "") + fields
    unsafe = "a/b"
    sample = SimpleNamespace(text=unsafe, finish_reason="stop", token_ids=[1])
    engine.generate.return_value = [SimpleNamespace(prompt_token_ids=[2], outputs=[sample])]
    answer, _ = qwen.infer(engine, tokenizer, SimpleNamespace, brief, qwen4=True)
    [message] = tokenizer.apply_chat_template.call_args.args[0]
    suffix = "\n\n" + qwen._QWEN4_REMINDER if header else ""
    assert message["content"] == qwen._QWEN4_REVIEW + "\n\n" + fields + suffix
    assert message["content"].count("1,800") == 1
    assert "反斜杠" in message["content"] and "纯文本" in message["content"]
    assert answer == unsafe


def test_missing_tokenizer_or_incompatible_modes_fail_before_loading(tmp_path):
    with pytest.raises(ValueError, match="tokenizer-compat"):
        qwen.load_generator(tmp_path, qwen4=True)
    with pytest.raises(ValueError, match="review only"):
        qwen.load_generator(tmp_path, qwen4=True, regression_json=True)
    for script in ("qwen_worker.py", "warm_worker.py"):
        cmd = [sys.executable, "-IB", ROOT / "examples" / script, "--model", tmp_path]
        if script == "warm_worker.py":
            cmd.extend(["--state-dir", tmp_path])
        proc = subprocess.run(
            [*cmd, "--qwen4", "--regression-json"],
            check=False,
            capture_output=True,
            input=b"",
            timeout=10,
        )
        assert proc.returncode == 2 and not proc.stdout
        assert b"--regression-json" in proc.stderr and b"--qwen4" in proc.stderr


def offer(number=1, *, version=1, brief="两台机器各自完成了什么？"):
    return {"id": f"{number:032x}", "version": version, "brief": brief}


def generated(answer="一次本地测试。"):
    return answer, {"prompt_tokens": 41, "output_tokens": 8, "generation_ms": 75}


@pytest.mark.parametrize("echo", [False, True])
@pytest.mark.parametrize("usage", [False, True])
def test_qwen_cli_echo_version(tmp_path, monkeypatch, capfd, echo, usage):
    item = offer(version=37)
    generate = Mock(return_value=generated())
    monkeypatch.setattr(qwen, "generate", generate)
    # Keep pytest's stdout capture attached while main writes to its duplicate.
    monkeypatch.setattr(qwen.os, "dup2", Mock())
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(json.dumps(item).encode())))
    flags = ["--echo-version"] if echo else []
    if usage:
        flags.append("--cache-usage")
    monkeypatch.setattr(sys, "argv", ["qwen_worker.py", "--model", str(tmp_path), *flags])

    qwen.main()

    answer, metrics = generated()
    expected = {"id": item["id"], "answer": answer, "metrics": metrics}
    if echo:
        expected["version"] = item["version"]
    assert capfd.readouterr().out == json.dumps(expected) + "\n"
    generate.assert_called_once_with(
        tmp_path.resolve(), item["brief"], regression_json=False, qwen4=False, cache_usage=usage
    )


@pytest.mark.parametrize("echo", [False, True])
@pytest.mark.parametrize("reply", ["valid", "duplicate", "wrong-id"])
def test_warm_cli_echo_version(tmp_path, monkeypatch, capsysbinary, echo, reply):
    item = offer(version=37)
    receipt = {"id": item["id"], "answer": "复核", "metrics": {"output_tokens": 3}}
    if reply == "wrong-id":
        receipt["id"] = offer(2)["id"]
    raw = json.dumps(receipt, ensure_ascii=False, indent=2).encode() + b"\n"
    if reply == "duplicate":
        raw = raw.replace(b'"output_tokens": 3', b'"output_tokens": 2, "output_tokens": 3')
    submit = Mock(return_value=raw)
    monkeypatch.setattr(warm, "submit", submit)
    monkeypatch.setattr(warm.os, "umask", Mock())
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(json.dumps(item).encode())))
    flags = ["--echo-version"] if echo else []
    monkeypatch.setattr(
        sys,
        "argv",
        ["warm_worker.py", "--model", str(tmp_path), "--state-dir", str(tmp_path), *flags],
    )
    tmp_path.chmod(0o700)

    if echo and reply != "valid":
        with pytest.raises(ValueError):
            warm.main()
        assert capsysbinary.readouterr().out == b""
    else:
        warm.main()
        output = capsysbinary.readouterr().out
        if echo:
            assert json.loads(output) == {**receipt, "version": item["version"]}
        else:
            assert output == raw
    submit.assert_called_once_with(tmp_path.resolve(), tmp_path.resolve(), 90, item)


@pytest.mark.parametrize("answer", ["reply", ""])
def test_first_review_finishes_while_engine_holds_a_socket_copy(tmp_path, answer):
    # A forked engine keeps the accepted descriptor alive even after close().
    path = tmp_path / "listener"
    path.touch()
    client, accepted = socket.socketpair()
    listener = MagicMock()
    listener.accept.side_effect = [(accepted, None), TimeoutError()]
    with client, accepted, accepted.dup():
        client.settimeout(0.5)
        client.sendall(json.dumps(offer()).encode())
        client.shutdown(socket.SHUT_WR)
        serve(listener, path, lambda: lambda brief: generated(answer), 90)
        with client.makefile("rb") as stream:
            raw = stream.read(32769)
        assert (json.loads(raw)["answer"] if raw else "") == answer


def test_cold_load_then_independent_review_for_identical_text(monkeypatch):
    now = 10.0
    generate = Mock(side_effect=[generated("First"), generated("Independent")])

    def load():
        nonlocal now
        now += 0.125
        return generate

    loader = Mock(side_effect=load)
    with monkeypatch.context() as clock:
        clock.setattr(time, "monotonic", lambda: now)
        session = Session(loader)
        first = session.review(offer(1))
        second = session.review(offer(2))
    loader.assert_called_once_with()
    assert generate.call_args_list == [call(offer()["brief"]), call(offer()["brief"])]
    for result, number, text, reused, elapsed in (
        (first, 1, "First", 0, 125),
        (second, 2, "Independent", 1, 0),
    ):
        assert result == {
            "id": offer(number)["id"],
            "answer": text,
            "metrics": {
                **generated()[1],
                "replayed": 0,
                "engine_reused": reused,
                "load_ms": elapsed,
            },
        }


def test_replay_has_no_new_work_and_does_not_share_mutable_results():
    answer, counts = generated()
    counts["cached_input_tokens"] = 32
    generate = Mock(return_value=(answer, counts))
    loader = Mock(return_value=generate)
    session = Session(loader)
    original = session.review(offer())
    snapshot = dict(original["metrics"])
    result = session.review(offer())
    assert original["metrics"] == snapshot
    assert original["metrics"] is not counts
    assert original["metrics"] is not result["metrics"]
    assert result == {
        "id": offer()["id"],
        "answer": answer,
        "metrics": {
            "replayed": 1,
            "engine_reused": 1,
            "load_ms": 0,
            "generation_ms": 0,
            "prompt_tokens": 0,
            "output_tokens": 0,
        },
    }
    original["answer"] = result["answer"] = "changed by caller"
    original["metrics"]["replayed"] = result["metrics"]["replayed"] = 99
    again = session.review(offer())
    assert again["answer"] == answer and again["metrics"]["replayed"] == 1
    generate.assert_called_once_with(offer()["brief"])
    loader.assert_called_once_with()


@pytest.mark.parametrize("changed", [offer(version=2), offer(brief="同一编号，另一份简报。")])
def test_conflicting_id_never_overwrites_the_original(changed):
    generate = Mock(return_value=generated())
    session = Session(lambda: generate)
    original = offer()
    first = session.review(original)
    original.update(changed)
    with pytest.raises(ValueError):
        session.review(original)
    replay = session.review(offer())
    assert replay["answer"] == first["answer"] and replay["metrics"]["replayed"] == 1
    generate.assert_called_once_with(offer()["brief"])


@pytest.mark.parametrize("maximum", [1, 3, None])
def test_full_session_keeps_all_previous_receipts_and_rejects_new_ids(maximum):
    limit = 32 if maximum is None else maximum
    generate = Mock(side_effect=[generated(str(i)) for i in range(limit)])
    loader = Mock(return_value=generate)
    session = Session(loader) if maximum is None else Session(loader, max_requests=maximum)
    for i in range(limit):
        assert session.review(offer(i))["answer"] == str(i)
        assert session.review(offer(i))["metrics"]["replayed"] == 1
    with pytest.raises(ValueError):
        session.review(offer(limit))
    for i in range(limit):
        receipt = session.review(offer(i))
        assert receipt["answer"] == str(i) and receipt["metrics"]["replayed"] == 1
    loader.assert_called_once_with()
    assert generate.call_count == limit


@pytest.mark.parametrize("stage", ["load", "generate"])
def test_failed_attempt_is_never_cached_as_a_success(stage):
    failure = RuntimeError("offline failure")
    generate = Mock(side_effect=[failure, generated()] if stage == "generate" else [generated()])
    loader = Mock(side_effect=[failure, generate] if stage == "load" else [generate])
    session = Session(loader)
    with pytest.raises(RuntimeError, match="offline failure"):
        session.review(offer())
    result = session.review(offer())
    assert result["answer"] == generated()[0] and result["metrics"]["replayed"] == 0
    assert session.review(offer())["metrics"]["replayed"] == 1
    assert loader.call_count == (2 if stage == "load" else 1)
    assert generate.call_count == (2 if stage == "generate" else 1)


@pytest.mark.parametrize("invalid", [None, 42, "", "   ", "x" * 1801])
def test_invalid_generation_does_not_create_a_receipt(invalid):
    generate = Mock(side_effect=[generated(invalid), generated()])
    session = Session(lambda: generate)
    with pytest.raises(ValueError):
        session.review(offer())
    assert session.review(offer())["metrics"]["replayed"] == 0
    assert generate.call_count == 2


# This module lives only in the isolated copy next to the worker entry point.
# The event log makes a second load observable even if the metrics are wrong.
FAKE_ENGINE = r"""
import json
import os


def read_offer(stream):
    return json.load(stream)


def load_generator(model):
    def record(event):
        with (model / "events").open("a", encoding="utf-8") as output:
            print(json.dumps([os.getpid(), event]), file=output)

    record("load")

    def generate(brief):
        record(brief)
        return "复核 " + brief, {"prompt_tokens": 5, "output_tokens": 3, "generation_ms": 12}

    return generate
"""


def wait_until_idle(state):
    deadline = time.monotonic() + 6
    while list(state.glob("*.sock")):
        if time.monotonic() >= deadline:
            pytest.fail("Warm worker failed to remove its socket after the idle timeout")
        time.sleep(0.05)


@pytest.fixture
def isolated_cli():
    # pytest's default macOS tmp_path can exceed the AF_UNIX path limit.
    with tempfile.TemporaryDirectory(prefix="warm-", dir="/tmp") as directory:
        root = Path(directory).resolve()
        script = root / "warm_worker.py"
        shutil.copyfile(ROOT / "examples/warm_worker.py", script)
        (root / "qwen_worker.py").write_text(FAKE_ENGINE, encoding="utf-8")
        state = root / "state"
        model = root / "model"
        state.mkdir(mode=0o700)
        model.mkdir(mode=0o700)

        def run(item, *, directory=state):
            return subprocess.run(
                [
                    sys.executable,
                    "-IB",
                    str(script),
                    "--model",
                    str(model),
                    "--state-dir",
                    str(directory),
                    "--idle-seconds",
                    "1",
                ],
                input=json.dumps(item).encode(),
                cwd=root,
                check=False,
                capture_output=True,
                timeout=10,
            )

        try:
            yield run, state, model / "events"
        finally:
            wait_until_idle(state)


@pytest.mark.parametrize("unsafe", ["other-readable", "group-writable", "symlink"])
def test_cli_rejects_an_unsafe_state_dir_before_engine_load(isolated_cli, unsafe):
    run, state, events = isolated_cli
    directory = state
    if unsafe == "symlink":
        directory = state.with_name("alias")
        directory.symlink_to(state, target_is_directory=True)
    else:
        state.chmod(0o704 if unsafe == "other-readable" else 0o720)
    response = run(offer(), directory=directory)
    assert response.returncode != 0 and not response.stdout
    assert b"0700" in response.stderr
    assert not events.exists() and not list(state.iterdir())


def test_cli_reuses_one_engine_then_removes_the_idle_socket(isolated_cli):
    run, state, events = isolated_cli
    probe = state / "probe"
    try:
        with socket.socket(socket.AF_UNIX) as listener:
            listener.bind(str(probe))
            listener.listen(1)
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(1)
                client.connect(str(probe))
    except OSError as exc:
        if exc.errno in (errno.EPERM, errno.EACCES, errno.EAFNOSUPPORT, errno.EPROTONOSUPPORT):
            pytest.skip(f"Local Unix sockets are unavailable: {exc}")
        raise
    finally:
        probe.unlink(missing_ok=True)

    def review(item):
        response = run(item)
        response.check_returncode()
        receipt = json.loads(response.stdout)
        assert receipt["id"] == item["id"] and receipt["answer"] == "复核 " + item["brief"]
        return receipt["metrics"]

    first, second = offer(1, brief="第一项"), offer(2, brief="第二项")
    cold = review(first)
    assert len(list(state.glob("*.sock"))) == 1
    replay = review(first)
    conflict = run(offer(1, version=2, brief=first["brief"]))
    assert conflict.returncode != 0 and not conflict.stdout
    warm = review(second)
    assert (cold["engine_reused"], cold["replayed"]) == (0, 0)
    assert (replay["engine_reused"], replay["replayed"]) == (1, 1)
    assert (warm["engine_reused"], warm["replayed"]) == (1, 0)
    trace = [json.loads(line) for line in events.read_text().splitlines()]
    assert len({pid for pid, _ in trace}) == 1
    assert [event for _, event in trace] == ["load", first["brief"], second["brief"]]
    wait_until_idle(state)
    assert {file.name for file in state.iterdir()} == {"start.lock"}
    restarted = review(first)
    assert (restarted["engine_reused"], restarted["replayed"]) == (0, 0)
    assert len(events.read_text().splitlines()) == 5


def test_listener_reports_bounded_counts_across_rotation_without_replay_cost(tmp_path):
    events = []
    generate = Mock(return_value=generated())

    def run(items):
        path = tmp_path / "listener"
        path.touch()
        listener = MagicMock()
        clients = []
        for item in items:
            conn = MagicMock()
            conn.makefile.return_value = io.BytesIO(json.dumps(item).encode())
            clients.append(conn)
        listener.accept.side_effect = [*((c, None) for c in clients), TimeoutError()]
        serve(listener, path, lambda: generate, 90, on_event=events.append)
        assert not path.exists()
        return [json.loads(c.sendall.call_args.args[0]) for c in clients]

    replies = run([offer(1), *(offer(i) for i in range(1, 33))])
    assert replies[1]["metrics"]["replayed"] == 1
    assert events == [
        {"event": "start", "remaining": 32},
        *({"event": "generated", "remaining": n} for n in reversed(range(32))),
        {"event": "limit", "remaining": 0},
    ]
    run([offer(33)])
    assert events[34:] == [
        {"event": "start", "remaining": 32},
        {"event": "generated", "remaining": 31},
        {"event": "idle", "remaining": 31},
    ]
    assert generate.call_count == 33


def test_listener_abort_has_no_diagnostic_payload_and_sink_errors_are_nonfatal(tmp_path):
    path = tmp_path / "listener"
    path.touch()
    listener = MagicMock()
    listener.accept.side_effect = RuntimeError("private details")
    sink = Mock(side_effect=OSError("sink unavailable"))
    with pytest.raises(RuntimeError, match="private details"):
        serve(listener, path, None, 90, on_event=sink)
    assert not path.exists()
    assert sink.call_args_list == [
        call({"event": "start", "remaining": 32}),
        call({"event": "error", "remaining": 32}),
    ]


def test_check_state_is_local_read_only_and_rejects_execution_flags(tmp_path):
    state = tmp_path / "private-work-directory"
    argv = [
        sys.executable,
        "-IB",
        ROOT / "examples/warm_worker.py",
        "--check-state",
        "--state-dir",
        state,
    ]

    def check(*extra):
        return subprocess.run(
            [*argv, *extra], check=False, capture_output=True, input=b"", timeout=10
        )

    missing = check()
    assert (
        missing.returncode == 2 and not missing.stdout and state.name.encode() not in missing.stderr
    )
    assert not state.exists()
    state.mkdir(mode=0o500)
    readonly = check()
    assert readonly.returncode == 2 and b"0700" in readonly.stderr
    state.chmod(0o700)
    ok = check()
    assert ok.returncode == 0 and not ok.stderr
    assert json.loads(ok.stdout) == {"state_directory": "ok"}
    for flags in (
        ["--listener", "0"],
        ["--idle-seconds", "90"],
        ["--model", state],
        ["--qwen4"],
        ["--cache-usage"],
        ["--prefix-cache"],
    ):
        invalid = check(*flags)
        assert invalid.returncode == 2 and not invalid.stdout
    assert not list(state.iterdir())
