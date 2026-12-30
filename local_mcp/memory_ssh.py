"""Reach one explicit memory folder over a verified SSH connection. No model access."""

import base64
import json
import re
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from local_mcp import memory_folder, remote
from local_mcp.server import KEY, valid
from local_mcp.store import Problem

TIMEOUT = 20
# One base64 packet plus a directory path, or a directory's bounded list of hashes.
REQUEST_LIMIT = 128 * 1024
REPLY_LIMIT = max(REQUEST_LIMIT, memory_folder.MAX_FILES * 68 + 128)
CHANNEL = re.compile("[0-9a-f]{32}")
ERRORS = (
    "folder_unavailable",
    "folder_not_initialized",
    "folder_incomplete",
    "folder_unsafe_directory",
    "folder_unsafe_file",
    "folder_full",
    "folder_too_large",
    "folder_unexpected_file",
    "folder_conflict",
    "folder_invalid_id",
    "invalid_memory",
    "invalid_team_packet",
    "invalid_memory_field",
    "duplicate_json_key",
    "memory_checksum_mismatch",
    "memory_channel_changed",
)


def _require(ok):
    if not ok:
        raise Problem("invalid_memory_transport")


def _decode(raw, limit):
    _require(len(raw) <= limit)
    try:
        value = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise Problem("invalid_memory_transport") from exc
    _require(isinstance(value, list))
    return value


def _directory(value):
    if (
        not isinstance(value, str)
        or not valid(value, {"type": "string", "maxLength": 4096})
        or not Path(value).is_absolute()
        or len(Path(value).parts) < 2
        or any(p in ("..", ".agent-space") for p in Path(value).parts)
    ):
        raise Problem("folder_unsafe_directory")
    return value


def _packet(value):
    _require(isinstance(value, str))
    try:
        data = base64.b64decode(value, validate=True)
    except ValueError as exc:
        raise Problem("invalid_memory_transport") from exc
    _require(len(data) <= memory_folder.LIMIT and data.endswith(b"\n"))
    return data


def _revision(value):
    return isinstance(value, str) and memory_folder.REVISION.fullmatch(value)


def _serve(raw):
    """Execute one fixed folder operation. Only opening a new channel may initialize it."""
    query = _decode(raw, REQUEST_LIMIT)
    _require(len(query) >= 3)
    path, pin, op, *args = query
    opening = op in ("open", "init")
    if opening:
        _require(pin is None and not args)
    else:
        _require(isinstance(pin, str) and CHANNEL.fullmatch(pin))
        _require(isinstance(op, str) and len(args) == {"revisions": 1, "read": 2, "put": 3}.get(op))
        _require(valid(args[0], KEY["task"]) and (len(args) == 1 or _revision(args[1])))
    with memory_folder.open_folder(None, _directory(path), init=op == "init") as box:
        if not opening and pin != box.channel:
            raise Problem("memory_channel_changed")
        if opening:
            value = None
        elif op == "revisions":
            value = sorted(box.revisions(args[0]))
        elif op == "read":
            value = base64.b64encode(box.read(*args)).decode("ascii")
        else:
            value = box.put(args[0], args[1], _packet(args[2]))
        return [box.channel, value]


class _SSH:
    def __init__(self, argv, directory, init):
        self.argv = argv
        self.directory = _directory(directory)
        self.channel = None
        self._call("init" if init else "open")

    def _call(self, op, *args):
        payload = json.dumps([self.directory, self.channel, op, *args], ensure_ascii=False).encode()
        _require(len(payload) <= REQUEST_LIMIT)
        raw = remote._request(self.argv, payload, TIMEOUT, limit=REPLY_LIMIT)
        reply = _decode(raw, REPLY_LIMIT)
        _require(len(reply) == 2)
        channel, value = reply
        if channel == "error" and value in ERRORS:
            raise Problem(value)
        _require(isinstance(channel, str) and CHANNEL.fullmatch(channel))
        if self.channel is None:
            _require(value is None)
            self.channel = channel
        elif self.channel != channel:
            raise Problem("memory_channel_changed")
        return value

    def revisions(self, name):
        ids = self._call("revisions", name)
        _require(
            isinstance(ids, list)
            and len(ids) <= memory_folder.MAX_FILES
            and all(map(_revision, ids))
        )
        _require(len(ids) == len(set(ids)))
        return set(ids)

    def read(self, name, revision):
        return _packet(self._call("read", name, revision))

    def put(self, name, revision, data):
        _require(
            isinstance(data, bytes) and len(data) <= memory_folder.LIMIT and data.endswith(b"\n")
        )
        created = self._call("put", name, revision, base64.b64encode(data).decode("ascii"))
        _require(type(created) is bool)
        return created


@contextmanager
def open_ssh(host, remote_cli, directory, *, init=False, via=None):
    """Use the same host validation and SSH protections as an existing worker."""
    if not isinstance(remote_cli, str) or not remote_cli.endswith("/local_mcp/pair.py"):
        raise Problem("invalid_ssh_options")
    worker = remote_cli.removesuffix("pair.py") + "memory_ssh.py"
    argv = remote._command(SimpleNamespace(host=host, worker=worker, timeout=TIMEOUT))
    if via is not None:
        if (
            not isinstance(via, str)
            or len(via) > 253
            or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", via)
        ):
            raise Problem("invalid_ssh_options")
        # The route can change without changing the key looked up in known_hosts.
        alias = host.rsplit("@", 1)[-1]
        argv[1:1] = [
            "-o",
            "HostName=" + via,
            "-o",
            "HostKeyAlias=" + alias,
            "-o",
            "UpdateHostKeys=no",
            "-o",
            "VerifyHostKeyDNS=no",
            "-o",
            "PermitLocalCommand=no",
        ]
    # Only the vetted absolute path goes through the remote shell. All data uses stdin.
    argv[-1] = "python3 -IB " + worker
    yield _SSH(argv, directory, init)


if __name__ == "__main__":
    try:
        response = _serve(sys.stdin.buffer.read(REQUEST_LIMIT + 1))
    except Problem as exc:
        response = ["error", exc.details["error"]]
    print(json.dumps(response, separators=(",", ":")))
