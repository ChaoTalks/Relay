"""Exercise real service file handling with isolated homes and fake process managers."""

import os
import plistlib
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_mcp import memory_service as service
from local_mcp.store import Problem


@pytest.fixture(params=["darwin", "linux"])
def job(tmp_path, request, monkeypatch):
    home = tmp_path / "isolated home"
    home.mkdir(mode=0o700)
    root = home / '项目 with $HOME and 100% "quoted" \\'
    app = root / ".agent-space/relay/local_mcp/pair.py"
    app.parent.mkdir(parents=True)
    app.write_text("# never executed")
    app.chmod(0o600)
    mac = request.param == "darwin"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / "xdg"))
    monkeypatch.setattr(
        service, "sys", SimpleNamespace(executable=sys.executable, platform=request.param)
    )
    monkeypatch.setattr(service, "time", SimpleNamespace(sleep=lambda _: None))
    data = SimpleNamespace(
        root=root,
        app=app,
        mac=mac,
        operations=[],
        loaded=False,
        running=False,
        broken=False,
        foreign=False,
        directory=home / ("Library/LaunchAgents" if mac else "xdg/systemd/user"),
        manage=lambda action: service.manage(root, "review", action),
    )

    def run(command, **kwargs):
        assert kwargs["timeout"] and "shell" not in kwargs
        if mac:
            assert command[0] == "/bin/launchctl"
            op = command[1]
        else:
            assert command[:2] == ["/usr/bin/systemctl", "--user"]
            op = command[2]
        data.operations.append(op)
        if op in ("show", "print"):
            if not data.loaded:
                return subprocess.CompletedProcess(
                    command, 113 if mac else 4, "LoadState=not-found\n", "Could not find service"
                )
            path = (
                Path("/another/app") if data.foreign else next(data.directory.glob("org.relay.*"))
            )
            if mac:
                text = f"\tpath = {path}\n\tstate = {'running' if data.running else 'waiting'}\n\tlast exit code = 2\n"
            else:
                text = f"FragmentPath={path}\nActiveState={'active' if data.running else 'inactive'}\nLoadState=loaded\nExecMainStatus=2\n"
            return subprocess.CompletedProcess(command, 0, text, "")
        if op in ("bootstrap", "kickstart", "enable", "start"):
            data.loaded = True
            data.running = not data.broken
        elif op in ("bootout", "disable", "stop"):
            data.running = False
            data.loaded = op == "stop"
        else:
            assert op == "daemon-reload"
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(service.subprocess, "run", run)
    return data


def test_start_stop_and_remove_only_our_definition(job):
    assert not job.manage("status")["enabled"] and not job.directory.exists()
    enabled = job.manage("enable")
    assert enabled["enabled"] and enabled["running"]
    (path,) = job.directory.iterdir()
    assert path.stat().st_mode & 0o077 == 0
    before = path.read_bytes()
    if job.mac:
        doc = plistlib.loads(before)
        assert doc["KeepAlive"] and doc["RunAtLoad"] and doc["ThrottleInterval"] > 0
        assert doc["ProgramArguments"] == [
            sys.executable,
            "-IB",
            str(job.app),
            "--project",
            str(job.root),
            "memory",
            "sync",
            "review",
            "--paired",
            "--watch",
        ]
    else:
        text = before.decode()
        assert "Restart=always" in text and "WantedBy=default.target" in text
        assert r"项目 with $$HOME and 100%% \"quoted\" \\" in text
        assert '"review" "--paired" "--watch"' in text
    assert job.manage("enable") == enabled and path.read_bytes() == before
    assert job.manage("status") == enabled
    off = job.manage("stop")
    assert off["enabled"] and not off["running"] and path.is_file()
    assert job.manage("start")["running"]
    assert not job.manage("disable")["enabled"] and not path.exists()
    assert not job.manage("disable")["enabled"]
    with pytest.raises(Problem, match="memory_service_not_enabled"):
        job.manage("start")


@pytest.mark.parametrize("change", ["body", "hardlink", "symlink", "manager"])
def test_refuses_to_start_stop_or_remove_foreign_job(job, change):
    job.manage("enable")
    (path,) = job.directory.iterdir()
    extra = job.root / "other"
    if change == "body":
        path.write_text("edited")
    if change == "hardlink":
        os.link(path, extra)
    if change == "symlink":
        path.rename(extra)
        path.symlink_to(extra)
    if change == "manager":
        job.foreign = True
    job.operations.clear()
    for action in ("enable", "start", "stop", "disable"):
        with pytest.raises(Problem, match="memory_service_conflict"):
            job.manage(action)
    assert path.exists() and set(job.operations) <= {"print", "show"}


def test_failed_start_rolls_back_and_reports_access_problem(job):
    job.broken = True
    with pytest.raises(Problem, match="memory_service_start_failed") as err:
        job.manage("enable")
    assert err.value.details["last_exit"] == 2
    if job.mac:
        assert "Files and Folders" in err.value.details["hint"]
    assert not list(job.directory.iterdir())
    assert not job.loaded


def test_error_for_unavailable_manager_does_not_disable_an_existing_job(job, monkeypatch):
    job.manage("enable")
    (path,) = job.directory.iterdir()

    def no_manager(*args, **kwargs):
        raise subprocess.TimeoutExpired("manager", 15)

    monkeypatch.setattr(service.subprocess, "run", no_manager)
    with pytest.raises(Problem, match="memory_service_unavailable"):
        job.manage("disable")
    assert path.exists()


def test_missing_install_or_unsafe_startup_folder(job):
    job.app.unlink()
    with pytest.raises(Problem, match="memory_service_install_required"):
        job.manage("enable")
    job.app.touch(mode=0o600)
    job.directory.parent.mkdir(parents=True)
    job.directory.symlink_to(job.root, target_is_directory=True)
    with pytest.raises(Problem, match="unsafe_memory_service_path"):
        job.manage("enable")
    assert not job.operations


def test_service_must_point_to_an_installed_program(job):
    with pytest.raises(Problem, match="memory_service_not_enabled"):
        job.manage("start")
    other = job.root / "different.py"
    job.app.rename(other)
    job.app.symlink_to(other)
    with pytest.raises(Problem, match="memory_service_install_required"):
        job.manage("enable")
    assert not job.operations and not job.directory.exists()


def test_registered_process_does_not_prove_sync(monkeypatch):
    monkeypatch.setattr(service, "time", SimpleNamespace(time=lambda: 500))
    monkeypatch.setattr(service, "sys", SimpleNamespace(platform="darwin"))
    assert service.diagnostics({"running": False}) == {"sync_report": "inactive"}

    def report(observed):
        return service.diagnostics(
            {"running": True, "last_sync": {"state": "offline", "observed": observed}}
        )

    assert report(None)["sync_report"] == "unobserved"
    assert "Files and Folders" in report(None)["hint"]
    assert report(470) == {"sync_report": "recent", "report_age_seconds": 30}
    assert report(401)["sync_report"] == "stale"
    assert report(501)["sync_report"] == "clock_changed"
