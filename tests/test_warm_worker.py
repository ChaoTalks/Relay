"""Offline warm-worker checks. All engine calls use an in-memory test double."""

import errno
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import Mock, call

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from examples.warm_worker import Session


def offer(number=1, *, version=1, brief="两台机器各自完成了什么？"):
    return {"id": f"{number:032x}", "version": version, "brief": brief}


def generated(answer="一次本地测试。"):
    return answer, {"prompt_tokens": 41, "output_tokens": 8, "generation_ms": 75}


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
