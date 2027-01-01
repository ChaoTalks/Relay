"""Optional on-demand, idle-expiring Qwen sessions over a private Unix socket."""

import argparse
import fcntl
import hashlib
import json
import os
import signal
import socket
import stat
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

if __package__:
    from .qwen_worker import load_generator, read_offer
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from qwen_worker import load_generator, read_offer


class Session:
    """An ID identifies one approved offer. Distinct offers never share answers."""

    def __init__(self, load, max_requests=32):
        self.load = load
        self.generate = None
        self.limit = max_requests
        self.receipts = {}

    def review(self, item):
        key = item["id"]
        digest = hashlib.sha256(json.dumps(item, sort_keys=True).encode()).digest()
        if key in self.receipts:
            expected, answer = self.receipts[key]
            if expected != digest:
                raise ValueError("Offer changed")
            metrics = dict.fromkeys(
                ("load_ms", "generation_ms", "prompt_tokens", "output_tokens"), 0
            )
            return {
                "id": key,
                "answer": answer,
                "metrics": dict(metrics, replayed=1, engine_reused=1),
            }
        if len(self.receipts) >= self.limit:
            raise ValueError("Session full")
        reused = self.generate is not None
        load_ms = 0
        if not reused:
            start = time.monotonic()
            self.generate = self.load()
            load_ms = round((time.monotonic() - start) * 1000)
        answer, usage = self.generate(item["brief"])
        if not isinstance(answer, str) or not 0 < len(answer.strip()) <= 1800:
            raise ValueError("Invalid review")
        metrics = dict(usage, load_ms=load_ms, engine_reused=int(reused), replayed=0)
        self.receipts[key] = (digest, answer)
        return {"id": key, "answer": answer, "metrics": metrics}


def private_directory(path, *, require_owner_access=False):
    info = path.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
        or (require_owner_access and info.st_mode & 0o700 != 0o700)
    ):
        raise ValueError("Use a dedicated private directory with mode 0700")
    return path.resolve(strict=True)


def address(
    directory,
    model,
    idle,
    *,
    regression_json=False,
    qwen4=False,
    cache_usage=False,
    prefix_cache=False,
):
    # Do not connect a new deployment to a process with a different model or code.
    tag = hashlib.sha256()
    for part in (str(model), str(idle), sys.executable):
        tag.update(part.encode() + b"\0")
    if regression_json:
        tag.update(b"regression-json\0")
    if qwen4:
        tag.update(b"qwen4\0")
    if cache_usage:
        tag.update(b"cache-usage\0")
    if prefix_cache:
        tag.update(b"prefix-cache\0")
    for path in (Path(__file__), Path(__file__).with_name("qwen_worker.py")):
        tag.update(path.read_bytes())
    return directory / (tag.hexdigest()[:16] + ".sock")


def serve(listener, path, load, idle, *, on_event=None):
    """An optional local observer gets bounded counts, never offers, answers or paths."""
    session = Session(load)

    def record(event):
        if on_event is not None:
            # A broken diagnostic sink must not lose a reply or trigger another generation.
            with suppress(Exception):
                on_event({"event": event, "remaining": session.limit - len(session.receipts)})

    reason = "error"
    with listener:
        identity = path.lstat()
        try:
            record("start")
            while len(session.receipts) < session.limit:
                listener.settimeout(idle)
                try:
                    conn, _ = listener.accept()
                except TimeoutError:
                    reason = "idle"
                    return
                with conn:
                    conn.settimeout(10)
                    try:
                        with conn.makefile("rb") as stream:
                            item = read_offer(stream)
                        result = session.review(item)
                        if not result["metrics"]["replayed"]:
                            record("generated")
                        conn.sendall(json.dumps(result).encode() + b"\n")
                    except (ValueError, ConnectionError, TimeoutError):
                        # Keep a completed answer even if the caller disconnected.
                        continue
                    finally:
                        # A forked engine may retain a copy of the first connection.
                        # Signal EOF now instead of waiting for the engine to exit.
                        with suppress(OSError):
                            conn.shutdown(socket.SHUT_WR)
            reason = "limit"
        finally:
            record(reason)
            if path.exists() and os.path.samestat(identity, path.lstat()):
                path.unlink()


def start(
    path, model, idle, *, regression_json=False, qwen4=False, cache_usage=False, prefix_cache=False
):
    # Caller holds the per-directory startup lock. Bind before spawning so the
    # first brief can queue while the child imports the offline model runtime.
    if path.exists():
        st = path.lstat()
        if not stat.S_ISSOCK(st.st_mode) or st.st_uid != os.getuid():
            raise ValueError("Unexpected socket path")
        path.unlink()
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(path))
        listener.listen(4)
        subprocess.Popen(
            [
                sys.executable,
                "-IB",
                str(Path(__file__).resolve()),
                "--model",
                str(model),
                "--state-dir",
                str(path.parent),
                "--idle-seconds",
                str(idle),
                "--listener",
                str(listener.fileno()),
                *(["--regression-json"] if regression_json else []),
                *(["--qwen4"] if qwen4 else []),
                *(["--cache-usage"] if cache_usage else []),
                *(["--prefix-cache"] if prefix_cache else []),
            ],
            pass_fds=(listener.fileno(),),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )


def submit(directory, model, idle, item, **profile):
    path = address(directory, model, idle, **profile)
    lock = os.open(
        directory / "start.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600
    )
    with os.fdopen(lock, "rb") as handle, socket.socket(socket.AF_UNIX) as client:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
            raise ValueError("Unsafe lock")
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            client.settimeout(5)
            try:
                client.connect(str(path))
            except (FileNotFoundError, ConnectionRefusedError):
                start(path, model, idle, **profile)
                client.connect(str(path))
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
        client.settimeout(420)
        client.sendall(json.dumps(item, ensure_ascii=False).encode())
        client.shutdown(socket.SHUT_WR)
        with client.makefile("rb") as stream:
            raw = stream.read(32769)
        if not raw or len(raw) > 32768:
            raise ValueError("No valid response")
        return raw


def echo_version(raw, item):
    def unique_object(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate response key")
        return result

    result = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
    if not isinstance(result, dict) or result.get("id") != item["id"] or "version" in result:
        raise ValueError("Invalid response")
    # Insert into the validated object while preserving all original field bytes.
    start = raw.index(b"{") + 1
    field = json.dumps({"version": item["version"]})[1:-1].encode("ascii")
    return raw[:start] + field + b", " + raw[start:]


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--model", type=Path)
    action.add_argument(
        "--check-state", action="store_true", help="Only check state directory ownership and mode"
    )
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument("--idle-seconds", type=int)
    parser.add_argument(
        "--echo-version", action="store_true", help="Include the offer version in the reply"
    )
    parser.add_argument(
        "--cache-usage", action="store_true", help="Report cached input tokens to upgraded senders"
    )
    parser.add_argument(
        "--prefix-cache", action="store_true", help="Enable vLLM prefix caching for this listener"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--regression-json", action="store_true")
    mode.add_argument("--qwen4", action="store_true", help="Spark FP8 review with tokenizer-compat")
    parser.add_argument("--listener", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.check_state and (
        args.listener is not None
        or args.idle_seconds is not None
        or args.echo_version
        or args.cache_usage
        or args.prefix_cache
        or args.regression_json
        or args.qwen4
    ):
        parser.error("--check-state accepts only --state-dir")
    try:
        directory = private_directory(args.state_dir, require_owner_access=args.check_state)
    except (OSError, ValueError, RuntimeError):
        parser.error("Worker state directory unavailable. Use a private directory with mode 0700.")
    if args.check_state:
        print(json.dumps({"state_directory": "ok"}))
        return
    if args.idle_seconds is None:
        args.idle_seconds = 90
    model = args.model.resolve(strict=True)
    if not model.is_dir() or not 1 <= args.idle_seconds <= 600:
        parser.error("Supply a local model directory and idle timeout of 1–600 seconds")
    profile = {}
    if args.qwen4:
        if not (model / "tokenizer-compat").is_dir():
            parser.error("Qwen4 requires a local tokenizer-compat directory")
        profile["qwen4"] = True
    if args.regression_json:
        profile["regression_json"] = True
    if args.cache_usage:
        profile["cache_usage"] = True
    if args.prefix_cache:
        profile["prefix_cache"] = True
    if args.listener is not None:
        signal.alarm(1800)
        path = address(directory, model, args.idle_seconds, **profile)
        with socket.socket(fileno=args.listener) as listener:
            if listener.getsockname() != str(path):
                raise ValueError("Listener mismatch")

            def load():
                return load_generator(model, **profile)

            serve(listener, path, load, args.idle_seconds)
        return
    item = read_offer(sys.stdin.buffer)
    raw = submit(directory, model, args.idle_seconds, item, **profile)
    if args.echo_version:
        raw = echo_version(raw, item)
    sys.stdout.buffer.write(raw)


if __name__ == "__main__":
    main()
