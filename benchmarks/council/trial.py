"""Operator-only experiment. Sends public briefs to two real inference clients."""

import argparse
import hashlib
import json
import os
import random
import subprocess
from concurrent.futures import ThreadPoolExecutor
from itertools import permutations
from pathlib import Path
from time import perf_counter

import advisors

from local_mcp import team_agree, team_cases, team_decide
from scripts import check_council

HERE = Path(__file__).resolve().parent
MAC_FIRST = {"R01", "R03", "R05", "R08", "R09", "R12"}
STAGES = ("decision", "cases", "policy")
MODEL = "gpt-6-sol"


def plan(cases):
    orders = list(permutations(STAGES)) * 2
    rng = random.Random(104)
    cases = rng.sample(cases, len(cases))
    for case, order in zip(cases, orders, strict=True):
        tasks = list(case["sides"])
        if case["id"] not in MAC_FIRST:
            tasks.reverse()
        for stage in order:
            yield case, stage, tasks


def take(call, *args):
    start = perf_counter()
    try:
        result = call(*args)
    except subprocess.TimeoutExpired:
        result = {"error": "timeout"}
    return {**result, "ms": round((perf_counter() - start) * 1000, 2)}


def freeze():
    payload = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (
            HERE / name
            for name in (
                "advisors.py",
                "spark.py",
                "trial.py",
                "protocol.md",
                "reference.py",
                "briefs.json",
            )
        )
    }
    payload["guides"] = hashlib.sha256(
        (team_decide.GUIDE + team_cases.DRAFT + check_council.GUIDE).encode()
    ).hexdigest()
    return payload


def run(out):
    cases = json.loads((HERE / "briefs.json").read_text())
    for case in cases:
        assert all(
            team_agree.brief(s)
            for s in [case["question"], *case["options"].values(), *case["sides"].values()]
        )
    out.mkdir(mode=0o700)
    meta = {
        "model": MODEL,
        "version": subprocess.check_output(["codex", "--version"], text=True).strip(),
        "frozen": freeze(),
    }
    (out / "manifest.json").write_text(json.dumps(meta, indent=2))
    with advisors.spark(
        os.environ["SPARK"], os.environ["Q4_PYTHON"], os.environ["Q4_MODEL"]
    ) as proc:
        ready = advisors.receive(proc)
        print("Worker ready", ready, flush=True)
        (out / "worker.json").write_text(json.dumps(ready))
        with ThreadPoolExecutor(max_workers=2) as pool, (out / "pairs.jsonl").open("x") as stream:
            for i, (case, stage, tasks) in enumerate(plan(cases), 1):
                start = perf_counter()
                x, y = [advisors.request(case, t, stage) for t in tasks]
                a = pool.submit(take, advisors.mac, x, MODEL)
                b = pool.submit(take, advisors.qwen, proc, y)
                replies = dict(zip(tasks, [a.result(), b.result()]))
                row = {
                    "id": case["id"],
                    "stage": stage,
                    "mac": tasks[0],
                    "ms": round((perf_counter() - start) * 1000, 2),
                    "replies": replies,
                }
                print(json.dumps(row), file=stream, flush=True)
                print(
                    i,
                    stage,
                    row["ms"],
                    [r.get("error", "received") for r in replies.values()],
                    flush=True,
                )
                if i >= 2 and all(not reply.get("text") for reply in replies.values()):
                    raise RuntimeError("Both clients failed")
    if freeze() != meta["frozen"]:
        raise RuntimeError("Study inputs changed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", type=Path, required=True, help="New private output directory")
    run(parser.parse_args().live)
