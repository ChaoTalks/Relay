"""Sum measured stages of the three-task handoff trial. Shared starts count once per arm.

The stage totals include concurrent work. They cannot be used as wall times.
"""

import csv
from pathlib import Path

from summarize_cross_machine import credits, total


def rows(name):
    with Path(__file__).with_name(f"team-{name}.csv").open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def main():
    calls, stages = rows("models"), rows("stages")
    print(
        "arm,qwen_calls,qwen_in,qwen_out,qwen_ms,codex_calls,codex_credits,mac_review_ms,"
        "sync_ms,spark_tests_ms,grading_ms,stage_sum_ms"
    )
    for arm in ("markdown", "git", "relay"):
        work = [r for r in calls if r["arm"] in (arm, "shared")]
        qwen = [r for r in work if r["model"] == "qwen4"]
        codex = [r for r in work if r["model"] == "codex"]
        (review,) = [r for r in codex if r["phase"] == "accept"]
        times = [r for r in stages if r["arm"] == arm]
        tests = [r for r in times if r["phase"].startswith(("integration_", "retest_"))]
        grades = [r for r in times if r["phase"].startswith(("before_", "after_"))]
        sync = [r for r in times if r not in tests and r not in grades]
        print(
            arm,
            len(qwen),
            total(qwen, "input"),
            total(qwen, "output"),
            total(qwen, "ms"),
            len(codex),
            f"{sum(map(credits, codex)):.7f}",
            review["ms"],
            total(sync, "ms"),
            total(tests, "ms"),
            total(grades, "ms"),
            total(work + times, "ms"),
            sep=",",
        )


if __name__ == "__main__":
    main()
