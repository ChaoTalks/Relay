"""Classify shared task snapshots without granting local verification or editing authority."""

from graphlib import CycleError, TopologicalSorter

from local_mcp import team_contract

READY = frozenset({"ready", "reported_done"})


def needs_inspection(compatibility):
    return any(outcome["status"] == "unknown" for outcome in compatibility.values())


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


def _compare(pin, provider, accepted):
    result = team_contract.compare(provider.get("interface", {}).get("provides"), accepted)
    if result["status"] != "unknown" and provider["revision"] != pin:
        if pin not in provider["parents"]:
            return {"status": "unknown", "reasons": ["unrelated_revision"]}
        if (provider["check"] or {}).get("status") != "passed":
            return {"status": "unknown", "reasons": ["unverified_provider"]}
    return result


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
            if parent in rows:
                provider = rows[parent]
                accepted = row.get("interface", {}).get("accepts", {}).get(parent)
                if accepted is not None:
                    outcome = _compare(pin, provider, accepted)
                    item.setdefault("compatibility", {})[parent] = outcome
                    if outcome["status"] != "compatible":
                        changed.append(parent)
                elif provider["revision"] != pin:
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
