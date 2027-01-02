"""Finite, data-only proposals for the existing two-service decision workflow."""

from itertools import product

from examples import local_edit
from local_mcp import memory, muse, team_agree, team_cases
from local_mcp.store import Problem


def domain(data):
    if not isinstance(data, dict) or data.keys() - {"events", "depth", "include"}:
        raise Problem("invalid_policy_domain")
    try:
        local_edit.policy_schema(data)
    except local_edit.Refused:
        raise Problem("invalid_policy_domain") from None
    include = data.get("include", [])
    if (
        any(muse.SENSITIVE.search(e) for e in data["events"])
        or not isinstance(include, list)
        or len(include) > 8
        or any(
            not isinstance(trace, list)
            or not 1 <= len(trace) <= data["depth"]
            or any(e not in data["events"] for e in trace)
            for trace in include
        )
    ):
        raise Problem("invalid_policy_domain")


def validate(data):
    if not isinstance(data, dict) or data.keys() - {"include"} != {
        "events",
        "depth",
        "question",
        "options",
        "proposals",
    }:
        raise Problem("invalid_policy_scenario")
    domain({k: data[k] for k in ("events", "depth", "include") if k in data})
    options, proposals = data["options"], data["proposals"]
    if (
        not isinstance(options, dict)
        or options.keys() != {"A", "B"}
        or options["A"] == options["B"]
        or not all(team_agree.brief(x) for x in [data["question"], *options.values()])
        or not isinstance(proposals, dict)
        or len(proposals) != 2
        or "inspect" in proposals
    ):
        raise Problem("invalid_policy_scenario")
    for name, proposal in proposals.items():
        memory.check_name(name)
        if (
            not isinstance(proposal, dict)
            or proposal.keys() != {"choice", "assumption", "A", "B"}
            or proposal["choice"] not in ("A", "B", "inspect")
            or not team_agree.brief(proposal["assumption"])
        ):
            raise Problem("invalid_policy_proposal", task=name)
        for key in ("A", "B"):
            table = proposal[key]
            if not isinstance(table, list) or not 1 <= len(table) <= 6:
                raise Problem("invalid_policy_table", task=name)
            try:
                local_edit.check_policy(table, len(data["events"]))
            except local_edit.Refused:
                raise Problem("invalid_policy_table", task=name) from None
            if any(row["result"] and muse.SENSITIVE.search(row["result"]) for row in table):
                raise Problem("invalid_policy_table", task=name)


def observe(table, trace):
    state = 0
    for event in trace:
        state = table[state]["next"][event]
    return table[state]["result"]


def draft(data, *, verify=None):
    """Replay all nonempty traces. The CLI also requires TLC to reproduce the witness."""
    validate(data)
    events, depth, proposals = data["events"], data["depth"], data["proposals"]
    tables = [p[opt] for p in proposals.values() for opt in ("A", "B")]
    results = {
        trace: tuple(observe(table, trace) for table in tables)
        for size in range(1, depth + 1)
        for trace in product(range(len(events)), repeat=size)
    }
    conflict = next((t for t, v in results.items() if v[:2] != v[2:]), None)
    difference = next((t for t, v in results.items() if v[0] != v[1]), None)
    witness = conflict or difference
    info = {
        "question": data["question"],
        "options": data["options"],
        "advice": {k: {x: p[x] for x in ("choice", "assumption")} for k, p in proposals.items()},
        "depth": depth,
        "traces": len(results),
    }
    if verify:
        info["tlc"], witness = verify(tables, depth, results, conflict, difference)
    if witness:
        outputs = results[witness]
        info["witness"] = {
            "events": [events[i] for i in witness],
            "predictions": {
                task: {"A": outputs[i * 2], "B": outputs[i * 2 + 1]}
                for i, task in enumerate(proposals)
            },
        }
    if conflict:
        return dict(info, action="inspect", reason="conflicting_interpretations")
    if any(p["choice"] == "inspect" for p in proposals.values()):
        return dict(info, action="inspect", reason="advisor_uncertain")
    if not difference:
        return dict(info, action="inspect", reason="indistinguishable_within_bound")

    # Reserve space for the witness and any earlier disagreement the operator retained.
    keep = {witness}
    keep.update(tuple(events.index(e) for e in trace) for trace in data.get("include", []))
    seen = {results[t][:2] for t in keep}
    for trace, outputs in results.items():
        if outputs[:2] not in seen and len(keep) < 16:
            keep.add(trace)
            seen.add(outputs[:2])
    rows = []
    for trace in sorted(keep, key=lambda t: (len(t), t)):
        a, b = results[trace][:2]
        rows.append(
            {
                "id": f"trace-{len(rows) + 1}",
                "input": "\n".join(events[i] for i in trace),
                "A": a,
                "B": b,
            }
        )
    team_cases.validate(rows)
    return dict(info, action="drafted", cases=rows)
