"""Integrate separate repositories and isolate a reproducible assertion regression."""

import re
import time
from pathlib import Path

from local_mcp import team_agree, team_git, team_listen, team_merge
from local_mcp.store import Problem, content_id

# One explicitly selected, verbose pytest case. Never forward node ids or logs.
_NODE = re.compile(r"^(tests/[\w./-]+\.py::[\w:]+) (PASSED|FAILED)\s+\[100%\]\s*$", re.MULTILINE)
_RESULT = re.compile(r"\[ *\d+%\] *$", re.MULTILINE)
_SITE = re.compile(r"^(.+?):([1-9][0-9]{0,6}): (?:AssertionError(?::.*)?|assert .+)$", re.MULTILINE)


def observation(checkout, code, output):
    """Use the same test and assertion in every comparison or abstain."""
    if len(output.encode()) >= 131072 or len(_RESULT.findall(output)) != 1:
        return None
    nodes = _NODE.findall(output)
    if len(nodes) != 1:
        return None
    node, status = nodes[0]
    path = node.split("::")[0]
    if ".." in path.split("/") or not (checkout / path).is_file():
        return None
    if code == 0 and status == "PASSED":
        return node, None
    lines = _SITE.findall(output)
    if code != 1 or status != "FAILED" or len(lines) != 1:
        return None
    name, line = lines[0]
    if name not in (path, str(checkout / path), str(checkout.resolve() / path)):
        return None
    return node, int(line)


def isolate(tasks, failed, trial):
    """The old pair must pass. Reproduce with each single change and the pair again."""
    if not failed or failed[1] is None:
        return None, "unrecognized_failure"
    passed = (failed[0], None)
    if trial([]) != passed:
        return None, "baseline_not_green"
    suspects = []
    for task in tasks:
        outcome = trial([task])
        if outcome == failed:
            suspects.append(task)
        elif outcome != passed:
            return None, "inconsistent_failure"
    if trial(tasks) != failed:
        return None, "not_reproducible"
    if not suspects:
        return None, "interaction_only"
    if len(suspects) != 1:
        return None, "multiple_candidates"
    return suspects[0], "one_regression"


def targets(root, services):
    """Pin each checkout and its local remote independently for the entire listener."""
    seen = {root.resolve()}
    pins = {}
    for name, spec in services.items():
        try:
            repo = Path(spec["repo"]).resolve(strict=True)
        except (OSError, ValueError, RuntimeError):
            raise Problem("git_checkout_required") from None
        if repo in seen:
            raise Problem("invalid_integration_config")
        seen.add(repo)
        destination = team_git.destination(repo, spec["remote"])
        head = team_git._git(repo, "rev-parse", "--verify", "HEAD").strip().decode()
        pins[name] = (str(repo), head, destination)
    return pins


def evaluate(root, cfg, base, pins, rows, timeout, retry):
    repos = {k: Path(v[0]) for k, v in pins.items()}
    bases = {k: v[1] for k, v in pins.items()}
    scopes = {}
    commits = {}
    for task, row in rows.items():
        spec = cfg["services"][task]
        scopes[task] = spec["edit"]
        if team_git.destination(repos[task], spec["remote"]) != pins[task][2]:
            raise Problem("git_remote_changed")
        ref = team_git.receive(
            repos[task], spec["remote"], bases[task], row["revision"], spec["files"], row["digest"]
        )
        commits[task] = ref["commit"]

    records = []
    local = {}
    tasks = sorted(commits)
    result = {"result": "passed", "target": None}

    def run(check, active):
        start = time.monotonic()
        selected = {t: commits[t] for t in active}
        with team_merge.assembled(root, base, repos, bases, selected, scopes) as checkout:
            trees = team_merge.assembled_trees(checkout, tasks)
            owners = {}
            if not check.get("compare"):
                for task in active:
                    directory = checkout / "services" / task
                    paths = team_git._git(
                        directory, "diff", "--cached", "--name-only", "--no-renames", "-z"
                    ).split(b"\0")
                    for path in scopes[task]:
                        if path.encode() in paths:
                            owners[f"services/{task}/{path}"] = task
            code, output = team_merge.captured_check(checkout, check["argv"], timeout=timeout)
            if team_merge.assembled_trees(checkout, tasks) != trees:
                raise Problem("integration_inputs_changed")
            case = observation(checkout, code, output) if check.get("compare") else None
            site = team_listen.location(output, checkout, owners) if code == 1 and owners else None
        records.append(
            {
                "id": check["id"],
                "active": active,
                "exit": code,
                "ms": round(1000 * (time.monotonic() - start)),
            }
        )
        return trees, code, case, site

    for check in cfg["checks"]:
        trees, code, case, site = run(check, tasks)
        if not code and (not check.get("compare") or case):
            continue
        result.update(result="inspect", test=check["id"])
        if retry:
            result["reason"] = "repair_exhausted"
        elif check.get("compare"):
            target, reason = isolate(tasks, case, lambda active, check=check: run(check, active)[2])
            result["reason"] = reason
            if target:
                result.update(
                    result="repair", target=target, method="comparison", hint=check["hint"]
                )
            elif reason == "interaction_only" and "consult" in check:
                notes = team_agree.consult(check, rows, timeout)
                local["consultation"] = notes
                if notes["status"] == "agreed":
                    proposal = notes["propose"]
                    result.update(
                        result="repair",
                        target=proposal["owner"],
                        method="agreement",
                        plan=proposal["plan"],
                        hint=check["hint"],
                    )
        elif site:
            result.update(result="repair", target=site[0], line=site[1], hint=check["hint"])
        break

    return result, {
        **local,
        "commits": commits,
        "bases": bases,
        "trees": trees,
        "tree": content_id(trees),
        "checks": records,
    }
