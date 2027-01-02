"""Post-hoc Qwen-only diagnostic. Keep prompts and validators, loosen decoding to JSON objects."""

import argparse
import hashlib
import json
import os
from pathlib import Path

import advisors
import trial


def freeze():
    return {**trial.freeze(), "grammar.py": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def plan():
    for case, stage, tasks in trial.plan(json.loads((trial.HERE / "briefs.json").read_text())):
        if stage != "decision":
            yield case, stage, tasks[1]


def run(out):
    out.mkdir(mode=0o700)
    pin = freeze()
    (out / "manifest.json").write_text(json.dumps(pin, indent=2))
    with advisors.spark(
        os.environ["SPARK"], os.environ["Q4_PYTHON"], os.environ["Q4_MODEL"]
    ) as proc:
        ready = advisors.receive(proc)
        print("Diagnostic worker ready", ready, flush=True)
        with (out / "changes.jsonl").open("x") as stream:
            for i, (case, stage, task) in enumerate(plan(), 1):
                packet = advisors.request(case, task, stage)
                packet["schema"] = {"type": "object"}
                result = trial.take(advisors.qwen, proc, packet)
                print(
                    json.dumps({"id": case["id"], "stage": stage, "task": task, "reply": result}),
                    file=stream,
                    flush=True,
                )
                print(i, stage, result.get("error", "received"), flush=True)
    if freeze() != pin:
        raise RuntimeError("Study inputs changed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", type=Path, required=True, help="New private output directory")
    run(parser.parse_args().live)
