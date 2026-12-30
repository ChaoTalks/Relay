"""Optional per-user login service for one previously paired memory."""

import fcntl
import os
import plistlib
import re
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from local_mcp import memory
from local_mcp.store import SPACE, Problem, content_id

LAUNCHCTL = "/bin/launchctl"
SYSTEMCTL = "/usr/bin/systemctl"


def _quote(value):
    # systemd.service(5) parses specifiers and environment variables even inside quotes.
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
    return f'"{escaped}"'


def _definition(root, name, label, mac):
    program = root / SPACE / "relay/local_mcp/pair.py"
    args = [sys.executable, "-IB", str(program), "--project", str(root), "memory", "sync"]
    args += (
        ["--paired", "--watch", "--", name]
        if name.startswith("-")
        else [name, "--paired", "--watch"]
    )
    if any(not arg.isprintable() for arg in args):
        raise Problem("unsafe_memory_service_path")
    if mac:
        return plistlib.dumps(
            {
                "Label": label,
                "ProgramArguments": args,
                "RunAtLoad": True,
                "KeepAlive": True,
                "ThrottleInterval": 10,
                "ProcessType": "Background",
            }
        )
    command = " ".join(map(_quote, args))
    return (
        "[Unit]\nDescription=Relay memory sync\n\n"
        f"[Service]\nType=exec\nExecStart={command}\n"
        "Restart=always\nRestartSec=10\nStandardOutput=null\nUMask=0077\n\n"
        "[Install]\nWantedBy=default.target\n"
    ).encode()


def _control(mac, *args, query=False):
    cmd = [LAUNCHCTL] if mac else [SYSTEMCTL, "--user"]
    try:
        result = subprocess.run(
            [*cmd, *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Problem("memory_service_unavailable", operation=args[0]) from exc
    if result.returncode:
        if query and (
            (mac and "Could not find service" in result.stderr)
            or (not mac and "LoadState=not-found" in result.stdout.splitlines())
        ):
            return ""
        raise Problem("memory_service_command_failed", operation=args[0], code=result.returncode)
    return result.stdout


def _state(mac, target, path):
    if mac:
        text = _control(True, "print", target, query=True)
        if not text:
            return False, False, None
        # launchctl can print nested objects with a second state or path.
        fields = {}
        for key, value in re.findall(
            r"^\s*(path|state|last exit code) = (.+)$", text, re.MULTILINE
        ):
            fields.setdefault(key, value)
        if fields.get("path") != str(path):
            raise Problem("memory_service_conflict")
        code = fields.get("last exit code", "")
        return True, fields.get("state") == "running", int(code) if code.isdecimal() else None
    text = _control(
        False,
        "show",
        target,
        "--property=LoadState,ActiveState,FragmentPath,DropInPaths,ExecMainStatus",
        query=True,
    )
    fields = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
    if not text or fields.get("LoadState") == "not-found":
        return False, False, None
    if fields.get("FragmentPath") != str(path) or fields.get("DropInPaths"):
        raise Problem("memory_service_conflict")
    code = fields.get("ExecMainStatus", "")
    return True, fields.get("ActiveState") == "active", int(code) if code.isdecimal() else None


def _owned(path, data):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
        or info.st_size != len(data)
        or path.read_bytes() != data
    ):
        raise Problem("memory_service_conflict")
    return True


def _stop(mac, target, path, remove):
    loaded, _, _ = _state(mac, target, path)
    if mac and loaded:
        _control(True, "bootout", target)
    if not mac:
        if remove:
            _control(False, "disable", "--now", target)
        elif loaded:
            _control(False, "stop", target)


def _change(mac, target, path, data, action):
    exists = _owned(path, data)
    if not exists and action not in ("enable", "start"):
        return False, False, None
    loaded, running, code = _state(mac, target, path)
    if not exists:
        if loaded:
            raise Problem("memory_service_conflict")
        if action == "start":
            raise Problem("memory_service_not_enabled")
        # Never truncate a colliding file, even if two installers race.
        with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.link(tmp.name, path)
    if action == "status":
        return True, running, code
    if action in ("stop", "disable"):
        _stop(mac, target, path, action == "disable")
        if action == "disable" and _owned(path, data):
            path.unlink()
            if not mac:
                _control(False, "daemon-reload")
        return action == "stop", False, None
    try:
        if mac and not loaded:
            _control(True, "bootstrap", target.rsplit("/", 1)[0], str(path))
        elif mac and not running:
            _control(True, "kickstart", target)
        elif not mac and action == "enable":
            _control(False, "daemon-reload")
            _control(False, "enable", "--now", target)
        elif not mac and not running:
            _control(False, "start", target)
        # A successful bootstrap alone does not show that Python could open the
        # project. In particular a LaunchAgent can lack access to Documents.
        if not running:
            time.sleep(1)
        _, running, code = _state(mac, target, path)
        if not running:
            hint = (
                "Check project access and macOS Files and Folders permissions."
                if mac
                else "Check the user service journal."
            )
            raise Problem("memory_service_start_failed", last_exit=code, hint=hint)
        return True, True, code
    except Problem:
        if not exists and _owned(path, data):
            _stop(mac, target, path, True)
            if _owned(path, data):
                path.unlink()
        raise


def manage(root, name, action):
    """The CLI checks the pairing before enable/start. Stop never needs a network."""
    memory.check_name(name)
    if action not in ("enable", "start", "status", "stop", "disable"):
        raise Problem("invalid_memory_service_action")
    if sys.platform not in ("darwin", "linux"):
        raise Problem("memory_service_unsupported")
    mac = sys.platform == "darwin"
    root = Path(root).resolve(strict=True)
    label = "org.relay.memory." + content_id([str(root), name])[:24]
    home = Path.home()
    directory = (
        home / "Library/LaunchAgents"
        if mac
        else Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config") / "systemd/user"
    )
    target = f"gui/{os.getuid()}/{label}" if mac else label + ".service"
    path = directory / (label + ".plist" if mac else target)
    data = _definition(root, name, label, mac)
    result = {"name": name, "service": target, "enabled": False, "running": False}
    try:
        if action in ("enable", "start"):
            program = root / SPACE / "relay/local_mcp/pair.py"
            if not program.is_file() or program.resolve() != program:
                raise Problem("memory_service_install_required")
            info = program.stat()
            if info.st_nlink != 1 or info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise Problem("unsafe_memory_service_path")
        if not directory.is_absolute() or directory.resolve() != directory:
            raise Problem("unsafe_memory_service_path")
        if action == "enable":
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not directory.exists():
            if action == "start":
                raise Problem("memory_service_not_enabled")
            return result
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise Problem("unsafe_memory_service_path")
            fcntl.flock(fd, fcntl.LOCK_EX)
            enabled, running, code = _change(mac, target, path, data, action)
        finally:
            os.close(fd)
    except OSError as exc:
        raise Problem("memory_service_storage_error") from exc
    return {**result, "enabled": enabled, "running": running, "last_exit": code}


def diagnostics(result):
    """A registered process need not have reached its first successful poll."""
    if not result.get("running"):
        return {"sync_report": "inactive"}
    observed = (result.get("last_sync") or {}).get("observed")
    # A paired foreground sync can also update this timestamp. It cannot prove
    # the identity of the writer, network reachability or remote delivery.
    if observed is not None:
        age = int(time.time()) - observed
        if age < 0:
            return {"sync_report": "clock_changed"}
        if age <= 90:  # The watcher normally reports at least every 30s.
            return {"sync_report": "recent", "report_age_seconds": age}
        return {
            "sync_report": "stale",
            "report_age_seconds": age,
            "hint": "Check the watcher and connection. A long transfer can delay reports.",
        }
    hint = "No sync report yet. Wait for the first poll, then check project access."
    if sys.platform == "darwin":
        hint += " Check macOS Files and Folders access for both Python and the project."
    return {"sync_report": "unobserved", "hint": hint}


GIT_STARTUP_HINTS = {
    "git_required": "Check that Git is on the watcher's PATH, then retry the paired sync.",
    "git_sync_storage_unavailable": (
        "Check free space and write access to the watcher's temporary directory, then retry."
    ),
}


def sync_advice(result):
    """A recent current report still needs a revision comparison on the peer."""
    if result.get("sync_report") != "recent":
        return "check_watcher"
    report = result.get("last_sync")
    if not isinstance(report, dict):
        return "stop"
    state = report.get("state")
    if state == "current":
        revision = report.get("revision")
        if isinstance(revision, str) and memory.HASH.fullmatch(revision):
            return "compare_revisions"
        return "no_snapshot"
    if state == "conflict":
        return "inspect_conflict"
    if state == "offline":
        return "retry_later"
    return "stop"
