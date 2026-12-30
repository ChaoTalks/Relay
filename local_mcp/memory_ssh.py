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

from local_mcp import memory, memory_folder, remote, team_packet
from local_mcp.server import KEY, valid
from local_mcp.store import Problem

TIMEOUT = 20
# One base64 packet plus a directory path, or a directory's bounded list of hashes.
REQUEST_LIMIT = 128 * 1024
REPLY_LIMIT = max(REQUEST_LIMIT, memory_folder.MAX_FILES * 68 + 128)
# Reuse the existing frame ceilings. Extra packets can still use individual reads.
BATCH_SIZE = 8
BATCH_BYTES = 80 * 1024
MAX_KNOWN = 1536  # Leaves room for the Unicode path and envelope under REQUEST_LIMIT.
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


def _revisions(ids):
    _require(isinstance(ids, list) and len(ids) <= memory_folder.MAX_FILES)
    _require(all(map(_revision, ids)) and len(ids) == len(set(ids)))
    return set(ids)


def _pull(box, name, known):
    """List all revisions and prefetch a bounded prefix of the missing ones."""
    if known == "index":
        # Keep negotiating the peer format even when the local hints would overflow.
        return [sorted(box.revisions(name)), []]
    _require(isinstance(known, list) and len(known) <= MAX_KNOWN)
    skip = _revisions(known)
    ids = sorted(box.revisions(name))
    space = REPLY_LIMIT - 128 - 68 * len(ids)
    remaining = BATCH_BYTES
    packets = []
    for revision in ids:
        if revision in skip:
            continue
        if len(packets) >= BATCH_SIZE or space <= 4:
            break
        raw = box.read(name, revision)
        remaining -= len(raw)
        data = base64.b64encode(raw).decode("ascii")
        space -= len(data) + 4
        if space < 0 or remaining < 0:
            break
        packets.append(data)
    return [ids, packets]


def _publish(box, name, entries):
    """Validate the full batch first. Retrying a partial write is idempotent."""
    _require(isinstance(entries, list) and 0 < len(entries) <= BATCH_SIZE)
    packets = {}
    for pair in entries:
        _require(isinstance(pair, list) and len(pair) == 2)
        revision, encoded = pair
        _require(_revision(revision) and revision not in packets)
        data = _packet(encoded)
        packet = team_packet.validate(name, memory._decode(data))
        if packet["revision"] != revision:
            raise Problem("memory_checksum_mismatch")
        packets[revision] = data
    _require(sum(map(len, packets.values())) <= BATCH_BYTES)
    return sum(box.put(name, rev, data) for rev, data in packets.items())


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
        arity = {"revisions": 1, "read": 2, "put": 3, "pull": 2, "put_many": 2}
        _require(isinstance(op, str) and len(args) == arity.get(op))
        _require(valid(args[0], KEY["task"]))
        if op in ("pull", "put_many"):
            _require(team_packet.STREAM.fullmatch(args[0]))
        elif op != "revisions":
            _require(_revision(args[1]))
    with memory_folder.open_folder(None, _directory(path), init=op == "init") as box:
        if not opening and pin != box.channel:
            raise Problem("memory_channel_changed")
        if opening:
            value = None
        elif op == "pull":
            value = _pull(box, *args)
        elif op == "put_many":
            value = _publish(box, *args)
        elif op == "revisions":
            value = sorted(box.revisions(args[0]))
        elif op == "read":
            value = base64.b64encode(box.read(*args)).decode("ascii")
        else:
            value = box.put(args[0], args[1], _packet(args[2]))
        return [box.channel, value]


class _SSH:
    _legacy = False
    batch = False
    batch_size = BATCH_SIZE
    batch_bytes = BATCH_BYTES

    def __init__(self, argv, directory, init, team_pin=None):
        self.argv = argv
        self.directory = _directory(directory)
        self.channel = team_pin
        if team_pin is None:
            self._call("init" if init else "open")
        else:
            # The first pull checks the saved pin on the server before returning any bytes.
            _require(not init and isinstance(team_pin, str) and CHANNEL.fullmatch(team_pin))

    def _call(self, op, *args):
        payload = json.dumps([self.directory, self.channel, op, *args], ensure_ascii=False).encode()
        _require(len(payload) <= REQUEST_LIMIT)
        raw = remote._request(self.argv, payload, TIMEOUT, limit=REPLY_LIMIT)
        reply = _decode(raw, REPLY_LIMIT)
        _require(len(reply) == 2)
        channel, value = reply
        if channel == "error" and op == "pull" and value == "invalid_memory_transport":
            # Previous peers reject unknown operations. Only retry the read-only probe.
            return NotImplemented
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
        return _revisions(self._call("revisions", name))

    def pull(self, name, known):
        """Check the pin, negotiate batching and return an optional read-ahead cache."""
        self.batch = False
        hints = sorted(known) if len(known) <= MAX_KNOWN else "index"
        result = self._call("pull", name, hints)
        self._legacy = result is NotImplemented
        if self._legacy:
            return self.revisions(name), {}
        _require(isinstance(result, list) and len(result) == 2)
        ids = _revisions(result[0])
        missing = sorted(ids - known)
        frames = result[1]
        _require(isinstance(frames, list) and len(frames) <= min(BATCH_SIZE, len(missing)))
        prefetched = {missing[i]: _packet(frame) for i, frame in enumerate(frames)}
        _require(sum(map(len, prefetched.values())) <= BATCH_BYTES)
        self.batch = True
        return ids, prefetched

    def put_many(self, name, pairs):
        _require(self.batch and 0 < len(pairs) <= BATCH_SIZE)
        _require(sum(len(data) for _, data in pairs) <= BATCH_BYTES)
        entries = [[rev, base64.b64encode(data).decode("ascii")] for rev, data in pairs]
        created = self._call("put_many", name, entries)
        _require(type(created) is int and 0 <= created <= len(entries))
        return created

    def read(self, name, revision):
        return _packet(self._call("read", name, revision))

    def put(self, name, revision, data):
        _require(
            isinstance(data, bytes) and len(data) <= memory_folder.LIMIT and data.endswith(b"\n")
        )
        if self._legacy and team_packet.STREAM.fullmatch(name):
            # Storing an unreadable packet would block the old peer's entire room.
            packet = memory._decode(data)
            if isinstance(packet, dict) and "interface" in packet:
                raise Problem("team_peer_upgrade_required")
        created = self._call("put", name, revision, base64.b64encode(data).decode("ascii"))
        _require(type(created) is bool)
        return created


@contextmanager
def open_ssh(host, remote_cli, directory, *, init=False, via=None, team_pin=None):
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
    yield _SSH(argv, directory, init, team_pin)


if __name__ == "__main__":
    try:
        response = _serve(sys.stdin.buffer.read(REQUEST_LIMIT + 1))
    except Problem as exc:
        response = ["error", exc.details["error"]]
    print(json.dumps(response, separators=(",", ":")))
