"""Generate one explicit stdio connection. A task filter limits visibility."""

import argparse
import json
import shlex
import subprocess
import sys

from local_mcp.server import KEY, PROTOCOLS, READ_ONLY, SPECS, TO, valid


def _label(value, spec):
    if not valid(value, spec):
        raise argparse.ArgumentTypeError("Expected a short label using letters, digits, - or _")
    return value


def agent_label(value):
    return _label(value, TO["to"])


def add_parser(cmd):
    client = cmd.add_parser(
        "connect",
        allow_abbrev=False,
        help="Print a local MCP connection without editing client settings",
        description="Choose the tasks this client can see. Agent labels do not authenticate users.",
    )
    client.add_argument("--agent", required=True, type=agent_label)
    client.add_argument("--format", choices=("json", "codex", "stdio"), default="json")
    client.add_argument("--access", choices=("reader", "participant"), default="reader")
    scope = client.add_mutually_exclusive_group(required=True)
    scope.add_argument(
        "--task",
        action="append",
        type=lambda s: _label(s, KEY["task"]),
        help="Allow a task ID. Repeat for multiple IDs",
    )
    scope.add_argument("--all-tasks", action="store_true", help="Include current and future tasks")
    client.add_argument(
        "--smoke",
        action="store_true",
        help="Check the local stdio connection, then print its configuration",
    )


def _smoke(cfg, opts):
    messages = [
        {
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": PROTOCOLS[0],
                "capabilities": {},
                "clientInfo": {"name": "local-space-check", "version": "1"},
            },
        },
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/list"},
        {"id": 3, "method": "tools/call", "params": {"name": "workspace_brief", "arguments": {}}},
    ]
    wire = "".join(json.dumps({"jsonrpc": "2.0", **msg}) + "\n" for msg in messages)
    try:
        proc = subprocess.run(
            [cfg["command"], *cfg["args"]],
            input=wire,
            capture_output=True,
            encoding="utf-8",
            check=True,
            timeout=12,
        )
        rows = [json.loads(line) for line in proc.stdout.splitlines()]
        request_ids = [msg["id"] for msg in messages if "id" in msg]
        if len(rows) != len(request_ids) or any(
            not isinstance(row, dict) or type(row.get("id")) is not int or row["id"] != request_id
            for row, request_id in zip(rows, request_ids)
        ):
            raise ValueError
        init, listing, response = [row["result"] for row in rows]
        names = sorted(tool["name"] for tool in listing["tools"])
        allowed = sorted(READ_ONLY if opts.access == "reader" else SPECS)
        brief = json.loads(response["content"][0]["text"])
        if (
            init["serverInfo"]["name"] != "local_space"
            or init["protocolVersion"] != PROTOCOLS[0]
            or names != allowed
            or response["isError"]
            or brief["agent"] != opts.agent
            or not isinstance(brief["tasks"], list)
            or (opts.task and any(t["task"] not in opts.task for t in brief["tasks"]))
        ):
            raise ValueError
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError):
        # Server output may contain task summaries, paths or private diagnostics.
        raise SystemExit(
            "Local MCP check failed. Check project access, task scope and server version."
        ) from None
    status = {
        "ok": True,
        "agent": opts.agent,
        "access": opts.access,
        "protocol": PROTOCOLS[0],
        "tools": names,
    }
    print(json.dumps(status), file=sys.stderr)


def run(root, opts):
    from local_mcp.pair import config

    if not root.is_dir():
        raise SystemExit("Expected a project directory")
    cfg = config(root.resolve(strict=True), opts.agent)
    args = cfg["args"]
    if opts.agent.startswith("-"):
        args[-2:] = ["--agent=" + opts.agent]
    args.extend(["--access", opts.access])
    if opts.all_tasks:
        args.append("--all-tasks")
    else:
        tasks = dict.fromkeys(opts.task)
        if len(tasks) > 128:
            raise SystemExit("Choose at most 128 task IDs")
        for task in tasks:
            args.extend(["--task=" + task] if task.startswith("-") else ["--task", task])
    if opts.smoke:
        _smoke(cfg, opts)
    if opts.format == "stdio":
        return shlex.join([cfg["command"], *args])
    if opts.format == "codex":
        lines = ["[mcp_servers.local_space]"]
        for key, value in cfg.items():
            lines.append(
                key + " = " + json.dumps(value, ensure_ascii=False).replace("\x7f", r"\u007f")
            )
        return "\n".join(lines)
    return json.dumps({"mcpServers": {"local_space": cfg}}, indent=2, ensure_ascii=False)
