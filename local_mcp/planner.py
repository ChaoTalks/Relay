"""Local, advisory queue economics. No client launch, transport or task mutation."""

import json
from collections import Counter


def _valid_ms(*values):
    return all(type(v) is int and v >= 0 for v in values)


def worker_counter(value):
    """Only wire counters have this limit. Host clocks and budgets can be larger."""
    return type(value) is int and 0 <= value < 2**31


def receipt_kind(dispatched, replayed, engine_reused):
    """A worker can replay a previous receipt without any new model generation."""
    if dispatched is False:
        return "local"
    if dispatched is not True or type(replayed) is not int:
        return "unknown"
    if replayed == 1:
        return "replay"
    if replayed != 0 or type(engine_reused) is not int or engine_reused not in (0, 1):
        return "unknown"
    return "warm" if engine_reused else "cold"


def residual_ms(round_trip_ms, load_ms, generation_ms):
    """Time inside the observed round trip not explained by worker timings."""
    if not _valid_ms(round_trip_ms, load_ms, generation_ms):
        return None
    extra = round_trip_ms - load_ms - generation_ms
    return extra if extra >= 0 else None


def next_action(status):
    if status == "checked":
        return "reuse"
    if status == "review":
        return "verify"
    if status in ("queued", "running"):
        return "wait"
    if status in ("private", "cancelled", "stale"):
        return "local"
    return "inspect"


def break_even(load_ms, local_ms, hot_ms, review_ms):
    """First serial batch with a strict saving, before applying deadline slack."""
    if not _valid_ms(load_ms, local_ms, hot_ms, review_ms):
        return None
    gain = local_ms - hot_ms - review_ms
    return load_ms // gain + 1 if gain > 0 else None


def choose(batch, load_ms, local_ms, hot_ms, review_ms, slack_ms):
    """Prefer local Codex on ties, missing estimates and deadline violations."""
    threshold = break_even(load_ms, local_ms, hot_ms, review_ms)
    if threshold is None or not _valid_ms(batch, slack_ms) or batch < threshold:
        return "codex"
    return "remote" if load_ms + batch * (hot_ms + review_ms) <= slack_ms else "codex"


def deadline_capacity(load, hot, review, slack, limit):
    """Max jobs that fit by time alone, using the validated plan inputs."""
    if load > slack:
        return 0
    per_job = hot + review
    return min(limit, (slack - load) // per_job) if per_job else limit


def max_review_ms(count, load, local, hot, slack):
    """Largest integer per-job review allowance with a strict saving for this batch."""
    if not count:
        return None
    # The deadline is inclusive. Matching the local time is insufficient.
    budget = min(slack, count * local - 1) - load - count * hot
    return budget // count if budget >= 0 else None


def batch_window(*, slack_ms, serial_ms, merged_ms, age_ms, window_ms, ready, limit):
    """Wait from the oldest ready job. Deadline ties fit, serial ties do not save time."""
    if not _valid_ms(slack_ms, serial_ms, merged_ms, age_ms, window_ms, ready, limit) or not limit:
        raise ValueError("invalid batch estimates")

    deadline_cap = slack_ms - merged_ms if merged_ms <= slack_ms else None
    saving_cap = serial_ms - merged_ms - 1 if merged_ms < serial_ms else None
    deadline_left = 0 if deadline_cap is None else max(0, min(deadline_cap, window_ms) - age_ms)
    saving_left = 0 if saving_cap is None else max(0, saving_cap - age_ms)
    return {
        "deadline_cap_ms": deadline_cap,
        "saving_cap_ms": saving_cap,
        "delay_ms": 0 if ready == 0 or ready >= limit else min(deadline_left, saving_left),
    }


def pending_reviews(items):
    """Review order follows first appearance in the current queue snapshot."""
    reviews = {}
    for row in items:
        if row.get("status") == "review" and row.get("route") == "codex":
            key = row.get("review")
            if isinstance(key, str) and key.strip():
                reviews[key] = None
    return list(reviews)


def fresh_generation(dispatched, replayed):
    """Require confirmed dispatch and an explicit integer-zero worker replay flag."""
    return dispatched is True and type(replayed) is int and replayed == 0


def nearest_rank(values, p):
    """Nearest-rank percentile of sorted samples, 1 <= p <= 100."""
    if not values:
        return None
    rank = (len(values) * p + 99) // 100
    return values[rank - 1]


def inference_usage(items):
    """Keep missing token counters separate from observed zeroes and cached replies."""
    fresh = 0
    tokens = {key: {"total": 0, "samples": 0} for key in ("prompt_tokens", "output_tokens")}
    warm = []
    for row in items:
        metrics = row.get("metrics", {})
        if not fresh_generation(row.get("dispatched"), metrics.get("replayed")):
            continue
        fresh += 1
        for name, counter in tokens.items():
            value = metrics.get(name)
            if worker_counter(value):
                counter["samples"] += 1
                counter["total"] += value
        reused, elapsed = metrics.get("engine_reused"), row.get("round_trip_ms")
        if type(reused) is int and reused == 1 and _valid_ms(elapsed):
            warm.append(elapsed)
    warm.sort()
    return {
        "fresh": fresh,
        **tokens,
        "warm_round_trip_ms": {
            "samples": len(warm),
            "p50": nearest_rank(warm, 50),
            "p95": nearest_rank(warm, 95),
        },
    }


def reply_rejection_counts(items):
    categories = {"length", "invalid_text", "path_separator", "sensitive"}
    counts = Counter()
    for row in items:
        if row.get("reason") == "invalid_reply":
            category = row.get("reply_rejection")
            if not isinstance(category, str) or category not in categories:
                category = "unknown"
            counts[category] += 1
    return dict(counts)


def report(items):
    """Account for each metric only where observed. Never impute zero for missing data."""
    kinds, actions = Counter(), Counter()
    fields = ("round_trip_ms", "load_ms", "generation_ms", "residual_ms")
    timings = {name: {"total": 0, "samples": 0} for name in fields}
    for row in items:
        metrics = row.get("metrics", {})
        kind = receipt_kind(
            row.get("dispatched"), metrics.get("replayed"), metrics.get("engine_reused")
        )
        kinds[kind] += 1
        actions[next_action(row.get("status"))] += 1
        total = row.get("round_trip_ms")
        load = metrics.get("load_ms")
        generation = metrics.get("generation_ms")
        if not worker_counter(load):
            load = None
        if not worker_counter(generation):
            generation = None
        for field, value in zip(
            fields, (total, load, generation, residual_ms(total, load, generation))
        ):
            if _valid_ms(value):
                timings[field]["samples"] += 1
                timings[field]["total"] += value
    return {
        "count": len(items),
        "receipts": dict(kinds),
        "next_actions": dict(actions),
        "pending_reviews": pending_reviews(items),
        "timings": timings,
    }


def compact_jobs(items):
    """Keep public queue identities and only the fields needed for the next action."""
    result = []
    for item in items:
        if item["status"] == "private" or item.get("intent") == "private":
            continue
        row = {k: item[k] for k in ("task", "version", "status")}
        if row["status"] == "review":
            row["review"] = item["review"]
        elif row["status"] == "uncertain" and item.get("reason") in (
            "worker_timeout",
            "inspect_interrupted_run",
        ):
            row["reason"] = item["reason"]
        result.append(row)
    return result


def _review_identity(item):
    from local_mcp.server import REV, valid

    task, review, version = (item.get(k) for k in ("task", "review", "version"))
    if (
        item.get("intent") == "private"
        or not valid(task, REV["task"])
        or not valid(review, REV["task"])
        or not valid(version, REV["version"])
    ):
        raise ValueError("invalid review target")
    return task, review, version


def deduplicate(items):
    """Within one project a task may have only one immutable review receipt."""
    from local_mcp import devices
    from local_mcp.store import Problem

    kept, by_task, owners = [], {}, {}
    for row in items:
        # A receipt is a read, not a dispatch row. The original row is under usage.
        if "usage" in row or "untrusted_reply" in row or "evidence" in row:
            raise ValueError("expected an exported queue item")
        if row.get("review") is None:
            if row.get("status") in ("review", "checked"):
                raise ValueError("missing receipt")
            # Failed attempts can have identical counters but no receipt to identify them.
            kept.append(row)
            continue
        task, review, _ = _review_identity(row)
        try:
            devices._name(row.get("device"))
        except Problem as exc:
            raise ValueError("invalid receipt device") from exc
        if (
            row.get("status") not in ("review", "checked")
            or owners.setdefault(review, task) != task
        ):
            raise ValueError("ambiguous receipt")
        # Dict equality alone would equate True, 1 and 1.0, including nested counters.
        record = json.dumps(row, sort_keys=True, allow_nan=False)
        if task not in by_task:
            by_task[task] = record
            kept.append(row)
        elif by_task[task] != record:
            raise ValueError("conflicting receipts")
    return kept


def review_targets(items):
    """Require a one-to-one task and review binding within a single report."""
    targets = {}
    owners = {}
    for item in items:
        if item.get("status") != "review" or item.get("route") != "codex":
            continue
        task, review, version = _review_identity(item)
        target = {"task": task, "version": version, "review": review}
        if targets.setdefault(task, target) != target or owners.setdefault(review, task) != task:
            raise ValueError("ambiguous review target")
    return list(targets.values())
