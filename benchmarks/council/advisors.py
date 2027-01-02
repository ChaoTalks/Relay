"""Explicitly invoked experiment adapters. Each agent gets one side of one rule."""

import io
import json
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from examples.local_edit import consult_schema
from local_mcp import store, team_cases, team_decide, usage
from scripts import check_council


def request(case, task, stage):
    payload = {
        "stage": stage,
        "task": task,
        "peer": next(t for t in case["sides"] if t != task),
        "question": case["question"],
        "options": case["options"],
        "concern": case["sides"][task],
        "events": case["events"],
        "depth": case["depth"],
    }
    guide = {
        "decision": team_decide.GUIDE,
        "cases": team_cases.DRAFT,
        "policy": check_council.GUIDE,
    }
    common = (
        "For this review use only your assigned service's requirement for each option. "
        "Inputs are nonempty sequences of the listed event names, one event per line, "
        "up to depth events. Use only the exact final labels in the requirement. "
        "A and B mean the named options regardless of your preference. "
        "Do not use tools or request files. Never read other tasks.\n"
    )
    text = guide[stage] + common + json.dumps(payload) + "\n"
    schema = consult_schema(text)
    # Some JSON schema backends require an explicit type for constant false.
    schema = json.loads(
        json.dumps(schema).replace('{"const": false}', '{"type":"boolean","enum":[false]}')
    )
    return {"prompt": text, "schema": schema}


def mac(packet, model):
    args = [
        "codex",
        "exec",
        "--ephemeral",
        "--skip-git-repo-check",
        "--json",
        "--sandbox",
        "read-only",
        "--ignore-user-config",
        "--color",
        "never",
        "-m",
        model,
    ]
    for setting in (
        "features.plugins=false",
        "features.apps=false",
        "features.multi_agent=false",
        "features.shell_tool=false",
        'web_search="disabled"',
        'model_reasoning_effort="low"',
    ):
        args.extend(["-c", setting])
    with tempfile.TemporaryDirectory() as empty:
        schema = Path(empty) / "output.json"
        schema.write_text(json.dumps(packet["schema"]))
        call = subprocess.run(
            [*args, "--output-schema", str(schema), "-"],
            input=packet["prompt"].encode(),
            capture_output=True,
            cwd=empty,
            check=False,
            timeout=150,
        )
    try:
        counts = usage.codex_turn(io.BytesIO(call.stdout))
        counts.pop("run_id")
    except (ValueError, store.Problem):
        counts = {}
    messages = []
    for line in call.stdout.splitlines():
        event = json.loads(line)
        if event["type"] == "item.completed":
            item = event["item"]
            if item["type"] == "agent_message":
                messages.append(item["text"])
            elif item["type"] not in ("reasoning", "plan"):
                return dict(counts, error="unexpected_tool")
    if call.returncode or len(messages) != 1:
        log = (call.stdout + call.stderr).lower()
        reason = next(
            (
                tag
                for tag in (
                    "invalid_json_schema",
                    "invalid schema",
                    "unsupported",
                    "401",
                    "quota",
                    "429",
                    "not found",
                    "disconnected",
                )
                if tag.encode() in log
            ),
            "cli_failed",
        )
        return dict(counts, error=reason)
    return dict(counts, text=messages[0])


def receive(proc):
    for line in proc.stdout:
        if line.startswith("REPLY "):
            return json.loads(line[6:])
    raise RuntimeError("Spark worker stopped")


def spark(host, python, model):
    # No installation on the remote host. Send only the pinned worker code and model path.
    source = Path(__file__).with_name("spark.py").read_text()
    command = shlex.join([python, "-IBu", "-c", source, model])
    return subprocess.Popen(
        [
            "ssh",
            "-T",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            "ConnectTimeout=10",
            "--",
            host,
            command,
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )


def qwen(proc, packet):
    proc.stdin.write(json.dumps(packet) + "\n")
    proc.stdin.flush()
    return receive(proc)
