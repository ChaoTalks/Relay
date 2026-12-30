"""Time a single real SSH team sync, including CLI startup, for two trusted Relay trees.

On each host extract the two --source archives into base/Relay and new/Relay under
a private directory. Use a verified SSH destination with a pinned host key. Run
python3 -IB measure_team_sync.py --host USER@HOST --local /local/root \
    --remote /remote/root --rounds 3 --out timings.csv
Each run creates fresh private workspaces on both hosts. Task updates, pairing,
remote folder syncs and convergence checks take place outside the timed interval.
There is no model, user workspace, persistent service or concurrent writer.
"""

import argparse
import csv
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

TASKS = {side: {f"{side}{i}" for i in range(3)} for side in ("client", "server")}
PHASES = {"idle": (0, 0), "upload": (3, 0), "download": (0, 3), "both": (3, 3)}


def require(ok, why):
    if not ok:
        raise RuntimeError(why)


def poll(root, trial, side, operation, host, remote):
    """Run in a separate Python process so imports never cross source versions."""
    os.umask(0o077)
    source = Path(root) / "Relay"
    sys.path.insert(0, str(source))
    from local_mcp.server import invoke
    from local_mcp.store import Board

    project = Path(root) / trial / "project"
    files = sorted((source / "local_mcp").glob("*.py"))
    require(files, "missing Relay runtime")
    code = hashlib.sha256()
    for file in files:
        code.update(file.name.encode() + b"\0" + file.read_bytes() + b"\0")

    def cli(*args):
        cmd = [sys.executable, "-IB", source / "local_mcp/pair.py", "--project", project, *args]
        return json.loads(subprocess.check_output(cmd, timeout=120))

    channel = None
    if operation == "init":
        project.parent.mkdir(mode=0o700)
        project.mkdir(mode=0o700)
        room = Path(remote) / trial / "room"
        peer = ["--ssh", host, "--remote-cli", Path(remote) / "Relay/local_mcp/pair.py"]
        flags = ["--init"] if side == "server" else peer
        channel = cli("memory", "pair", "latency", "--folder", room, *flags)["channel"]

    if operation != "idle":
        for task in sorted(TASKS[side]):
            with closing(Board(project, "bench")) as board:
                fields = {"task": task, "context": operation, "next_step": "Review"}
                if operation == "init":
                    invoke(board, "work_create", fields | {"goal": "Check interface"})
                else:
                    key = {"task": task, "version": board._get(task)["version"]}
                    claim = invoke(board, "work_claim", key)
                    fields.update(version=claim["version"], state="open")
                    invoke(board, "work_update", fields)
            if operation == "init":
                cli("team", "track", "latency", task)

    start = time.perf_counter_ns()
    event = cli("team", "sync", "latency")
    elapsed_us = (time.perf_counter_ns() - start) // 1000
    rows = cli("team", "list", "latency")["items"]
    require(event["status"] == "current" and all(r["phase"] == "ready" for r in rows), "blocked")
    return {
        "elapsed_us": elapsed_us,
        "channel": channel,
        "code": code.hexdigest(),
        "pins": {row["task"]: row["revision"] for row in rows},
        **event,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", required=True, type=Path)
    parser.add_argument("--remote", required=True, type=Path)
    parser.add_argument("--host", required=True)
    parser.add_argument("--rounds", type=int, choices=range(3, 6), default=3)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    require(args.local.is_absolute() and args.remote.is_absolute(), "use absolute directories")
    require(
        re.fullmatch(r"(/[A-Za-z0-9._-]+)+", str(args.remote)) and ".." not in args.remote.parts,
        "remote path",
    )
    require(re.fullmatch(r"(?:[\w][\w.-]*@)?[\w][\w.-]*", args.host, re.ASCII), "host")
    script = Path(__file__).read_text(encoding="utf-8")
    trial = "trial-" + secrets.token_hex(6)

    def run(variant, side, operation):
        remote = str(args.remote / variant)
        root = remote if side == "server" else str(args.local / variant)
        job = (root, trial, side, operation, args.host, remote)
        # The remote shell sees a fixed command. Send this trusted script and its arguments over stdin.
        cmd = [sys.executable, "-IB", "-"]
        if side == "server":
            cmd = [
                "ssh",
                "-o",
                "BatchMode=yes",
                "-o",
                "StrictHostKeyChecking=yes",
                "-o",
                "ClearAllForwardings=yes",
                "-o",
                "ForwardAgent=no",
                "-o",
                "ConnectTimeout=8",
                "-T",
                "--",
                args.host,
                "python3 -IB -",
            ]
        data = script + "\nprint(json.dumps(poll(*" + repr(job) + ")))\n"
        return json.loads(subprocess.check_output(cmd, input=data.encode(), timeout=150))

    previous, versions = {}, {}
    for variant in ("base", "new"):
        server = run(variant, "server", "init")
        client = run(variant, "client", "init")
        require(client["channel"] == server["channel"], "channel mismatch")
        require(client["code"] == server["code"], "runtime mismatch")
        versions[variant] = client["code"]
        other = run(variant, "server", "idle")
        require(
            client["pins"] == other["pins"]
            and client["pins"].keys() == TASKS["client"] | TASKS["server"],
            "setup mismatch",
        )
        previous[variant] = client["pins"]
    require(versions["base"] != versions["new"], "identical runtimes")

    with args.out.open("x", encoding="utf-8", newline="") as stream:
        table = csv.writer(stream, lineterminator="\n")
        table.writerow(
            (
                "round",
                "order",
                "variant",
                "phase",
                "sent",
                "received",
                "elapsed_us",
                "matching_pins",
                "runtime_sha256",
            )
        )
        for n in range(args.rounds):
            for index, (phase, (outgoing, incoming)) in enumerate(PHASES.items()):
                order = ("base", "new") if (index + n) % 2 == 0 else ("new", "base")
                for position, variant in enumerate(order, 1):
                    update = f"Revision {n + 1} {phase}"
                    if incoming:
                        run(variant, "server", update)
                    result = run(variant, "client", update if outgoing else "idle")
                    peer = run(variant, "server", "idle")
                    require(result["code"] == peer["code"] == versions[variant], "runtime drift")
                    require(
                        (result["sent"], result["received"]) == (outgoing, incoming),
                        "transfer count",
                    )
                    require(
                        result["revision"] == peer["revision"] and result["pins"] == peer["pins"],
                        "divergence",
                    )
                    old = previous[variant]
                    changed = {task for task, pin in old.items() if result["pins"].get(task) != pin}
                    expected = (TASKS["client"] if outgoing else set()) | (
                        TASKS["server"] if incoming else set()
                    )
                    require(
                        old.keys() == result["pins"].keys() and changed == expected,
                        "wrong tasks changed",
                    )
                    previous[variant] = result["pins"]
                    table.writerow(
                        (
                            n + 1,
                            position,
                            variant,
                            phase,
                            outgoing,
                            incoming,
                            result["elapsed_us"],
                            len(old),
                            versions[variant],
                        )
                    )
                    stream.flush()
                    print(n + 1, phase, variant, result["elapsed_us"], "us", flush=True)


if __name__ == "__main__" and sys.argv[0] != "-":
    main()
