"""Recalculate the paired three-task totals from the cross-machine CSVs.

Use --exclude conflict to check sensitivity to first-request latency.
The start and Spark stages are joined by ID. Never sum the rows of
the resulting table as a bill, since some stages were shared.
"""

import argparse
import csv
from pathlib import Path


def records(name):
    path = Path(__file__).with_name(f"cross-machine-{name}.csv")
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def credits(row):
    cached = int(row["cached"])
    uncached = int(row["input"]) - cached
    return (uncached * 50 + cached * 2.5 + int(row["output"]) * 250) / 1_000_000


def total(rows, *fields):
    return sum(int(row[key] or 0) for row in rows for key in fields)


def main():
    starts = {row["task"]: row for row in records("starts")}
    spark = {row["job"]: row for row in records("spark")}
    reviews = records("review")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exclude", choices=starts)
    exclude = parser.parse_args().exclude
    print(
        "arm,tasks,picked,spark_ok,corrected,mac_ok,q_in,q_out,mac_in,credits,review_s,sync_s,sum_s"
    )
    for arm in dict.fromkeys(r["arm"] for r in reviews):
        group = [r for r in reviews if r["arm"] == arm and r["task"] != exclude]
        jobs = [spark[r["job"]] for r in group]
        mac = [starts[r["task"]] for r in group] + group
        picked = sum(r["task"] == job["selected"] for r, job in zip(group, jobs, strict=True))
        transport = total(jobs, "outbound_ms", "collect_ms", "write_ms") + total(group, "return_ms")
        elapsed = total(mac, "elapsed_ms") + total(jobs, "spark_ms", "test_ms") + transport
        print(
            arm,
            len(group),
            picked,
            total(jobs, "spark_ok"),
            total(group, "corrected"),
            total(group, "mac_ok"),
            total(jobs, "select_input", "edit_input"),
            total(jobs, "select_output", "edit_output"),
            total(mac, "input"),
            round(sum(map(credits, mac)), 7),
            total(group, "elapsed_ms") / 1000,
            transport / 1000,
            elapsed / 1000,
            sep=",",
        )


if __name__ == "__main__":
    main()
