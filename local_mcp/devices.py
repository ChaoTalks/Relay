"""Project-private names for approved SSH workers. Never invoke a model during pairing."""

import fcntl
import hashlib
import json
import os
import re
import secrets
import shlex
import stat
from contextlib import contextmanager
from types import SimpleNamespace

from local_mcp import remote
from local_mcp.store import SPACE, Problem

REGISTRY = "devices.json"
LIMIT = 256 * 1024
LOCATE = 'import os; print(os.path.expanduser("~/.relay-worker/worker"))'
# Only this fixed program goes through the remote shell. Installer files, trusted
# paths and the timeout are data on stdin. Never unpack a project or a workspace.
SETUP_QWEN4 = r"""
import json, os, subprocess, sys, tempfile
from pathlib import Path

os.umask(0o077)
request = json.load(sys.stdin)
model = Path(request["model"])
entry = Path.home() / ".relay-worker-qwen4" / "worker"
if not (model / "config.json").is_file():
    print("qwen4_model_missing")
elif not (model / "tokenizer-compat").is_dir():
    print("qwen4_tokenizer_missing")
elif not os.access(request["python"], os.X_OK):
    print("qwen4_python_missing")
else:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "examples").mkdir()
        for name in ("install.py", "examples/qwen_worker.py", "examples/warm_worker.py"):
            (base / name).write_bytes(request["files"][name].encode("utf-8"))
        proc = subprocess.run([
            sys.executable, "-IB", str(base / "install.py"), "worker", "--qwen4", "--cache-usage",
            "--model", str(model), "--python", request["python"],
            "--idle-seconds", str(request["idle"]),
        ], capture_output=True, stdin=subprocess.DEVNULL, timeout=25)
        if proc.returncode:
            print("qwen4_setup_failed")
        else:
            changed = json.loads(proc.stdout)["changed"]
            print("created" if changed else "unchanged", entry)
"""
# This program is identical for every device. The executable path travels on stdin.
# Inspect adjacent examples as data. Never import or execute the worker to identify it.
INSPECT = r"""
import hashlib, json, os, re, stat, sys

def require(ok):
    if not ok:
        raise SystemExit(1)

path = sys.stdin.buffer.read(4097)
require(len(path) <= 4096 and re.fullmatch(rb'(?:/[A-Za-z0-9_.-]+)+', path))
parts = path.decode('ascii').split('/')[1:]
require(not set(parts) & {'.', '..'})
uid = os.geteuid()
flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
directory = os.open('/', flags | os.O_DIRECTORY)
for part in parts[:-1]:
    child = os.open(part, flags | os.O_DIRECTORY, dir_fd=directory)
    os.close(directory)
    directory = child
    info = os.fstat(directory)
    require(info.st_uid in (uid, 0))
    require(not info.st_mode & 0o022 or (info.st_uid == 0 and info.st_mode & stat.S_ISVTX))
require(not os.fstat(directory).st_mode & 0o022)

launcher = parts[-1]
manifest = []
for name in dict.fromkeys((launcher, 'warm_worker.py', 'qwen_worker.py')):
    try:
        fd = os.open(name, flags, dir_fd=directory)
    except FileNotFoundError:
        require(name != launcher)
        continue
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        require(info.st_uid in (uid, 0) and not info.st_mode & 0o6022)
        require(0 < info.st_size <= 2**21)
        if name == launcher:
            require(os.access(name, os.X_OK, dir_fd=directory, follow_symlinks=False))
        data = stream.read(2**21 + 1)
        after = os.stat(name, dir_fd=directory, follow_symlinks=False)
        require(os.path.samestat(info, after) and info.st_ctime_ns == after.st_ctime_ns)
        require(len(data) == info.st_size == after.st_size)
        manifest.append([name, info.st_uid, info.st_mode, hashlib.sha256(data).hexdigest()])
os.close(directory)
result = [os.uname().nodename, uid, manifest]
print(hashlib.sha256(json.dumps(result, separators=(',', ':')).encode()).hexdigest())
"""


def add_parser(cmd):
    device = cmd.add_parser("device", help="Name a pre-trusted SSH worker in this project")
    actions = device.add_subparsers(dest="device_action", required=True)
    add = actions.add_parser(
        "add", allow_abbrev=False, help="Pin a worker, optionally test a handoff"
    )
    add.add_argument("name")
    add.add_argument("--host", help="Existing OpenSSH destination. Defaults to NAME.")
    add.add_argument(
        "--worker", help="Absolute path. Defaults to the receiving user's ~/.relay-worker/worker."
    )
    add.add_argument("--timeout", type=int, help="Worker timeout in seconds. Default 460.")
    add.add_argument(
        "--test-handoff",
        action="store_true",
        help="After pairing, send only the built-in 9 + 8 sample once per project and binding",
    )
    actions.add_parser("list", help="List local names without connecting")
    actions.add_parser("check", help="Recheck the configured worker").add_argument("name")
    actions.add_parser("forget", help="Remove just this local name").add_argument("name")


def _name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,47}", value):
        raise Problem("invalid_device_name")
    return value


def check_destination(name, host):
    """Check installer inputs before creating any local files or contacting SSH."""
    _name(name)
    if not remote.valid_host(host):
        raise Problem("invalid_ssh_options")


def _command(record, *, script=INSPECT):
    argv = remote._command(SimpleNamespace(**record))
    return [
        argv[0],
        "-o",
        "UpdateHostKeys=no",
        "-o",
        "VerifyHostKeyDNS=no",
        "-o",
        "PermitLocalCommand=no",
        *argv[1:-1],
        "python3 -I -c " + shlex.quote(script),
    ]


def _settings(opts, before):
    # Re-adding a name must never probe a different host or guess a new path.
    defaults = before or {"host": opts.name, "worker": None, "timeout": 460}
    record = {
        k: defaults[k] if getattr(opts, k) is None else getattr(opts, k)
        for k in ("host", "worker", "timeout")
    }
    if before and any(record[k] != before[k] for k in record):
        raise Problem("device_name_conflict")
    if record["worker"] is None:
        argv = _command({**record, "worker": "/.relay-worker/worker"}, script=LOCATE)
        raw = remote._request(argv, b"", min(20, record["timeout"]))
        if not isinstance(raw, bytes) or not re.fullmatch(
            rb"/(?:[A-Za-z0-9_.-]+/)*\.relay-worker/worker\n", raw
        ):
            raise Problem("invalid_device_response")
        record["worker"] = raw[:-1].decode("ascii")
    return record


def setup_qwen4(root, name, host, model, python, idle, files):
    """Provision only the dedicated adapter. The normal pairing path pins it afterwards."""
    _name(name)
    before = _all(root).get(name)
    suffix = "/.relay-worker-qwen4/worker"
    if before and (before["host"] != host or not before["worker"].endswith(suffix)):
        raise Problem("device_name_conflict")
    if before:
        # A missing or changed pinned receiver requires investigation, never repair it.
        get(root, name)
    argv = _command({"host": host, "worker": suffix, "timeout": 45}, script=SETUP_QWEN4)
    payload = {
        "files": {
            k: files[k].decode("utf-8")
            for k in ("install.py", "examples/qwen_worker.py", "examples/warm_worker.py")
        },
        "model": model,
        "python": python,
        "idle": idle,
    }
    raw = remote._request(argv, json.dumps(payload).encode(), 45)
    if raw in (
        b"qwen4_model_missing\n",
        b"qwen4_tokenizer_missing\n",
        b"qwen4_python_missing\n",
        b"qwen4_setup_failed\n",
    ):
        raise Problem(raw.decode().strip())
    match = re.fullmatch(
        rb"(created|unchanged) (/(?:[A-Za-z0-9_.-]+/)*\.relay-worker-qwen4/worker)\n", raw
    )
    if not match or {b".", b".."} & set(match[2].split(b"/")):
        raise Problem("invalid_device_response")
    return match[2].decode("ascii"), match[1] == b"created"


def _fingerprint(record):
    argv = _command(record)
    raw = remote._request(argv, record["worker"].encode("ascii"), min(20, record["timeout"]))
    if not isinstance(raw, bytes) or not re.fullmatch(rb"[0-9a-f]{64}\n", raw):
        raise Problem("invalid_device_response")
    identity = ["relay-device-v1", record["host"], record["worker"], raw.decode("ascii").strip()]
    return hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()


def _safe_file(fd, public=False):
    info = os.fstat(fd)
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_nlink != 1
        or info.st_mode & (0o022 if public else 0o077)
    ):
        raise Problem("unsafe_device_store")


def _read(fd, name, limit):
    try:
        handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    except FileNotFoundError:
        return None
    with os.fdopen(handle, "rb") as stream:
        _safe_file(handle, public=name == ".gitignore")
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise Problem("unsafe_device_store")
        return data


def _write(fd, name, data):
    if len(data) > LIMIT:
        raise Problem("device_store_full")
    temp = ".device-" + secrets.token_hex(16)
    handle = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(handle)
        if name == ".gitignore":
            # Board may also initialize this directory. Never overwrite an existing rule.
            try:
                os.link(temp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            except FileExistsError:
                pass
        else:
            os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
    finally:
        try:
            os.unlink(temp, dir_fd=fd)
        except FileNotFoundError:
            pass


@contextmanager
def _store(root, *, edit=False):
    """Pin the private directory. Reads never create the workspace or open its database."""
    base = fd = None
    try:
        flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
        base = os.open(root, flags)
        if edit:
            try:
                os.mkdir(SPACE, 0o700, dir_fd=base)
            except FileExistsError:
                pass
        try:
            fd = os.open(SPACE, flags, dir_fd=base)
        except FileNotFoundError:
            if edit:
                raise
            yield None
            return
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise Problem("unsafe_device_store")
        # The directory survives atomic registry replacement and needs no lock-file bootstrap.
        fcntl.flock(fd, fcntl.LOCK_EX if edit else fcntl.LOCK_SH)
        ignore = _read(fd, ".gitignore", 2)
        if edit and ignore is None:
            _write(fd, ".gitignore", b"*\n")
            ignore = _read(fd, ".gitignore", 2)
        if ignore != b"*\n" and (
            edit or ignore is not None or _read(fd, REGISTRY, LIMIT) is not None
        ):
            raise Problem("unsafe_device_store")
        yield fd
    except OSError as exc:
        raise Problem("unsafe_device_store") from exc
    finally:
        for handle in (fd, base):
            if handle is not None:
                os.close(handle)


def _load(fd):
    raw = _read(fd, REGISTRY, LIMIT) if fd is not None else None
    if raw is None:
        return {}
    try:
        payload = json.loads(raw.decode("utf-8"), object_pairs_hook=remote._unique)
        if (
            not isinstance(payload, dict)
            or set(payload) != {"version", "devices"}
            or type(payload["version"]) is not int
            or payload["version"] != 1
            or not isinstance(payload["devices"], dict)
        ):
            raise ValueError
        for name, item in payload["devices"].items():
            _name(name)
            if (
                not isinstance(item, dict)
                or set(item) != {"host", "worker", "timeout", "fingerprint"}
                or not isinstance(item["fingerprint"], str)
                or not re.fullmatch("[0-9a-f]{64}", item["fingerprint"])
            ):
                raise ValueError
            _command(item)
        return payload["devices"]
    except (Problem, ValueError, RecursionError) as exc:
        raise Problem("invalid_device_store") from exc


def _all(root):
    with _store(root) as fd:
        return _load(fd)


def get(root, name, *, verify=True):
    """Return a local binding after an optional check of this one named destination."""
    _name(name)
    record = _all(root).get(name)
    if record is None:
        raise Problem("device_not_found")
    if verify:
        if _fingerprint(record) != record["fingerprint"]:
            raise Problem("device_changed")
        if _all(root).get(name) != record:
            raise Problem("device_binding_changed")
    return record


def run(root, opts):
    action = opts.device_action
    if action == "list":
        return {
            "devices": [
                {"name": k, "timeout": v["timeout"], "fingerprint": v["fingerprint"]}
                for k, v in sorted(_all(root).items())
            ]
        }
    name = _name(opts.name)
    if action == "check":
        return {"name": name, "verified": True, "fingerprint": get(root, name)["fingerprint"]}
    before = _all(root).get(name)
    if action == "add":
        record = _settings(opts, before)
        record["fingerprint"] = _fingerprint(record)
        if before and record != before:
            raise Problem("device_changed")
    elif action == "forget":
        if before is None:
            return {"name": name, "forgotten": False}
    else:
        raise Problem("invalid_device_operation")

    with _store(root, edit=True) as fd:
        records = _load(fd)
        current = records.get(name)
        if action == "add" and current == record:
            return {
                "name": name,
                "created": False,
                "verified": True,
                "fingerprint": record["fingerprint"],
            }
        if current != before:
            raise Problem("device_binding_changed")
        if action == "add":
            records[name] = record
        else:
            del records[name]
        _write(
            fd,
            REGISTRY,
            (json.dumps({"version": 1, "devices": records}, sort_keys=True) + "\n").encode(),
        )
    if action == "forget":
        return {"name": name, "forgotten": True}
    return {"name": name, "created": True, "verified": True, "fingerprint": record["fingerprint"]}
