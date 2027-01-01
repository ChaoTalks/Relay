"""Pairing tests use isolated projects and an offline stand-in for OpenSSH."""

import argparse
import json
import os
import re
import shlex
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from local_mcp import devices, remote
from local_mcp.store import SPACE, Board, Problem

HOST = "reviewer@my-spark"
WORKER = "/opt/reviews/worker"
DIGEST = b"a" * 64 + b"\n"
LOCAL_REQUEST = remote._request


@pytest.fixture
def project(tmp_path, monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("Unexpected SSH request")

    monkeypatch.setattr(remote, "_request", offline)
    root = tmp_path / "Local project"
    root.mkdir()
    yield root
    assert not (root / SPACE / "workspace.sqlite3").exists()


def command(project, *args):
    parser = argparse.ArgumentParser()
    devices.add_parser(parser.add_subparsers(dest="cmd", required=True))
    result = devices.run(project, parser.parse_args(["device", *args]))
    assert json.loads(json.dumps(result)) == result
    return result


def add(project, name="spark", host=HOST, worker=WORKER, *args):
    return command(project, "add", name, "--host", host, "--worker", str(worker), *args)


def test_no_implicit_device_or_workspace(project):
    assert command(project, "list") == {"devices": []}
    assert command(project, "forget", "unknown") == {"name": "unknown", "forgotten": False}
    with pytest.raises(Problem, match="device_not_found"):
        devices.get(project, "unknown")
    assert not (project / SPACE).exists()


def test_workspace_created_with_a_shared_umask_supports_pairing(tmp_path):
    previous = os.umask(0o002)
    try:
        Board(tmp_path, "user").close()
    finally:
        os.umask(previous)
    ignore = tmp_path / SPACE / ".gitignore"
    assert stat.S_IMODE(ignore.stat().st_mode) == 0o600
    assert command(tmp_path, "list") == {"devices": []}
    ignore.chmod(0o660)
    with pytest.raises(Problem, match="unsafe_device_store"):
        command(tmp_path, "list")


def test_standard_entry_uses_only_exact_alias_and_fixed_home_lookup(project, monkeypatch):
    calls = []
    path = b"/home/user/.relay-worker/worker"

    def inspect(argv, payload, timeout):
        assert argv[-3:-1] == ["--", "spark"] and "StrictHostKeyChecking=yes" in argv
        script = shlex.split(argv[-1])
        assert script[:3] == ["python3", "-I", "-c"]
        calls.append((script[-1], payload))
        return path + b"\n" if len(calls) == 1 else DIGEST

    monkeypatch.setattr(remote, "_request", inspect)
    assert command(project, "add", "spark")["created"]
    assert calls == [(devices.LOCATE, b""), (devices.INSPECT, path)]
    assert devices.get(project, "spark", verify=False)["worker"] == path.decode()
    assert not command(project, "add", "spark")["created"]
    assert calls[2:] == [(devices.INSPECT, path)]


def test_standard_entry_end_to_end_in_temporary_home(project, tmp_path, monkeypatch):
    home = tmp_path.resolve() / "temporary-home"
    home.mkdir(mode=0o700)
    entry = home / ".relay-worker" / "worker"
    entry.parent.mkdir(mode=0o700)
    entry.write_text('#!/bin/sh\necho started > "$HOME/unexpected"\n')
    entry.chmod(0o700)
    for name in ("warm_worker.py", "qwen_worker.py"):
        entry.with_name(name).write_bytes((ROOT / "examples" / name).read_bytes())
        entry.with_name(name).chmod(0o600)
    monkeypatch.setenv("HOME", str(home))

    def local(argv, payload, timeout):
        # Run only the two fixed Python scripts over real local pipes.
        python, *args = shlex.split(argv[-1])
        assert python == "python3" and args[:2] == ["-I", "-c"]
        assert args[-1] in (devices.LOCATE, devices.INSPECT)
        return LOCAL_REQUEST([sys.executable, *args], payload, timeout)

    monkeypatch.setattr(remote, "_request", local)
    new = command(project, "add", "spark")
    assert new["created"] and new["verified"]
    assert devices.get(project, "spark")["worker"] == str(entry)
    assert not (home / "unexpected").exists()
    assert {p.name for p in entry.parent.iterdir()} == {
        "worker",
        "warm_worker.py",
        "qwen_worker.py",
    }


def test_existing_custom_destination_is_never_replaced_or_rediscovered(project, monkeypatch):
    def inspect(argv, payload, timeout):
        assert argv[-2] == HOST and payload == WORKER.encode() and timeout == 12
        return DIGEST

    monkeypatch.setattr(remote, "_request", inspect)
    add(project, "spark", HOST, WORKER, "--timeout", "12")
    assert not command(project, "add", "spark")["created"]
    with pytest.raises(Problem, match="device_name_conflict"):
        command(project, "add", "spark", "--host", "different")
    with pytest.raises(Problem, match="device_name_conflict"):
        devices.setup_qwen4(project, "spark", HOST, "/model", "/python", 90, {})


@pytest.mark.parametrize(
    "response",
    [
        b"created /home/user/.relay-worker/worker\n",
        b"unchanged /home/../.relay-worker-qwen4/worker\n",
        b"created /home/u/.relay-worker-qwen4/worker\nother\n",
        b"created /home/u/.relay-worker-qwen4/worker; echo\n",
        b"failed /home/u/.relay-worker-qwen4/worker\n",
    ],
)
def test_setup_never_pins_an_unexpected_remote_path(project, monkeypatch, response):
    files = dict.fromkeys(("install.py", "examples/warm_worker.py", "examples/qwen_worker.py"), b"")

    def setup(argv, payload, timeout):
        assert argv[-2] == HOST and shlex.split(argv[-1])[-1] == devices.SETUP_QWEN4
        assert "ForwardAgent=no" in argv and "StrictHostKeyChecking=yes" in argv
        return response

    monkeypatch.setattr(remote, "_request", setup)
    with pytest.raises(Problem, match="invalid_device_response"):
        devices.setup_qwen4(project, "spark", HOST, "/model", "/python", 90, files)
    assert command(project, "list") == {"devices": []}


@pytest.mark.parametrize(
    "output",
    [
        b"/home/user/other\n",
        b"~/.relay-worker/worker\n",
        b"/home/A/../.relay-worker/worker\n",
        b"/x/.relay-worker/worker\nother\n",
        b"/tmp/command;/.relay-worker/worker\n",
        b"\xff",
    ],
)
def test_bad_default_path_never_becomes_a_command_or_starts_a_scan(project, monkeypatch, output):
    def inspect(argv, payload, timeout):
        assert argv[-2] == HOST and not payload
        assert shlex.split(argv[-1])[-1] == devices.LOCATE
        return output

    monkeypatch.setattr(remote, "_request", inspect)
    with pytest.raises(Problem):
        command(project, "add", "spark", "--host", HOST)
    assert not (project / SPACE).exists()


def test_add_recheck_and_forget_only_one_device(project, monkeypatch):
    calls = []

    def inspect(argv, payload, timeout):
        calls.append(argv)
        assert argv[0] == "ssh" and argv[-3:-1] == ["--", HOST]
        assert {
            "BatchMode=yes",
            "StrictHostKeyChecking=yes",
            "UpdateHostKeys=no",
            "VerifyHostKeyDNS=no",
            "ForwardAgent=no",
            "ClearAllForwardings=yes",
            "PermitLocalCommand=no",
            "ControlPath=none",
            "-T",
        } <= set(argv)
        assert shlex.split(argv[-1]) == ["python3", "-I", "-c", devices.INSPECT]
        assert WORKER not in str(argv) and str(project) not in str(argv)
        assert payload == WORKER.encode() and 0 < timeout <= 20
        return DIGEST

    monkeypatch.setattr(remote, "_request", inspect)
    new = add(project)
    fingerprint = new["fingerprint"]
    assert re.fullmatch("[0-9a-f]{64}", fingerprint)
    assert new == {"name": "spark", "fingerprint": fingerprint, "verified": True, "created": True}
    state = project / SPACE
    assert stat.S_IMODE(state.stat().st_mode) == 0o700
    assert stat.S_IMODE((state / devices.REGISTRY).stat().st_mode) == 0o600
    assert (state / ".gitignore").read_bytes() == b"*\n"
    assert add(project) == {**new, "created": False}
    local = devices.get(project, "spark", verify=False)
    assert local == {"host": HOST, "worker": WORKER, "timeout": 460, "fingerprint": fingerprint}
    assert command(project, "list") == {
        "devices": [{"name": "spark", "fingerprint": fingerprint, "timeout": 460}]
    }
    assert len(calls) == 2
    assert devices.get(project, "spark") == local
    assert command(project, "check", "spark") == {
        "name": "spark",
        "verified": True,
        "fingerprint": fingerprint,
    }
    assert command(project, "forget", "spark") == {"name": "spark", "forgotten": True}
    assert command(project, "list") == {"devices": []}
    assert len(calls) == 4


@pytest.mark.parametrize(
    "name,host,worker,timeout",
    [
        ("../other", HOST, WORKER, 30),
        ("untrusted command", HOST, WORKER, 30),
        ("spark", "a@b@c", WORKER, 30),
        ("spark", "host extra", WORKER, 30),
        ("spark", HOST, "relative", 30),
        ("spark", HOST, "/tmp/../worker", 30),
        ("spark", HOST, "/tmp/name;command", 30),
        ("spark", HOST, WORKER, 0),
        ("spark", HOST, WORKER, 3601),
    ],
)
def test_reject_invalid_inputs_before_network_or_storage(project, name, host, worker, timeout):
    with pytest.raises(Problem):
        add(project, name, host, worker, "--timeout", str(timeout))
    assert not (project / SPACE).exists()


@pytest.mark.parametrize(
    "raw", [b"", b"missing\n", b"F" * 64 + b"\n", DIGEST + DIGEST, DIGEST + b"other"]
)
def test_failed_inspection_cannot_create_a_binding(project, monkeypatch, raw):
    monkeypatch.setattr(remote, "_request", lambda *_: raw)
    with pytest.raises(Problem, match="invalid_device_response"):
        add(project)
    assert command(project, "list") == {"devices": []}


def test_identity_binds_host_and_path_and_never_overwrites(project, monkeypatch):
    calls = []

    def inspect(argv, payload, timeout):
        calls.append((argv[-2], payload, timeout))
        return DIGEST

    monkeypatch.setattr(remote, "_request", inspect)
    first = add(project)
    second = add(project, "other", "other-host")
    third = add(project, "alternate", HOST, "/other/worker", "--timeout", "9")
    assert len({row["fingerprint"] for row in (first, second, third)}) == 3
    assert calls[-1] == (HOST, b"/other/worker", 9)
    for dest in (("other-host", WORKER), (HOST, "/other/worker")):
        with pytest.raises(Problem, match="device_name_conflict"):
            add(project, "spark", *dest)
    assert len(calls) == 3
    monkeypatch.setattr(remote, "_request", lambda *_: b"b" * 64 + b"\n")
    for check in (lambda: add(project), lambda: devices.get(project, "spark")):
        with pytest.raises(Problem, match="device_changed"):
            check()
    assert devices.get(project, "spark", verify=False)["fingerprint"] == first["fingerprint"]
    assert command(project, "forget", "spark")["forgotten"]
    assert [r["name"] for r in command(project, "list")["devices"]] == ["alternate", "other"]


def test_forget_during_check_cancels_verified_result(project, monkeypatch):
    monkeypatch.setattr(remote, "_request", lambda *_: DIGEST)
    add(project)

    def inspect(*args):
        command(project, "forget", "spark")
        return DIGEST

    monkeypatch.setattr(remote, "_request", inspect)
    with pytest.raises(Problem, match="device_binding_changed"):
        devices.get(project, "spark")


@pytest.mark.parametrize("same", [True, False])
def test_concurrent_first_pairing_has_one_winner(project, monkeypatch, same):
    barrier = Barrier(2, timeout=5)

    def inspect(*args):
        barrier.wait()
        return DIGEST

    def pair(host):
        try:
            return add(project, host=host)
        except Problem as exc:
            return exc.details

    monkeypatch.setattr(remote, "_request", inspect)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(pair, [HOST, HOST if same else "other"]))
    assert sum(r.get("created", False) for r in results) == 1
    assert sum(r.get("error") == "device_binding_changed" for r in results) == int(not same)
    assert len(command(project, "list")["devices"]) == 1


def test_failed_atomic_replace_preserves_old_config(project, monkeypatch):
    monkeypatch.setattr(remote, "_request", lambda *_: DIGEST)
    add(project)
    folder = project / SPACE
    old = (folder / devices.REGISTRY).read_bytes()

    def fail(*args, **kwargs):
        raise OSError("simulated failure")

    monkeypatch.setattr(devices.os, "replace", fail)
    with pytest.raises(Problem):
        add(project, "second")
    assert (folder / devices.REGISTRY).read_bytes() == old
    assert not list(folder.glob(".device-*"))


@pytest.mark.parametrize(
    "kind",
    [
        "directory_link",
        "public_directory",
        "symlink",
        "hardlink",
        "fifo",
        "public_file",
        "ignore_link",
        "bad_ignore",
        "ignore_hardlink",
    ],
)
def test_local_unsafe_storage_rejected(project, tmp_path, kind):
    directory = project / SPACE
    directory.mkdir(mode=0o700)
    target = tmp_path / "keep"
    target.write_bytes(b"*\n")
    target.chmod(0o600)
    path = directory / devices.REGISTRY
    if kind == "directory_link":
        directory.rename(tmp_path / "actual")
        directory.symlink_to(tmp_path / "actual")
    elif kind == "public_directory":
        directory.chmod(0o755)
    elif kind == "symlink":
        path.symlink_to(target)
    elif kind == "hardlink":
        path.hardlink_to(target)
    elif kind == "fifo":
        os.mkfifo(path)
    elif kind == "public_file":
        path.write_bytes(b"{}")
        path.chmod(0o644)
    elif kind == "ignore_link":
        (directory / ".gitignore").symlink_to(target)
    elif kind == "bad_ignore":
        (directory / ".gitignore").write_text("!devices.json\n")
    else:
        (directory / ".gitignore").hardlink_to(target)
    with pytest.raises(Problem, match="unsafe_device_store"):
        add(project)
    assert target.read_bytes() == b"*\n"


@pytest.mark.parametrize(
    "bad",
    [
        b"{}",
        b'{"version":1,"version":1,"devices":{}}',
        b'{"version":true,"devices":{}}',
        b"\xff",
        b'{"version":1,"devices":{"bad":{}}}',
    ],
)
def test_registry_is_strict_input_not_commands(project, bad):
    state = project / SPACE
    state.mkdir(mode=0o700)
    (state / ".gitignore").write_bytes(b"*\n")
    (state / ".gitignore").chmod(0o600)
    path = state / devices.REGISTRY
    path.write_bytes(bad)
    path.chmod(0o600)
    with pytest.raises(Problem, match="invalid_device_store"):
        add(project)
    assert path.read_bytes() == bad


@pytest.fixture
def installation(tmp_path, monkeypatch):
    """Run the fixed read-only checker locally. Never dispatch SSH, a worker or a model."""
    directory = tmp_path.resolve() / "installed"
    directory.mkdir(mode=0o700)
    worker = directory / "worker"
    worker.write_text("#!/bin/sh\nexit 1\n")
    worker.chmod(0o700)
    for name in ("warm_worker.py", "qwen_worker.py"):
        (directory / name).write_text("raise SystemExit('not executable during inspection')\n")
        (directory / name).chmod(0o600)

    def local(argv, payload, timeout):
        python, *args = shlex.split(argv[-1])
        assert python == "python3" and args == ["-I", "-c", devices.INSPECT]
        proc = subprocess.run(
            [sys.executable, *args],
            input=payload,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode:
            raise Problem("worker_failed")
        return proc.stdout

    monkeypatch.setattr(remote, "_request", local)
    return worker


@pytest.mark.parametrize("name", ["worker", "qwen_worker.py", "warm_worker.py"])
def test_local_checker_pins_sibling_modules_without_running_them(project, installation, name):
    add(project, worker=installation)
    assert command(project, "check", "spark")["verified"]
    assert not (installation.parent / "__pycache__").exists()
    path = installation.with_name(name)
    path.write_bytes(path.read_bytes() + b"# new revision\n")
    with pytest.raises(Problem, match="device_changed"):
        devices.get(project, "spark")


@pytest.mark.parametrize(
    "unsafe",
    [
        "parent",
        "not_executable",
        "writable_worker",
        "writable_module",
        "linked_module",
        "fifo",
        "hardlink",
        "ancestor_link",
        "oversize",
    ],
)
def test_local_checker_rejects_unsafe_worker_files(project, installation, unsafe):
    worker = installation
    module = worker.with_name("qwen_worker.py")
    if unsafe == "parent":
        worker.parent.chmod(0o775)
    elif unsafe == "not_executable":
        worker.chmod(0o600)
    elif unsafe == "writable_worker":
        worker.chmod(0o722)
    elif unsafe == "writable_module":
        module.chmod(0o662)
    elif unsafe == "linked_module":
        module.rename(worker.with_name("backing"))
        module.symlink_to("backing")
    elif unsafe == "fifo":
        worker.rename(worker.with_name("backing"))
        os.mkfifo(worker)
    elif unsafe == "hardlink":
        worker.with_name("linked").hardlink_to(worker)
    elif unsafe == "ancestor_link":
        alias = worker.parent.with_name("alias")
        alias.symlink_to(worker.parent)
        worker = alias / "worker"
    else:
        worker.write_bytes(b"x" * (2**21 + 1))
    with pytest.raises(Problem, match="worker_failed"):
        add(project, worker=worker)
    assert command(project, "list") == {"devices": []}


def test_verified_worker_can_have_an_unready_state_directory(project, installation):
    for name in ("warm_worker.py", "qwen_worker.py"):
        installation.with_name(name).write_bytes((ROOT / "examples" / name).read_bytes())
    state = installation.parent / "state"
    state.mkdir()
    state.chmod(0o755)
    add(project, worker=installation)
    assert command(project, "check", "spark")["verified"]
    result = subprocess.run(
        [
            sys.executable,
            "-IB",
            installation.with_name("warm_worker.py"),
            "--check-state",
            "--state-dir",
            state,
        ],
        check=False,
        capture_output=True,
        input=b"",
        timeout=10,
    )
    assert result.returncode == 2 and not result.stdout
    assert b"0700" in result.stderr and str(state).encode() not in result.stderr
    assert not list(state.iterdir()) and stat.S_IMODE(state.stat().st_mode) == 0o755
