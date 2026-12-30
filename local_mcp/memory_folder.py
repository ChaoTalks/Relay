"""One pinned directory of immutable memory packets. No board, merge or model access."""

import fcntl
import hashlib
import os
import re
import secrets
import sys
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from local_mcp import folder, memory
from local_mcp.store import Problem

MARKER = "relay-memory-sync-v1.txt"
MAX_FILES = 2048
LIMIT = 64 * 1024
REVISION = re.compile("[0-9a-f]{64}")
PACKET = re.compile(r"([0-9a-f]{64})\.([0-9a-f]{64})\.json")
# Allow only Relay, rsync and Syncthing staging names for known file types.
DESTINATION = rf"(?:{re.escape(MARKER)}|{PACKET.pattern})"
TEMP = re.compile(
    rf"\.relay-memory-[0-9a-f]{{32}}\.tmp"
    rf"|\.{DESTINATION}\.[a-zA-Z0-9]{{6}}"
    rf"|\.syncthing\.{DESTINATION}\.tmp"
)


@contextmanager
def _lock(fd, mode):
    # This only serializes publishers/readers on the same machine, never the cloud provider.
    try:
        fcntl.flock(fd, mode)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError as exc:
        raise Problem("folder_unavailable") from exc


def _names(fd):
    names = {}
    with os.scandir(fd) as entries:
        for count, entry in enumerate(entries, 1):
            if count > MAX_FILES + 32:  # Bound even an all-staging directory.
                raise Problem("folder_full")
            name = entry.name
            info = entry.stat(follow_symlinks=False)
            folder._check_file(info)
            if name == ".DS_Store" or TEMP.fullmatch(name):
                continue
            if name != MARKER and not PACKET.fullmatch(name):
                raise Problem("folder_unexpected_file")
            names[name] = info
            if len(names) > MAX_FILES:
                raise Problem("folder_full")
    return names


def _publish(fd, filename, data):
    """Link the finished bytes into place without ever replacing a concurrent writer."""
    temp = ".relay-memory-" + secrets.token_hex(16) + ".tmp"
    handle = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(handle)
        try:
            os.link(temp, filename, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        except FileExistsError:
            return False
        return True
    finally:
        os.unlink(temp, dir_fd=fd)


def _channel(fd):
    value = folder._read(fd, MARKER, 33)
    if not re.fullmatch(rb"[0-9a-f]{32}\n", value):
        raise Problem("folder_not_initialized")
    return value[:-1].decode("ascii")


def _name_hash(name):
    return hashlib.sha256(name.encode()).hexdigest()


def _filename(name, revision):
    if not isinstance(revision, str) or not REVISION.fullmatch(revision):
        raise Problem("folder_invalid_id")
    return f"{_name_hash(name)}.{revision}.json"


def _stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@lru_cache(maxsize=MAX_FILES)
def _verify(fd, name, revision, stamp):
    """Remember only successful checks of unchanged files, never packet contents."""
    path = _filename(name, revision)
    data = folder._read(fd, path, LIMIT)
    if _stamp(os.stat(path, dir_fd=fd, follow_symlinks=False)) != stamp:
        raise Problem("folder_incomplete")
    packet = memory._decode(data)
    if isinstance(packet, dict) and packet.get("format") == "relay-team-v1":
        from local_mcp.team_packet import validate

        validate(name, packet)
    else:
        memory._validate(name, packet)
    if packet["revision"] != revision:
        raise Problem("memory_checksum_mismatch")


class _Folder:
    def __init__(self, fd, channel):
        self._fd = fd
        self.channel = channel

    def _check_channel(self):
        if _channel(self._fd) != self.channel:
            raise Problem("folder_conflict")

    def revisions(self, name):
        key = _name_hash(name)
        with _lock(self._fd, fcntl.LOCK_SH):
            self._check_channel()
            revisions = set()
            for path, info in _names(self._fd).items():
                match = PACKET.fullmatch(path)
                if match and match[1] == key:
                    # Peers skip downloading known revisions. Validate those here too.
                    _verify(self._fd, name, match[2], _stamp(info))
                    revisions.add(match[2])
            return revisions

    def read(self, name, revision):
        with _lock(self._fd, fcntl.LOCK_SH):
            self._check_channel()
            return folder._read(self._fd, _filename(name, revision), LIMIT)

    def put(self, name, revision, data):
        path = _filename(name, revision)
        if not isinstance(data, bytes) or not data.endswith(b"\n"):
            raise Problem("folder_incomplete")
        if len(data) > LIMIT:
            raise Problem("folder_too_large")
        with _lock(self._fd, fcntl.LOCK_EX):
            self._check_channel()
            names = _names(self._fd)
            if path not in names and len(names) >= MAX_FILES:
                raise Problem("folder_full")
            created = path not in names and _publish(self._fd, path, data)
            if folder._read(self._fd, path, LIMIT) != data:
                raise Problem("folder_conflict")
            return created


@contextmanager
def open_folder(root, directory, *, init=False):
    """Walk without following links. Only explicit initialization may create a room."""
    path = Path(directory).absolute()
    if ".." in path.parts or len(path.parts) < 2 or ".agent-space" in path.parts:
        raise Problem("folder_unsafe_directory")
    if sys.platform == "darwin" and path.parts[1] in ("tmp", "var"):
        path = Path("/private", *path.parts[1:])
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    fd = None
    try:
        project = Path(root).stat() if root is not None else None
        fd = os.open(path.anchor, flags)
        for index, part in enumerate(path.parts[1:], start=1):
            if project and os.path.samestat(os.fstat(fd), project):
                raise Problem("folder_inside_project")
            if init and index == len(path.parts) - 1:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        if project and os.path.samestat(info, project):
            raise Problem("folder_inside_project")
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise Problem("folder_unsafe_directory")
        with _lock(fd, fcntl.LOCK_EX if init else fcntl.LOCK_SH):
            names = _names(fd)
            if init and not names:
                _publish(fd, MARKER, secrets.token_hex(16).encode() + b"\n")
            elif MARKER not in names:
                raise Problem("folder_not_initialized")
            channel = _channel(fd)
        yield _Folder(fd, channel)
    except OSError as exc:
        raise Problem("folder_unavailable") from exc
    finally:
        if fd is not None:
            os.close(fd)
