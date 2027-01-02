"""Offline project installer contract, exercised entirely through public entry points."""

import json
import os
import runpy
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "install.py"
LAUNCHER = Path(".agent-space/relay/relay")
CODEX = Path(".agents/skills/relay/SKILL.md")
CLAUDE = Path(".claude/skills/relay/SKILL.md")


@pytest.fixture
def project(tmp_path, monkeypatch):
    # Neither the real home nor the caller's cwd should become the installed project.
    home = tmp_path / "home"
    home.mkdir()
    for key in ("HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR", "XDG_CONFIG_HOME", "TMPDIR"):
        monkeypatch.setenv(key, str(home))
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.setenv("PIP_DISABLE_PIP_VERSION_CHECK", "1")
    elsewhere = tmp_path / "另一个 directory"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    target = tmp_path / "项目 '한글' $HOME"
    target.mkdir()
    return target


def run(*args, stdin=None, fail=False):
    proc = subprocess.run(
        args, input=stdin, capture_output=True, encoding="utf-8", timeout=45, check=False
    )
    if fail:
        assert proc.returncode != 0, proc.stdout
        return None
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def installer(project, action, *extra, fail=False):
    result = run(sys.executable, "-IB", INSTALLER, action, "--project", project, *extra, fail=fail)
    if not fail:
        assert result["ok"] is True


@pytest.mark.parametrize(
    ("options", "installed"),
    [
        ((), {CODEX}),
        (("--client", "claude"), {CLAUDE}),
        (("--client", "both"), {CODEX, CLAUDE}),
        (("--client", "generic"), set()),
    ],
)
def test_install_check_and_uninstall_from_other_directory(project, options, installed):
    launcher = project / LAUNCHER
    installer(project, "install", *options)
    assert launcher.is_file() and os.access(launcher, os.X_OK)
    for path in (CODEX, CLAUDE):
        if path in installed:
            assert (project / path).read_text(encoding="utf-8").strip()
        else:
            assert not (project / path.parent).exists()
    installer(project, "doctor")
    task = {"task": "local", "goal": "Check", "context": "In project", "next_step": "Review"}
    run(launcher, "create", stdin=json.dumps(task))
    assert run(launcher, "read", "local")["context"] == task["context"]
    run(launcher, "connect", "--agent", "claude", "--task", "local", "--smoke")
    installer(project, "doctor")
    assert (project / ".agent-space/workspace.sqlite3").is_file()
    assert not Path(".agent-space").exists()
    installer(project, "uninstall")
    assert not launcher.exists()
    assert all(not (project / path).exists() for path in installed)
    assert (project / ".agent-space/workspace.sqlite3").is_file()


def test_reinstall_and_remove_preserve_existing_tasks_and_other_skills(project):
    cli = [sys.executable, "-IB", ROOT / "local_mcp/pair.py", "--project", project]
    old = {"task": "kept", "goal": "existing", "context": "Private note", "next_step": "Check"}
    run(*cli, "create", stdin=json.dumps(old))
    before = run(*cli, "read", "kept")
    others = [
        project / ".agents/skills/typesafe-ai/SKILL.md",
        project / ".claude/skills/custom/SKILL.md",
        project / ".agent-space/notes.txt",
    ]
    for path in others:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"keep me")
    for _ in range(2):
        installer(project, "install", "--client", "both")
        assert run(project / LAUNCHER, "read", "kept") == before
    installer(project, "doctor")
    installer(project, "uninstall")
    assert run(*cli, "read", "kept") == before
    assert all(path.read_bytes() == b"keep me" for path in others)


@pytest.mark.parametrize("directory", [CODEX.parent, CLAUDE.parent, LAUNCHER.parent])
@pytest.mark.parametrize("linked", [False, True])
def test_refuse_preexisting_name_or_link(project, directory, linked):
    name = project / directory
    (project / ".agent-space").mkdir(mode=0o700)
    name.parent.mkdir(parents=True, exist_ok=True)
    original = project.parent / "other target" if linked else name
    original.mkdir()
    marker = original / "SKILL.md"
    marker.write_bytes(b"user content")
    if linked:
        name.symlink_to(original, target_is_directory=True)
    installer(project, "install", "--client", "both", fail=True)
    assert name.is_symlink() == linked
    assert name.resolve() == original.resolve()
    assert list(original.iterdir()) == [marker]
    assert marker.read_bytes() == b"user content"


@pytest.mark.parametrize("relative", [CODEX, CLAUDE, LAUNCHER])
def test_uninstall_refuses_changed_user_file(project, relative):
    installer(project, "install", "--client", "both")
    changed = project / relative
    edited = changed.read_bytes() + b"\n# local edit\n"
    changed.write_bytes(edited)
    installer(project, "uninstall", fail=True)
    assert changed.read_bytes() == edited


def test_doctor_checks_the_launchers_own_interpreter(project):
    env = project.parent / "temporary venv"
    run_python = env / "bin/python"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", env], check=True, timeout=30)
    run(run_python, "-IB", INSTALLER, "install", "--project", project, "--client", "generic")
    env.rename(project.parent / "moved venv")

    doctor = subprocess.run(
        [sys.executable, "-IB", INSTALLER, "doctor", "--project", project],
        check=False,
        capture_output=True,
        timeout=30,
    )
    assert doctor.returncode != 0
    assert "Relay launcher failed" in json.loads(doctor.stderr)["error"]
    installer(project, "uninstall")


def test_previous_release_can_be_checked_and_removed_but_not_overwritten(project):
    args = [sys.executable, "-IB", INSTALLER, "--project", project]
    current = run(*args, "install", "--client", "generic")["version"]
    launcher = project / LAUNCHER
    task = {"task": "kept", "goal": "Check", "context": "Existing", "next_step": "Review"}
    run(launcher, "create", stdin=json.dumps(task))
    before = run(launcher, "read", "kept")
    manifest = launcher.parent / "manifest.json"
    record = json.loads(manifest.read_bytes())
    assert record["version"] == current != "0.7.0"

    # Isolate the version check even if all the generic runtime files still match.
    for version in ("9.9.9", "0.7.0"):
        record["version"] = version
        manifest.write_text(json.dumps(record), encoding="utf-8")
        run(*args, "install", "--client", "codex", fail=True)
        assert not (project / CODEX).exists() and json.loads(manifest.read_bytes()) == record
        if version == "9.9.9":
            run(*args, "doctor", fail=True)
            run(*args, "uninstall", fail=True)

    assert run(*args, "doctor")["version"] == "0.7.0"
    guide = launcher.parent / "README.md"
    original = guide.read_bytes()
    guide.write_bytes(b"local edit")
    run(*args, "doctor", fail=True)
    run(*args, "uninstall", fail=True)
    assert guide.read_bytes() == b"local edit"
    guide.write_bytes(original)
    assert run(*args, "uninstall")["version"] == "0.7.0"
    assert run(*args, "install")["version"] == current
    assert run(launcher, "read", "kept") == before


def test_additions_are_required_only_for_installs_that_shipped_them(project):
    installer(project, "install", "--client", "generic")
    base = project / LAUNCHER.parent
    manifest = base / "manifest.json"
    record = json.loads(manifest.read_bytes())
    for suffix in (".md", ".zh-CN.md"):
        product = "PRODUCT" + suffix
        assert product in (base / ("README" + suffix)).read_text(encoding="utf-8")

    # Walk back through older layouts. Each loss must be detected until
    # the manifest also matches the corresponding older installation.
    for additions in (
        (
            "local_mcp/coord.py",
            "local_mcp/coord_cases.py",
            "local_mcp/coord_view.py",
            "docs/coordination.md",
            "docs/coordination.zh-CN.md",
        ),
        (
            "local_mcp/team_discover.py",
            "local_mcp/team_integrate.py",
            "local_mcp/team_listen.py",
            "local_mcp/team_merge.py",
        ),
        (
            "local_mcp/team.py",
            "local_mcp/team_agree.py",
            "local_mcp/team_cases.py",
            "local_mcp/team_compare.py",
            "local_mcp/team_contract.py",
            "local_mcp/team_decide.py",
            "local_mcp/team_git.py",
            "local_mcp/team_graph.py",
            "local_mcp/team_mcp.py",
            "local_mcp/team_packet.py",
            "local_mcp/team_source.py",
            "local_mcp/team_wake.py",
        ),
        ("local_mcp/completion.py",),
        ("local_mcp/continuity.py",),
        ("local_mcp/automatic_handoff.py",),
        ("skills/relay/advanced.md",),
        ("local_mcp/memory_recall.py",),
        ("local_mcp/memory_git.py",),
        ("local_mcp/memory_pair.py", "local_mcp/memory_service.py"),
        ("local_mcp/memory_folder.py", "local_mcp/memory_ssh.py", "local_mcp/memory_sync.py"),
        ("local_mcp/memory.py",),
        ("local_mcp/discovery.py",),
        (
            "SECURITY.zh-CN.md",
            "CHANGELOG.zh-CN.md",
            "CONTRIBUTING.zh-CN.md",
            "local_mcp/README.zh-CN.md",
            "docs/connector.zh-CN.md",
            "docs/devices.zh-CN.md",
            "docs/dispatch.zh-CN.md",
            "docs/folder.zh-CN.md",
            "docs/ssh.zh-CN.md",
        ),
        ("assets/relay.svg", "README.zh-CN.md", "INSTALL.zh-CN.md", "PRODUCT.zh-CN.md"),
        ("PRODUCT.md",),
    ):
        for name in additions:
            guide = base / name
            assert guide.read_bytes() == (ROOT / name).read_bytes()
            guide.unlink()
            if name == "assets/relay.svg":
                guide.parent.rmdir()
            installer(project, "doctor", fail=True)
            del record["files"][str(guide.relative_to(project))]
            manifest.write_text(json.dumps(record), encoding="utf-8")
        if record["version"] != "0.7.0":
            # Omitting coordination files from a current manifest is still corruption.
            installer(project, "doctor", fail=True)
            installer(project, "uninstall", fail=True)
            record["version"] = "0.7.0"
            manifest.write_text(json.dumps(record), encoding="utf-8")
        installer(project, "doctor")

    # An old installation never owned this directory, even when it is empty.
    assets = base / "assets"
    assets.mkdir()
    installer(project, "uninstall", fail=True)
    assert manifest.is_file() and assets.is_dir()
    assets.rmdir()
    installer(project, "uninstall")
    assert not base.exists()


def test_offline_one_file_install_reversible_without_source(project):
    package = project.parent / "Relay.pyz"
    build = [sys.executable, "-IB", ROOT / "scripts/package_relay.py", "--installer", "--output"]
    subprocess.run([*build, package], check=True, timeout=20)
    twin = project.parent / "twin.pyz"
    subprocess.run([*build, twin], check=True, timeout=20)
    assert package.read_bytes() == twin.read_bytes()
    for changed in (True, False):
        state = run(sys.executable, "-IB", package, "install", "--project", project)
        assert state["ok"] and state["changed"] is changed
        assert state["checks"] == {"mcp_read": True, "local_reply": True}
        assert not state["network"]
    subprocess.run([project / LAUNCHER, "coord", "--help"], check=True, timeout=20)
    assert not (project / ".agent-space/workspace.sqlite3").exists()
    package.unlink()
    installed = project / ".agent-space/relay/install.py"
    assert run(sys.executable, "-IB", installed, "doctor", "--project", project)["ok"]
    assert run(sys.executable, "-IB", installed, "uninstall", "--project", project)["ok"]


@pytest.fixture
def offline_pairing(project, monkeypatch):
    package = project.parent / "Relay.pyz"
    subprocess.run(
        [
            sys.executable,
            "-IB",
            ROOT / "scripts/package_relay.py",
            "--installer",
            "--output",
            package,
        ],
        check=True,
        timeout=20,
    )
    # Resolve only the launcher helper and this test's SSH double, never the system SSH.
    tools = project.parent / "bin"
    tools.mkdir()
    (tools / "dirname").symlink_to(shutil.which("dirname"))
    (tools / "python3").symlink_to(Path(sys.executable).resolve())
    stub = tools / "ssh"
    stub.write_text(
        """#!/usr/bin/env python3
import hashlib, json, shlex, subprocess, sys
from pathlib import Path

host, command = sys.argv[-2:]
data = sys.stdin.read()
worker = "/home/reviewer/.relay-worker/worker"
if host == "spark-q4":
    worker = str(Path.home() / ".relay-worker-qwen4/worker")
with Path(__file__).with_name("calls").open("a") as log:
    print(json.dumps([host, data]), file=log)
assert "StrictHostKeyChecking=yes" in sys.argv and "BatchMode=yes" in sys.argv
if host == "unreachable":
    raise SystemExit(1)
if command == worker:
    print(json.dumps({"id": json.loads(data)["id"], "answer": "17"}))
elif host == "spark-q4":
    assert command.startswith("python3 -I -c ") and str(Path.home()) not in command
    if data == worker:
        print(hashlib.sha256(Path(worker).read_bytes()).hexdigest())
    else:
        # Run the exact remote bootstrap. Only the vLLM probe and inference are fakes.
        subprocess.run(shlex.split(command), input=data, text=True, check=True)
else:
    assert command.startswith("python3 -I -c ") and data in ("", worker)
    print("a" * 64 if data else worker)
"""
    )
    stub.chmod(0o700)
    monkeypatch.setenv("PATH", str(tools))
    return (sys.executable, "-IB", package, "--project", project), tools / "calls"


def test_install_and_test_handoff_once_from_zipapp(project, offline_pairing):
    cmd, calls = offline_pairing
    options = (
        "install",
        "--client",
        "codex",
        "--pair",
        "spark",
        "--host",
        "trusted",
        "--test-handoff",
    )
    first = run(*cmd, *options)
    assert first["ok"] and first["network"] and first["pairing"]["verified"]
    assert first["skills"] == ["codex"] and not first["skill_permission_required"]
    assert (project / CODEX).is_file()
    handoff = first["handoff"]
    assert handoff["status"] == "checked" and handoff["answer_matches"] is True
    assert handoff["dispatched"] and not handoff["reused"]
    assert run(project / LAUNCHER, "read", handoff["review"])["context"].endswith("\n\n17")

    before = calls.read_text().splitlines()
    again = run(*cmd, *options)
    assert again["pairing"]["verified"] and again["network"]
    assert again["handoff"]["reused"] and not again["handoff"]["dispatched"]
    assert again["handoff"]["review"] == handoff["review"]
    events = [json.loads(line) for line in calls.read_text().splitlines()]
    assert {host for host, _ in events} == {"trusted"}
    # Rechecking the fingerprint is required even when the receipt already exists.
    assert ["trusted", "/home/reviewer/.relay-worker/worker"] in events[len(before) :]
    [sample] = [json.loads(data) for _, data in events if data.startswith("{")]
    assert set(sample) == {"id", "version", "brief"}
    assert "9" in sample["brief"] and "8" in sample["brief"] and "17" not in sample["brief"]


@pytest.mark.parametrize("idle", [None, 1, 600])
def test_qwen4_setup_from_zipapp_and_pinned_retries(project, offline_pairing, idle):
    cmd, calls = offline_pairing
    home = Path.home()
    model = home / "weight's $HOME"
    (model / "tokenizer-compat").mkdir(parents=True)
    (model / "config.json").write_text("{}")
    python = home / "test python"
    python.write_text('#!/bin/sh\nset -eu\ntest "$1" = -IB\ntest "$2" = -c\necho 0.test\n')
    python.chmod(0o700)
    default = home / ".relay-worker/worker"
    default.parent.mkdir()
    default.write_text("keep existing worker")
    (project / "local.txt").write_text("private project marker")
    setup = (
        *cmd,
        "install",
        "--pair",
        "spark",
        "--host",
        "spark-q4",
        "--setup-qwen4",
        "--model",
        model,
        "--python",
        python,
    )
    if idle is not None:
        setup += ("--idle-seconds", str(idle))
    # A user who omitted -B must still be able to reinstall and run doctor.
    first = run(setup[0], *setup[2:])
    assert run(*cmd, "doctor")["ok"]
    assert first["worker"] == {"profile": "qwen4", "changed": True}
    assert first["pairing"]["verified"] and "handoff" not in first
    launcher = home / ".relay-worker-qwen4/worker"
    original = launcher.read_bytes()
    args = shlex.split(launcher.read_text().splitlines()[-1])
    assert args[1] == str(python) and args[args.index("--model") + 1] == str(model.resolve())
    assert "--qwen4" in args and "--cache-usage" in args and "--prefix-cache" not in args
    events = [json.loads(line)[1] for line in calls.read_text().splitlines()]
    [sent] = [json.loads(data) for data in events if data.startswith("{")]
    assert set(sent) == {"files", "model", "python", "idle"}
    assert sent["idle"] == (90 if idle is None else idle)
    names = ("install.py", "examples/qwen_worker.py", "examples/warm_worker.py")
    assert sent["files"] == {name: (ROOT / name).read_text() for name in names}
    assert "private project marker" not in calls.read_text()

    again = run(*setup, "--test-handoff")
    assert not again["worker"]["changed"] and again["handoff"]["answer_matches"]
    assert again["pairing"]["fingerprint"] == first["pairing"]["fingerprint"]
    assert run(*setup, "--test-handoff")["handoff"]["reused"]
    run(*setup, "--idle-seconds", "25", fail=True)
    assert launcher.read_bytes() == original and default.read_text() == "keep existing worker"
    launcher.write_bytes(original + b"# changed\n")
    before = len(calls.read_text().splitlines())
    run(*setup, "--test-handoff", fail=True)
    # On a fingerprint mismatch the retry stops before provisioning or sending a brief.
    assert [json.loads(line)[1] for line in calls.read_text().splitlines()[before:]] == [
        str(launcher)
    ]


def test_pair_only_never_calls_model_and_doctor_stays_offline(offline_pairing):
    cmd, calls = offline_pairing
    result = run(*cmd, "install", "--pair", "spark")
    assert result["network"] and result["pairing"]["verified"] and not result.get("handoff")
    before = calls.read_bytes()
    assert [json.loads(line) for line in before.splitlines()] == [
        ["spark", ""],
        ["spark", "/home/reviewer/.relay-worker/worker"],
    ]
    doctor = run(*cmd, "doctor")
    assert doctor["ok"] and not doctor["network"]
    assert calls.read_bytes() == before


def test_pairing_failure_preserves_verified_local_install(project, offline_pairing):
    cmd, calls = offline_pairing
    proc = subprocess.run(
        [*cmd, "install", "--pair", "unreachable", "--test-handoff"],
        check=False,
        capture_output=True,
        timeout=45,
    )
    assert proc.returncode != 0
    state = json.loads(proc.stdout)
    assert not state["ok"] and state["network"] and state["error"]
    assert state["checks"] == {"mcp_read": True, "local_reply": True}
    assert (project / LAUNCHER).is_file() and run(*cmd, "doctor")["ok"]
    assert [json.loads(line) for line in calls.read_text().splitlines()] == [["unreachable", ""]]


PAIRED_SETUP = ("install", "--pair", "spark", "--setup-qwen4")
REMOTE_PATHS = ("--model", "/weights", "--python", "/bin/python3")


@pytest.mark.parametrize(
    "args",
    [
        ("install", "--pair", "spark", "--test"),
        ("install", "--test-handoff"),
        ("install", "--host", "trusted"),
        ("install", "--pair", ""),
        ("install", "--pair", "spark", "--host", ""),
        ("doctor", "--pair", "spark", "--test-handoff"),
        ("uninstall", "--pair", "spark"),
        ("worker", "--pair", "spark"),
        ("install", "--setup-qwen4", *REMOTE_PATHS),
        ("install", "--pair", "   ", "--setup-qwen4", *REMOTE_PATHS),
        ("install", "--pair", "x" * 49, "--setup-qwen4", *REMOTE_PATHS),
        ("install", "--pair", "spark!", "--setup-qwen4", *REMOTE_PATHS),
        (*PAIRED_SETUP, *REMOTE_PATHS, "--host", "bad host"),
        (*PAIRED_SETUP, "--python", "/bin/python3"),
        (*PAIRED_SETUP, "--model", "/weights"),
        (*PAIRED_SETUP, "--model", "weights", "--python", "/bin/python3"),
        (*PAIRED_SETUP, "--model", "/weights", "--python", "python3"),
        (*PAIRED_SETUP, *REMOTE_PATHS, "--idle-seconds", "0"),
        (*PAIRED_SETUP, *REMOTE_PATHS, "--idle-seconds", "601"),
        (*PAIRED_SETUP, *REMOTE_PATHS, "--idle-seconds", "-1"),
        (*PAIRED_SETUP, *REMOTE_PATHS, "--idle-seconds", "invalid"),
        (*PAIRED_SETUP, *REMOTE_PATHS, "--idle-seconds", "1.5"),
        (*PAIRED_SETUP, *REMOTE_PATHS, "--idle-sec", "30"),
        ("install", "--pair", "spark", "--setup-qwen", *REMOTE_PATHS),
        ("install", "--model", "/weights"),
        ("install", "--python", "/bin/python3"),
        ("install", "--qwen4"),
        ("install", "--cache-usage"),
        ("install", "--regression-json"),
    ],
)
def test_invalid_pairing_flags_rejected_before_install_or_ssh(project, offline_pairing, args):
    cmd, calls = offline_pairing
    proc = subprocess.run([*cmd, *args], check=False, capture_output=True, timeout=20)
    assert proc.returncode == 2 and b"usage:" in proc.stderr
    assert not calls.exists() and not any(project.iterdir())


@pytest.mark.parametrize(
    "args",
    [
        ("worker", "--qwen4", "--regression-json"),
        (*PAIRED_SETUP, *REMOTE_PATHS, "--qwen4"),
        (*PAIRED_SETUP, *REMOTE_PATHS, "--regression-json"),
    ],
)
def test_worker_profiles_are_mutually_exclusive(project, offline_pairing, args):
    cmd, calls = offline_pairing
    proc = subprocess.run([*cmd, *args], check=False, capture_output=True, timeout=20)
    assert proc.returncode == 2 and b"not allowed with argument" in proc.stderr
    assert not calls.exists() and not any(project.iterdir())


def test_intermediate_link_cannot_redirect_skill_install(project):
    outside = project.parent / "unrelated"
    outside.mkdir()
    (project / ".agents").symlink_to(outside, target_is_directory=True)
    installer(project, "install", fail=True)
    assert not any(outside.iterdir()) and not (project / LAUNCHER).exists()


def test_worker_is_offline_and_refuses_replacement(project, monkeypatch):
    # This stand-in answers the interpreter version probe only. No local model needed.
    model = project / "mock weights"
    model.mkdir()
    (model / "config.json").write_text("{}")
    monkeypatch.setenv("HOME", str(project))
    interpreter = project / "test python"
    interpreter.write_text('#!/bin/sh\nset -eu\ntest "$1" = -IB\ntest "$2" = -c\necho 0.test\n')
    interpreter.chmod(0o700)
    cmd = [sys.executable, "-IB", INSTALLER, "worker", "--model", model, "--python", interpreter]
    for changed in (True, False):
        state = run(*cmd)
        assert state["changed"] is changed
        assert state["model_started"] is False
    worker = project / ".relay-worker/worker"
    assert worker.stat().st_mode & 0o777 == 0o700
    before = worker.read_bytes()
    assert not (project / ".agent-space").exists()
    run(*cmd, "--idle-seconds", "25", fail=True)
    assert worker.read_bytes() == before


def test_manual_file_in_installation_survives_removal_attempt(project):
    installer(project, "install")
    extra = project / ".agent-space/relay/note.txt"
    extra.write_text("mine")
    installer(project, "uninstall", fail=True)
    assert extra.read_text() == "mine" and (project / LAUNCHER).exists()


def test_protected_skill_root_is_reported_then_can_be_enabled(
    project, monkeypatch, offline_pairing, capsys
):
    cmd, calls = offline_pairing
    options = ("install", "--client", "codex", "--pair", "spark", "--test-handoff")
    mkdir = Path.mkdir
    denied = project / ".agents"

    def protect(path, *args, **kwargs):
        if path == denied:
            raise PermissionError(1, "Operation not permitted", str(path))
        return mkdir(path, *args, **kwargs)

    with monkeypatch.context() as m:
        # Run the same archive in-process so the denied directory can be simulated
        # even on CI runners that own every test path.
        m.setattr(Path, "mkdir", protect)
        m.setattr(sys, "argv", [str(arg) for arg in (*cmd[2:], *options)])
        previous = os.umask(0o077)
        try:
            with pytest.raises(SystemExit) as stopped:
                runpy.run_path(sys.argv[0], run_name="__main__")
        finally:
            os.umask(previous)
        state = json.loads(capsys.readouterr().out)
        assert stopped.value.code == 2 and state["error"] == "skill_permission_required"
        assert state["client"] == "generic" and state["changed"] and state["checks"]["mcp_read"]
        assert state["skill_permission_required"] and not state["skills"]
        assert not state["network"] and not calls.exists()
        assert not denied.exists() and (project / LAUNCHER).is_file()
        assert not (project / CLAUDE).exists()
    enabled = run(*cmd, *options)
    assert enabled["skills"] == ["codex"] and enabled["handoff"]["answer_matches"]
    assert (project / CODEX).is_file()
    installer(project, "doctor")
    installer(project, "uninstall")


def test_uninstall_does_not_leave_authorization_for_a_later_install(project):
    installer(project, "install", "--client", "both")
    launcher = project / LAUNCHER
    for client in ("codex", "claude"):
        run(launcher, "auto", "on", "--client", client)
    for client in ("codex", "claude"):
        installer(project, "uninstall", fail=True)
        assert launcher.is_file()
        run(launcher, "auto", "off", "--client", client)
    installer(project, "uninstall")
    installer(project, "install", "--client", "both")
    for client in ("codex", "claude"):
        assert run(launcher, "auto", "status", "--client", client)["status"] == "off"


@pytest.mark.parametrize(
    "args",
    [
        ("install", "--git-context", "git@github.com:org/project.git"),
        ("install", "--git-context", "https://user@example.test/project.git"),
        ("install", "--git-context", "https://example.test/project.git", "--pair", "spark"),
        ("install", "--init-context"),
        ("doctor", "--git-context", "https://example.test/project.git"),
    ],
)
def test_invalid_git_context_stops_before_install(project, args):
    installer(project, *args, fail=True)
    assert not any(project.iterdir())


def test_https_pairing_redacts_login_failure_and_can_retry(project, monkeypatch):
    tools = project.parent / "tools"
    tools.mkdir()
    git = tools / "git"
    git.write_text(
        "#!/bin/sh\n"
        'test "$GIT_ALLOW_PROTOCOL" = https && test "$GIT_TERMINAL_PROMPT" = 0 || exit 1\n'
        'case "$*" in\n'
        "  *'remote get-url'*) echo https://example.test/user/context.git;;\n"
        "  *'ls-remote'*) if test -z \"$ALLOW_TEST_ACCESS\"; then\n"
        "    echo 'fatal: could not read Username for PRIVATE-DIAGNOSTIC' >&2; exit 128; fi;;\n"
        "  *'push --quiet'*) echo marker >> \"$HOME/pushed\";;\n"
        "esac\n"
    )
    git.chmod(0o700)
    monkeypatch.setenv("PATH", str(tools) + os.pathsep + os.environ["PATH"])
    monkeypatch.delenv("ALLOW_TEST_ACCESS", raising=False)
    cmd = [
        sys.executable,
        "-IB",
        INSTALLER,
        "install",
        "--project",
        project,
        "--client",
        "generic",
        "--git-context",
        "https://example.test/user/context.git",
    ]
    result = subprocess.run(cmd, check=False, capture_output=True, timeout=30)
    assert result.returncode == 2 and not result.stderr
    report = json.loads(result.stdout)
    assert report["error"] == "git_https_auth_required" and report["checks"]["mcp_read"]
    assert b"PRIVATE-DIAGNOSTIC" not in result.stdout and b"example.test" not in result.stdout
    monkeypatch.setenv("ALLOW_TEST_ACCESS", "1")
    empty = subprocess.run(cmd, check=False, capture_output=True, timeout=30)
    assert json.loads(empty.stdout)["error"] == "git_sync_not_initialized"
    assert not (Path.home() / "pushed").exists()
    report = run(*cmd, "--init-context")
    assert report["pairing"]["name"] == "relay-current" and not report["changed"]
    assert (Path.home() / "pushed").read_text() == "marker\n"
    assert run(project / LAUNCHER, "auto", "status")["status"] == "off"
