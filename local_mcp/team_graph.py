"""Classify shared task snapshots without granting local verification or editing authority."""

from graphlib import CycleError, TopologicalSorter

READY = frozenset({"ready", "reported_done"})


def _phase(row):
    queue = row["queue"]
    check = row["check"]
    if (
        row["state"] in {"blocked", "withdrawn"}
        or queue in {"cancelled", "stale", "uncertain"}
        or (
            check is not None
            and (
                check["status"] != "passed"
                or not row["digest"]
                or check["input_digest"] != row["digest"]
            )
        )
    ):
        return "blocked"
    if queue == "review" or (row["reply"] or {}).get("status") == "review":
        return "needs_review"
    if queue in {"queued", "running"}:
        return "waiting"
    return "reported_done" if row["state"] == "done" else "ready"


def describe(heads):
    """Compare direct pins and propagate unavailable inputs through the full graph."""
    rows = {task: tips[0] for task, tips in heads.items() if len(tips) == 1}
    result = {
        task: {"task": task, "phase": "conflict" if tips else "blocked", "revision": None}
        for task, tips in heads.items()
        if task not in rows
    }

    def classify(task):
        row = rows[task]
        item = {"task": task, "revision": row["revision"], "phase": _phase(row)}
        changed = []
        blocked = []
        for parent, pin in sorted(row["needs"].items()):
            if parent in rows and rows[parent]["revision"] != pin:
                changed.append(parent)
            if parent not in result or result[parent]["phase"] not in READY:
                blocked.append(parent)
        if changed:
            item["changed"] = changed
            if row["state"] != "withdrawn":
                item["phase"] = "needs_rebase"
        if blocked:
            item["blocked_by"] = blocked
            item["phase"] = "blocked"
        result[task] = item

    # Iterative traversal keeps even very deep remote dependency chains off the call stack.
    graph = TopologicalSorter({task: row["needs"] for task, row in rows.items()})
    try:
        graph.prepare()
    except CycleError:
        # graphlib can still drain all components independent of the cycle.
        pass
    while ready := graph.get_ready():
        for task in ready:
            if task in rows:
                classify(task)
        graph.done(*ready)
    # Each remaining node has a cyclic or unresolved parent, so it must stay blocked.
    for task in rows.keys() - result.keys():
        classify(task)
    return {task: result[task] for task in sorted(result)}
