"""One opt-in exchange over a dedicated directory. The transport never starts an agent."""

import fcntl
import hashlib
import json
import math
import os
import re
import stat
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from local_mcp import exchange, muse
from local_mcp.server import KEY, valid
from local_mcp.store import Problem

MARKER = "relay-mailbox-v1.txt"
STAMP = b"Relay mailbox v1\n"
ID = re.compile(r"[a-f0-9]{32}")
MESSAGE = re.compile(r"([a-f0-9]{32})\.(brief|reply)\.json")
MAX_BRIEF = 65536
MAX_REPLY = 16384
MAX_FILES = 2048
_NO_EXPECTED_BRIEF = object()
_REVIEW_INVISIBLE = str.maketrans("", "", "\u200b\u200c\u200d\u2060\ufeff")


def add_parser(cmd):
    parser = cmd.add_parser(
        "folder", help="Exchange one review via a dedicated local or synced folder"
    )
    parser.add_argument("--folder", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--task", help="Publish one task version and collect its response")
    mode.add_argument("--pending", action="store_true", help="List unanswered exchange IDs")
    mode.add_argument("--read", metavar="ID", help="Read a single exchange by ID")
    mode.add_argument("--reply", metavar="ID", help="Send a plain-text answer from standard input")
    parser.add_argument(
        "--mark-review", action="store_true", help="Add [AI review] once to a plain --reply"
    )
    parser.add_argument(
        "--brief-bytes", action="store_true", help="Include the UTF-8 brief length with --task"
    )
    parser.add_argument(
        "--text-sha256", action="store_true", help="Include the UTF-8 brief SHA-256 with --task"
    )
    parser.add_argument(
        "--watch",
        type=float,
        default=0,
        metavar="SECONDS",
        help="Wait for the same task version for up to 86400 seconds",
    )


def _check_id(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise Problem("folder_invalid_id")


def _check_file(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
        raise Problem("folder_unsafe_file")
    if getattr(info, "st_flags", 0) & getattr(stat, "SF_DATALESS", 0):
        raise Problem("folder_incomplete")


def _read(fd, filename, limit):
    """The newline is the final frame byte. Never parse a prefix of a partial delivery."""
    before = os.stat(filename, dir_fd=fd, follow_symlinks=False)
    _check_file(before)
    if before.st_size > limit:
        raise Problem("folder_too_large")
    raw_fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    with os.fdopen(raw_fd, "rb") as stream:
        _check_file(os.fstat(raw_fd))
        data = stream.read(limit + 1)
        after = os.stat(filename, dir_fd=fd, follow_symlinks=False)
        _check_file(after)
        if (
            not os.path.samestat(before, after)
            or before.st_mtime_ns != after.st_mtime_ns
            or before.st_size != len(data)
            or after.st_size != len(data)
            or not data.endswith(b"\n")
        ):
            raise Problem("folder_incomplete")
        return data


def _publish(fd, filename, data):
    # Coordinate local publishers without adding a lockfile to the synced directory.
    # A provider on another machine can still deliver extra files between scans.
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        names = _names(fd)
        if filename not in names and len(names) >= MAX_FILES:
            raise Problem("folder_full")
        return _write_once(fd, filename, data)
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)


def _write_once(fd, filename, data):
    """Only the winner of O_EXCL may write. A crash leaves an invalid frame, never a replacement."""
    try:
        raw_fd = os.open(
            filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd
        )
    except FileExistsError:
        created = False
    else:
        created = True
        with os.fdopen(raw_fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(raw_fd)
    if _read(fd, filename, len(data) if filename == MARKER else MAX_BRIEF) != data:
        raise Problem("folder_conflict")
    return created


def _names(fd):
    names = set()
    with os.scandir(fd) as entries:
        for entry in entries:
            name = entry.name
            if name == ".DS_Store":
                continue
            if name != MARKER and not MESSAGE.fullmatch(name):
                raise Problem("folder_unexpected_file")
            names.add(name)
            if len(names) > MAX_FILES:
                raise Problem("folder_full")
    return names


@contextmanager
def _box(directory, *, sender=None):
    """Pin every path component. Only a sender can initialize a new, empty mailbox."""
    path = Path(directory).absolute()
    if ".." in path.parts or len(path.parts) < 2:
        raise Problem("folder_unsafe_directory")
    # macOS provides these two aliases even for a freshly created mktemp directory.
    if sys.platform == "darwin" and path.parts[1] in ("tmp", "var"):
        path = Path("/private", *path.parts[1:])
    fd = None
    try:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
        fd = os.open(path.anchor, flags)
        for index, name in enumerate(path.parts[1:], start=1):
            if sender is not None and os.path.samestat(os.fstat(fd), sender.stat()):
                raise Problem("folder_inside_project")
            if sender is not None and index == len(path.parts) - 1:
                try:
                    os.mkdir(name, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(name, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        info = os.fstat(fd)
        if sender is not None and os.path.samestat(info, sender.stat()):
            raise Problem("folder_inside_project")
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise Problem("folder_unsafe_directory")
        names = _names(fd)
        if not names and sender is not None:
            _publish(fd, MARKER, STAMP)
        elif MARKER not in names or _read(fd, MARKER, len(STAMP)) != STAMP:
            raise Problem("folder_not_initialized")
        yield fd
    except OSError as exc:
        raise Problem("folder_unavailable") from exc
    finally:
        if fd is not None:
            os.close(fd)


def _encode(item):
    return (
        json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()


def _decode(raw, keys, key, *, optional=()):
    try:
        item = json.loads(raw.decode("utf-8"))
        if (
            isinstance(item, dict)
            and keys <= item.keys() <= keys.union(optional)
            and item["id"] == key
            and raw == _encode(item)
        ):
            return item
    except (ValueError, UnicodeError, RecursionError):
        pass
    raise Problem("folder_invalid_packet")


def _brief(fd, key):
    _check_id(key)
    item = _decode(
        _read(fd, key + ".brief.json", MAX_BRIEF),
        {"brief", "version", "id"},
        key,
        optional=("brief_bytes", "text_sha256"),
    )
    if (
        type(item["version"]) is not int
        or item["version"] < 1
        or not valid(item["brief"], {"type": "string", "maxLength": MAX_BRIEF})
        or (
            "brief_bytes" in item
            and (
                type(item["brief_bytes"]) is not int
                or item["brief_bytes"] != len(item["brief"].encode("utf-8"))
            )
        )
        or (
            "text_sha256" in item
            and item["text_sha256"] != hashlib.sha256(item["brief"].encode("utf-8")).hexdigest()
        )
    ):
        raise Problem("folder_invalid_packet")
    return item


def get_brief(directory, exchange_id):
    with _box(directory) as fd:
        return _brief(fd, exchange_id)


def pending(directory, *, selected=None):
    """Check all filenames for conflicts, but only open briefs in the requested scope."""
    if selected is not None:
        _check_id(selected)
    with _box(directory) as fd:
        names = _names(fd)
        candidates = (
            [selected]
            if selected is not None
            else sorted(name[:32] for name in names if name.endswith(".brief.json"))
        )
        result = []
        for key in candidates:
            if key + ".brief.json" not in names or key + ".reply.json" in names:
                continue
            try:
                _brief(fd, key)
            except (FileNotFoundError, Problem):
                continue
            result.append(key)
        return result


def _validate_answer(answer):
    if not valid(answer, {"type": "string", "maxLength": 1800}) or muse.SENSITIVE.search(answer):
        raise Problem("folder_invalid_answer")


def _reply_frame(brief, answer):
    _validate_answer(answer)
    return {
        "id": brief["id"],
        "answer": answer,
        "brief_sha256": hashlib.sha256(_encode(brief)).hexdigest(),
    }


def _send_reply(fd, exchange_id, answer, *, expected_brief=_NO_EXPECTED_BRIEF):
    """Check and publish through the caller's already verified mailbox descriptor."""
    brief = _brief(fd, exchange_id)
    if expected_brief is not _NO_EXPECTED_BRIEF and brief != expected_brief:
        raise Problem("folder_conflict")
    frame = _reply_frame(brief, answer)
    filename = exchange_id + ".reply.json"
    # A retry of the exact pre-upgrade frame must not replace it or conflict.
    if "\r" in answer:
        try:
            if _read(fd, filename, MAX_REPLY) == _encode(frame):
                return {"id": exchange_id, "created": False}
        except FileNotFoundError:
            pass
    frame["answer"] = answer.replace("\r\n", "\n").replace("\r", "\n")
    packet = _encode(frame)
    created = _publish(fd, filename, packet)
    return {"id": exchange_id, "created": created}


def send_reply(directory, exchange_id, answer, *, expected_brief=None):
    with _box(directory) as fd:
        return _send_reply(
            fd,
            exchange_id,
            answer,
            expected_brief=_NO_EXPECTED_BRIEF if expected_brief is None else expected_brief,
        )


def _collect(fd, brief):
    key = brief["id"]
    if _brief(fd, key) != brief:
        raise Problem("folder_conflict")
    try:
        data = _read(fd, key + ".reply.json", MAX_REPLY)
    except FileNotFoundError:
        return None
    packet = _decode(data, {"id", "answer", "brief_sha256"}, key)
    if packet != _reply_frame(brief, packet["answer"]):
        raise Problem("folder_conflict")
    return packet["answer"]


def run(root, opts):
    """Return a JSON-compatible value. Polling never reissues a changed task."""
    if (
        not math.isfinite(opts.watch)
        or not 0 <= opts.watch <= 86400
        or (opts.watch and not opts.task)
    ):
        raise Problem("folder_invalid_watch")
    brief_bytes = getattr(opts, "brief_bytes", False)
    if brief_bytes and opts.task is None:
        raise Problem("folder_invalid_brief_bytes")
    text_sha256 = getattr(opts, "text_sha256", False)
    if text_sha256 and opts.task is None:
        raise Problem("folder_invalid_text_sha256")
    mark_review = getattr(opts, "mark_review", False)
    if mark_review and opts.reply is None:
        raise Problem("folder_invalid_mark_review")
    if opts.pending:
        return {"pending": pending(opts.folder)}
    if opts.read is not None:
        return get_brief(opts.folder, opts.read)
    if opts.reply is not None:
        text = sys.stdin.read(1802)
        if len(text) > 1801:
            raise Problem("folder_invalid_answer")
        answer = text.removesuffix("\n")
        if mark_review:
            _validate_answer(answer)
            answer = answer.removeprefix("\ufeff")
            label = "[AI review]"
            prefix = label + " "
            while answer.startswith(prefix):
                answer = answer[len(prefix) :]
            visible_body = answer.translate(_REVIEW_INVISIBLE).strip()
            if not visible_body or visible_body == label:
                raise Problem("folder_invalid_answer")
            answer = prefix + answer
        return send_reply(opts.folder, opts.reply, answer)
    if not valid(opts.task, KEY["task"]):
        raise Problem("invalid_task")
    with _box(opts.folder, sender=root) as fd:
        issued = exchange.issue(root, opts.task)
        brief = exchange.wire(issued, brief_bytes=brief_bytes, text_sha256=text_sha256)
        key = brief["id"]
        _check_id(key)
        raw = _encode(brief)
        if len(raw) > MAX_BRIEF:
            raise Problem("folder_too_large")
        signature = {"id": key, "version": brief["version"]}
        filename = key + ".brief.json"
        if issued["status"] == "answered" and filename not in _names(fd):
            return {**signature, "status": "answered", "created": False}
        _publish(fd, filename, raw)
        deadline = time.monotonic() + opts.watch
        while True:
            state = exchange.read(root, opts.task, key)
            if exchange.wire(state, brief_bytes=brief_bytes, text_sha256=text_sha256) != brief:
                raise Problem("folder_source_changed")
            try:
                _names(fd)
                answer = _collect(fd, brief)
            except Problem as exc:
                if exc.details["error"] != "folder_incomplete" or not opts.watch:
                    raise
                answer = None
            if answer is not None:
                result = exchange.reply(root, opts.task, key, answer)
                return {**signature, "status": "answered", **result}
            if state["status"] == "answered":
                return {**signature, "status": "answered", "created": False}
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return {**signature, "status": "timeout" if opts.watch else "open"}
            time.sleep(min(remaining, 0.5))
