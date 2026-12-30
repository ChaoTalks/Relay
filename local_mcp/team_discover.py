"""Bind registered client declarations to verified providers in the local room snapshot."""

import json
from types import SimpleNamespace

from local_mcp import team, team_contract, team_graph
from local_mcp.server import strict_json
from local_mcp.store import Problem, snapshot


def _clients(board, task):
    """Only registered JSON declarations are candidates. Paths stay on this machine."""
    registered = json.loads(board._get(task)["body"])["fingerprints"]
    clients = {}
    for path, fingerprint in registered.items():
        if not path.lower().endswith(".json"):
            continue
        raw = snapshot(board.root, [path], contents=True)[path]
        if raw is None:
            raise Problem("team_inputs_changed")
        try:
            doc = strict_json(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            raise Problem("invalid_team_contract") from None
        if not isinstance(doc, dict) or "semantics" not in doc:
            continue
        contract = team_contract.parse(raw, fingerprint)
        label = contract["semantics"]
        if label in clients:
            raise Problem("invalid_dependencies")
        clients[label] = path, contract
    if not clients:
        raise Problem("team_contract_not_found")
    return clients


def _resolve(heads, status, task, clients):
    providers = {}
    for name, tips in heads.items():
        for row in tips:
            contract = row.get("interface", {}).get("provides")
            if contract:
                providers.setdefault(contract["semantics"], set()).add(name)

    result = {
        "task": task,
        "matches": {},
        "compatibility": {},
        "ambiguous": {},
        "unresolved": {},
        "applied": False,
    }
    accepts = []
    for label, (path, client) in clients.items():
        candidates = sorted(providers.get(label, ()))
        if not candidates:
            result["unresolved"][label] = "missing"
            continue
        if len(candidates) > 1:
            # Do not pick a winner by readiness, compatibility, or arrival order.
            result["ambiguous"][label] = candidates
            continue
        name = candidates[0]
        provider = heads[name][0]
        if len(heads[name]) > 1:
            result["unresolved"][label] = "conflict"
        elif status[name]["phase"] not in team_graph.READY:
            result["unresolved"][label] = "not_ready"
        elif (provider["check"] or {}).get("status") != "passed":
            result["unresolved"][label] = "unverified"
        else:
            result["matches"][name] = provider["revision"]
            offered = provider["interface"]["provides"]
            result["compatibility"][name] = team_contract.compare(offered, client)["status"]
            accepts.append(f"{name}={path}")
    return result, accepts


def run(root, opts):
    """Preview locally or register all dependencies together. Never publish or rewire a task."""
    with team._open(root, opts.name) as (board, key), board.db:
        db = board.db
        db.execute("BEGIN IMMEDIATE")
        heads = team._load(db, key)
        if opts.task in heads:
            raise Problem("team_task_exists")
        team._refresh(board, key, heads)
        clients = _clients(board, opts.task)
        result, accepts = _resolve(heads, team_graph.describe(heads), opts.task, clients)
        if not opts.apply or result["ambiguous"] or result["unresolved"]:
            db.rollback()  # Even a refresh of a local provider is provisional here.
            return result

        track = SimpleNamespace(
            action="track",
            task=opts.task,
            provides=None,
            accepts=accepts,
            needs=[f"{name}={pin}" for name, pin in result["matches"].items()],
        )
        team._change(board, key, track, heads)
        team._refresh(board, key, heads)
        # A file may change on disk even while the database is locked.
        status = team_graph.describe(heads)
        current, _ = _resolve(heads, status, opts.task, clients)
        if current != result:
            raise Problem("team_dependency_changed")
        if "interface" not in heads[opts.task][0]:
            raise Problem("team_inputs_changed")
        item = status[opts.task]
        return result | {"applied": True, "phase": item["phase"], "revision": item["revision"]}
