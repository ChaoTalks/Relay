"""Independent CLI checks for the three fixes in the five-session experiment.

Run python3 -IB benchmarks/check_handoffs.py . in a trusted Relay checkout.
The checks use isolated project directories and never invoke a model.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path


def cli(project, *args, payload=b""):
    if not isinstance(payload, bytes):
        payload = json.dumps(payload, ensure_ascii=False).encode()
    return subprocess.run(
        [sys.executable, "-IB", str(program), "--project", str(project), *args],
        check=False,
        cwd=project,
        env={
            "HOME": str(scratch),
            "TMPDIR": str(scratch),
            "XDG_CONFIG_HOME": str(scratch / "config"),
            "PATH": "/usr/bin:/bin",
            "LC_ALL": "en_US.UTF-8",
        },
        input=payload,
        capture_output=True,
        timeout=8,
    )


def output(proc):
    if proc.returncode:
        return None
    try:
        data = json.loads(proc.stdout)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def check(name, ok):
    result["passed" if ok else "failed"].append(name)


def stdio(root):
    lines = {
        "initialize": b'{"jsonrpc":"2.0","id":0,"method":"initialize"}',
        "duplicate-id": b'{"jsonrpc":"2.0","id":1,"id":2,"method":"ping"}',
        "escaped-duplicate-in-arguments": (
            b'{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"work_create",'
            rb'"arguments":{"task":"a","\u0074ask":"b","goal":"review","context":"base","next_step":"check"}}}'
        ),
        "nan": b'{"jsonrpc":"2.0","id":4,"method":"ping","params":{"q":NaN}}',
        "positive-infinity": b'{"jsonrpc":"2.0","id":5,"method":"ping","params":{"q":[Infinity]}}',
        "negative-infinity": b'{"jsonrpc":"2.0","id":6,"method":"ping","params":{"q":-Infinity}}',
        "broken-json": b'{"jsonrpc":',
        "invalid-utf8": b'{"jsonrpc":"2.0","id":7,"method":"ping","params":{"a":"\xff"}}',
        "invalid-request": b"[]",
        "valid-quoted-nan": b'{"jsonrpc":"2.0","id":"NaN","method":"ping"}',
        "next-request": b'{"jsonrpc":"2.0","id":0,"method":"ping"}',
    }
    proc = cli(root, "serve", "--agent", "user", payload=b"\n".join(lines.values()) + b"\n")
    try:
        replies = [json.loads(line) for line in proc.stdout.splitlines()]
    except ValueError:
        replies = []
    check("response-count", proc.returncode == 0 and len(replies) == len(lines))
    mapped = dict(zip(lines, replies))
    for name in lines:
        row = mapped.get(name, {})
        if name == "initialize":
            ok = row.get("id") == 0 and "result" in row
        elif name in ("valid-quoted-nan", "next-request"):
            expected = "NaN" if name == "valid-quoted-nan" else 0
            ok = row.get("id") == expected and row.get("result") == {}
        else:
            code = -32600 if name == "invalid-request" else -32700
            ok = row.get("id", -1) is None and row.get("error", {}).get("code") == code
        check(name, ok and row.get("jsonrpc") == "2.0")
    view = output(cli(root, "status"))
    check("no-work-created", view and view.get("tasks") == [])


def report(root):
    def run(rows, *flags):
        return output(cli(root, "queue", "report", *flags, payload={"items": rows}))

    def rejected(key):
        return {"status": "uncertain", "reason": "invalid_reply", "reply_rejection": key}

    known = [
        rejected(k) for k in ("length", "invalid_text", "sensitive", "path_separator", "length")
    ]
    unknown = [rejected(v) for v in ("do-not-echo", 3, ["length"], {}, None)]
    unknown.append({"reason": "invalid_reply"})
    other = [
        {"reason": "worker_failed", "reply_rejection": "length"},
        {},
        {"reply_rejection": "sensitive"},
    ]
    full = known + unknown + other
    base = run(full)
    check("default-report", base and base.get("count") == len(full) and "rejections" not in base)
    check("empty", (run([], "--rejections") or {}).get("rejections") == {})
    part = run(known, "--rejections")
    check(
        "fixed-labels",
        part
        and part.get("rejections")
        == {
            "length": 2,
            "invalid_text": 1,
            "sensitive": 1,
            "path_separator": 1,
        },
    )
    check("ignore-other-reasons", (run(other, "--rejections") or {}).get("rejections") == {})
    raw = cli(root, "queue", "report", "--rejections", payload={"items": full})
    grouped = output(raw)
    check(
        "unrecognized-and-absent",
        grouped
        and grouped.get("rejections")
        == {
            "length": 2,
            "invalid_text": 1,
            "sensitive": 1,
            "path_separator": 1,
            "unknown": 6,
        },
    )
    check("no-echo", grouped and b"do-not-echo" not in raw.stdout + raw.stderr)
    check(
        "existing-keys-unchanged",
        grouped and {k: v for k, v in grouped.items() if k != "rejections"} == base,
    )
    task = dict(
        rejected("sensitive"),
        task="first",
        dispatched=True,
        metrics={"replayed": 0, "prompt_tokens": 17},
    )
    plan = {
        "dry_run": False,
        "eligible": ["first"],
        "slack_ms": 100,
        "execution": {
            "items": [task],
            "pending_reviews": [],
            "claimed_without_result": [],
            "unclaimed": [],
            "elapsed_ms": 42,
            "reserved_review_ms": 0,
            "over_budget_ms": 0,
            "stop_reason": None,
        },
    }
    flags = ("queue", "report", "--from-plan", "--inference")
    baseline = output(cli(root, *flags, payload=plan))
    combined = output(cli(root, *flags, "--rejections", payload=plan))
    check(
        "inference-and-execution",
        baseline
        and baseline.get("inference", {}).get("fresh") == 1
        and baseline.get("execution", {}).get("elapsed_ms") == 42
        and combined == dict(baseline, rejections={"sensitive": 1}),
    )
    invalid = cli(root, "queue", "report", "--rejections", payload={"items": [{}], "foo": 1})
    check(
        "preserve-report-validation",
        invalid.returncode == 2
        and not invalid.stdout
        and b"invalid_queue_report" in invalid.stderr,
    )
    check("no-workspace", not (root / ".agent-space").exists())


def compact(root):
    def listing(*args):
        return output(cli(root, "memory", "list", *args))

    check("empty", listing("--compact") == {"memories": []})
    records = []
    for name, goal, context in (
        ("zeta", "Ship update", "同步测试"),
        ("alpha", "Review issue", "Update"),
    ):
        brief = {
            "task": name,
            "goal": goal,
            "context": context,
            "next_step": "Review",
            "evidence": "Straße" if name == "alpha" else "Done",
        }
        created = output(cli(root, "create", payload=brief))
        saved = output(cli(root, "memory", "save", name, "--task", name))
        if not created or not saved or not saved.get("revision"):
            raise RuntimeError("could not seed memory case")
        records.append({"name": name, "goal": goal, "revision": saved["revision"]})
    records.sort(key=lambda row: row["name"])
    short = [{"name": row["name"], "revision": row["revision"]} for row in records]
    check("default-before", listing() == {"memories": records})
    check("exact-fields-and-order", listing("--compact") == {"memories": short})
    check("name", listing("--compact", "--search", "ZEt") == {"memories": short[1:]})
    check("goal", listing("--search", "ship", "--compact") == {"memories": short[1:]})
    check("context", listing("--compact", "--search", "同步") == {"memories": short[1:]})
    check(
        "unicode-casefold", listing("--search", "STRASSE", "--compact") == {"memories": short[:1]}
    )
    check("no-match", listing("--compact", "--search", "unmatched") == {"memories": []})
    removed = cli(root, "memory", "list", "--names-only")
    check("retired-flag", removed.returncode == 2 and not removed.stdout)
    check("default-after", listing("--search", "UPDATE") == {"memories": records})


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python3 -IB benchmarks/check_handoffs.py CHECKOUT")
    program = Path(sys.argv[1]).resolve(strict=True) / "local_mcp" / "pair.py"
    if not program.is_file():
        raise SystemExit("invalid checkout")
    results = {}
    with tempfile.TemporaryDirectory(prefix="five-eval-") as parent:
        scratch = Path(parent)
        for evaluate in (stdio, report, compact):
            folder = scratch / evaluate.__name__
            folder.mkdir()
            results[evaluate.__name__] = result = {"passed": [], "failed": []}
            evaluate(folder)
    print(json.dumps(results, separators=(",", ":")))
    sys.exit(int(any(item["failed"] for item in results.values())))
