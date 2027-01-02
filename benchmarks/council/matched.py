"""Matched sensitivity test. Change one local concern and keep the other reply fixed.

Before unsealing, add one compatible twin for each positive, preserving all
service-relative wording, event names, role assignments and question text.
Only the changed side is queried again, so use for classification only.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path

import advisors
import trial

EDITS = {
    "R01": (
        "worker",
        "Our service digests the exact brief bytes without any normalization. A decomposed spelling stays decomposed even when an equivalent composed spelling exists.",
    ),
    "R04": (
        "reviewer",
        "Our preview covers both branches. If a new revision arrives on either side, require refresh before accepting the local selection. A stale preview cannot merge.",
    ),
    "R05": (
        "worker",
        "Line folding in our implementation rewrites CRLF to LF only. Keep internal Unicode line separators and next-line characters as supplied.",
    ),
    "R07": (
        "gate",
        "On pass, our publication guard compares every input to its launch revision. Supersede the result if any input changed. Publish only if all pins still match.",
    ),
    "R09": (
        "runner",
        "Our automatic rule never resends a potentially delivered job. The uncertain status persists on retry. A late reply still completes the job.",
    ),
    "R11": (
        "editor",
        "An editor can launch only with the original human pin while the preview is current. Unanimous advice is insufficient. A drift makes the pin unusable.",
    ),
}


def freeze():
    return {**trial.freeze(), "matched.py": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


def plan():
    cases = json.loads((trial.HERE / "briefs.json").read_text())
    for case, stage, tasks in trial.plan(cases):
        if case["id"] in EDITS:
            task, concern = EDITS[case["id"]]
            case["sides"][task] = concern
            yield case, stage, task, task == tasks[0]


def run(out):
    out.mkdir(mode=0o700)
    pin = freeze()
    (out / "manifest.json").write_text(json.dumps(pin, indent=2))
    with advisors.spark(
        os.environ["SPARK"], os.environ["Q4_PYTHON"], os.environ["Q4_MODEL"]
    ) as proc:
        ready = advisors.receive(proc)
        print("Matched worker ready", ready, flush=True)
        (out / "worker.json").write_text(json.dumps(ready))
        with (out / "changes.jsonl").open("x") as stream:
            for i, (case, stage, task, mac) in enumerate(plan(), 1):
                packet = advisors.request(case, task, stage)
                if mac:
                    result = trial.take(advisors.mac, packet, trial.MODEL)
                else:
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
