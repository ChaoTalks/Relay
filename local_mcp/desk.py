"""Optional, one-task desktop UI. No external network, model launches or shell actions."""

import argparse
import hashlib
import json
import os
import secrets
import shlex
import sqlite3
import sys
import unicodedata
import webbrowser
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from local_mcp import connect, exchange, muse
from local_mcp.server import KEY, invoke, valid
from local_mcp.store import Board, Problem

DEMO = {
    "task": "parcel-review",
    "goal": "复核发货清单和费用",
    "to": "peer",
    "constraints": "仅供演示。只计算已备好、重量不超过新上限的包裹。先按优先级从高到低，同级按编号排序。",
    "context": "旧上限为 5 千克，新上限为 4 千克。每行依次为编号、优先级、千克、费用、是否已备好。\n"
    "A  3  4  11  是\nB  5  6  17  是\nC  4  2  13  否\nD  3  3   7  是\nE  2  1   5  是\nF  4  5  19  是",
    "evidence": "Codex 按旧规则得到 F、A、D、E，费用合计 42。新规则仍需复核。",
    "next_step": "请按新规则独立核算，列出可发货的编号、总费用和发生变化的原因。无需实际发货。",
}


def add_parser(cmd):
    desk = cmd.add_parser("desk", help="Open a local, single-task handoff console")
    scope = desk.add_mutually_exclusive_group(required=True)
    scope.add_argument("--task")
    scope.add_argument(
        "--demo", action="store_true", help="Create an isolated sample in Relay-Demo"
    )
    desk.add_argument(
        "--open", action="store_true", help="Open the session URL in your default browser"
    )


def demo(root):
    folder = root / "Relay-Demo"
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink() or not folder.is_dir() or folder.stat().st_uid != os.getuid():
        raise Problem("unsafe_demo_directory")
    with closing(Board(folder, "codex")) as board:
        try:
            invoke(board, "work_create", DEMO)
        except Problem as exc:
            if exc.details["error"] != "already_exists":
                raise
    return folder, DEMO["task"]


def _command(root, *args):
    return shlex.join(
        [
            sys.executable,
            "-IB",
            str(Path(__file__).with_name("pair.py").resolve()),
            "--project",
            str(root),
            *args,
        ]
    )


def _codex_command(root, task):
    args = ("--task=" + task,) if task.startswith("-") else ("--task", task)
    return _command(root, "codex", *args)


def overview(root, task, *, internal=False):
    from local_mcp.pair import preflight

    with closing(Board(root, "desk")) as board, board.db:
        board.db.execute("BEGIN")
        item = board._view(board._get(task), int(board.clock()))
        state = muse.status(board, item, include_digest=True)
        reply_hash = state.pop("reply_hash", None)
        shared = exchange.status(board, task)
        blocked = None
        if shared["status"] != "answered":
            try:
                muse._brief(muse._source(board, task), connector=True)
            except Problem as exc:
                blocked = exc.details["error"]
    result = {
        k: item[k]
        for k in (
            "task",
            "version",
            "actor",
            "state",
            "to",
            "goal",
            "constraints",
            "context",
            "evidence",
            "next_step",
        )
    }
    result.update(state)
    if state["exported"] and not state["reply_ready"] and not state["imported"]:
        result["chat_prompt"] = muse._brief(item).decode()
    result["decision"] = preflight(item)["decision"]
    result["command"] = _codex_command(root, state["imported"] or task)
    result["exchange"] = shared
    result["share_blocked"] = blocked
    if shared["status"] == "answered":
        result["review_command"] = _codex_command(root, shared["review"])
    result["snapshot"] = hashlib.sha256(
        json.dumps([result, item["input_digest"], reply_hash], sort_keys=True).encode()
    ).hexdigest()
    if internal:
        result["reply_hash"] = reply_hash
    return result


def folder_commands(root, task, data):
    """Quote one sender command without probing, creating or watching the supplied path."""
    if data.keys() != {"action", "snapshot", "directory"}:
        raise Problem("invalid_arguments")
    directory = data["directory"]
    if (
        not isinstance(directory, str)
        or len(directory) > 4096
        or not directory.startswith("/")
        or directory.startswith("//")
        or any(unicodedata.category(c) in {"Cc", "Cs", "Zl", "Zp"} for c in directory)
        or any(c in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069" for c in directory)
    ):
        raise Problem("invalid_share_directory")
    path = Path(directory)
    if not path.name or ".." in path.parts or path.is_relative_to(root):
        raise Problem("invalid_share_directory")
    view = overview(root, task)
    if view["snapshot"] != data["snapshot"] or view["exchange"]["status"] == "answered":
        raise Problem("workspace_changed")
    if view["share_blocked"] or view["decision"] != "current":
        raise Problem(view["share_blocked"] or "muse_source_not_ready")
    args = ("folder", "--task=" + task, "--folder", directory)
    return {"send": _command(root, *args), "watch": _command(root, *args, "--watch", "3600")}


def action(root, task, data):
    if not isinstance(data, dict):
        raise Problem("invalid_arguments")
    name = data.get("action")
    if name == "folder-commands":
        return folder_commands(root, task, data)
    if name == "config":
        agent = data.get("agent", "other")
        fmt = data.get("format", "json")
        access = data.get("access", "reader")
        if (
            agent not in ("codex", "claude", "muse", "other")
            or fmt not in ("codex", "json", "stdio")
            or access not in ("reader", "participant")
            or data.keys() - {"action", "agent", "format", "access"}
        ):
            raise Problem("invalid_arguments")
        opts = argparse.Namespace(
            agent=agent, format=fmt, access=access, task=[task], all_tasks=False, smoke=False
        )
        return {"text": connect.run(root, opts)}
    if data.keys() - (
        {"action", "snapshot", "answer"} if name == "paste" else {"action", "snapshot"}
    ):
        raise Problem("invalid_arguments")
    if name == "read":
        return overview(root, task)
    if name in ("import", "export", "paste"):
        displayed = overview(root, task, internal=True)
        if data.get("snapshot") != displayed["snapshot"]:
            raise Problem("workspace_changed")
        if name == "import" and not displayed["reply_hash"]:
            raise Problem("muse_invalid_reply")
        if name == "paste" and (
            not displayed.get("chat_prompt") or not isinstance(data.get("answer"), str)
        ):
            raise Problem("muse_invalid_reply")
        opts = argparse.Namespace(
            task=task,
            muse_action="import" if name == "paste" else name,
            pasted=data.get("answer"),
            expected_version=displayed["version"],
            expected_reply=displayed["reply_hash"],
        )
        result = json.loads(muse.run(root, opts))
        if name == "export":
            view = overview(root, task)
            result.update(folder=view["folder"], prompt=view["prompt"])
        return result
    raise Problem("unknown_action")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, body, mime="application/json"):
        raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
            "img-src data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(raw)

    def permitted(self, suffix):
        return (
            self.headers.get("Host") == self.server.authority
            and self.path == self.server.path + suffix
            and self.headers.get("Origin", "http://" + self.server.authority)
            == "http://" + self.server.authority
        )

    def do_GET(self):
        if not self.permitted(""):
            return self.send(404, {"ok": False})
        return self.send(200, self.server.page, "text/html")

    def do_POST(self):
        if (
            not self.permitted("api")
            or self.headers.get("X-Relay") != "1"
            or self.headers.get_content_type() != "application/json"
            or self.headers.get("Transfer-Encoding")
        ):
            return self.send(403, {"ok": False, "error": "forbidden"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 12288:
                raise ValueError
            data = json.loads(self.rfile.read(size))
            response = action(self.server.root, self.server.task, data)
        except (TypeError, ValueError, RecursionError):
            return self.send(400, {"ok": False, "error": "invalid_arguments"})
        except Problem as exc:
            return self.send(409, {"ok": False, "error": exc.details["error"]})
        except (OSError, sqlite3.Error):
            return self.send(503, {"ok": False, "error": "storage_unavailable"})
        return self.send(200, {"ok": True, "result": response})


def make_server(root, task):
    if not valid(task, KEY["task"]):
        raise Problem("invalid_task")
    overview(root, task)
    page = Path(__file__).with_name("desk.html").read_bytes()
    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http.task = task
    http.root = root
    http.page = page
    http.path = "/" + secrets.token_urlsafe(32) + "/"
    http.authority = f"127.0.0.1:{http.server_port}"
    return http


def run(root, opts):
    if opts.demo:
        root, task = demo(root)
    else:
        task = opts.task
    with make_server(root, task) as http:
        url = "http://" + http.authority + http.path
        print(url, flush=True)
        print("本机单任务页面已启动。请勿分享地址。按 Ctrl+C 退出。", flush=True)
        if opts.open:
            webbrowser.open(url)
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass
