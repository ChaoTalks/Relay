"""A peer's result is a hint for consumers, never a local verification receipt."""

from copy import deepcopy

import pytest

from local_mcp.team_graph import READY, describe

OLD, NEW = "1" * 64, "2" * 64


def head(task, **updates):
    return [
        {
            "task": task,
            "revision": OLD,
            "version": 1,
            "state": "open",
            "digest": OLD,
            "goal": "Internal goal",
            "context": "Prior work",
            "evidence": "Peer report",
            "queue": None,
            "reply": None,
            "check": None,
            "needs": {},
            **updates,
        }
    ]


def test_revised_contract_invalidates_each_consumer_before_transitive_work():
    heads = {
        "api": head("api", revision=NEW),
        "web": head("web", needs={"api": OLD}, state="done"),
        "mobile": head("mobile", needs={"api": OLD}, state="blocked"),
        "release": head("release", needs={"web": OLD, "mobile": OLD}),
        "other": head("other", state="done"),
    }
    original = deepcopy(heads)
    result = describe(heads)
    assert heads == original
    assert result["api"] == {"task": "api", "revision": NEW, "phase": "ready"}
    assert result["other"] == {"task": "other", "revision": OLD, "phase": "reported_done"}
    for task in ("web", "mobile"):
        assert result[task] == {
            "task": task,
            "revision": OLD,
            "phase": "needs_rebase",
            "changed": ["api"],
        }
    assert result["release"]["phase"] == "blocked"
    assert result["release"]["blocked_by"] == ["mobile", "web"]
    for task in ("web", "mobile"):
        heads[task] = head(task, revision=NEW, needs={"api": NEW})
    assert describe(heads)["release"]["changed"] == ["mobile", "web"]
    heads["release"] = head("release", revision=NEW, needs={"web": NEW, "mobile": NEW})
    assert all(item["phase"] in READY for item in describe(heads).values())


def test_missing_forked_or_withdrawn_sources_never_select_a_winner():
    result = describe(
        {
            "api": head("api") + head("api", revision=NEW),
            "old": head("old", state="withdrawn", needs={"new": OLD}),
            "new": head("new", revision=NEW),
            "client": head("client", needs={"old": OLD, "api": NEW, "absent": OLD, "new": OLD}),
        }
    )
    assert result["api"] == {"task": "api", "revision": None, "phase": "conflict"}
    assert result["old"]["phase"] == "blocked"
    assert result["client"]["phase"] == "blocked"
    assert result["client"]["blocked_by"] == ["absent", "api", "old"]
    assert result["client"]["changed"] == ["new"]
    assert "absent" not in result


@pytest.mark.parametrize(
    ("status", "digest", "phase"),
    [
        ("passed", OLD, "reported_done"),
        ("passed", NEW, "blocked"),
        ("failed", OLD, "blocked"),
        ("running", OLD, "blocked"),
        ("stale", OLD, "blocked"),
    ],
)
def test_proof_requires_matching_current_input(status, digest, phase):
    check = {"status": status, "input_digest": digest, "argv_sha256": NEW}
    heads = {
        "api": head("api", state="done", check=check),
        "client": head("client", needs={"api": OLD}),
    }
    result = describe(heads)
    assert result["api"] == {"task": "api", "revision": OLD, "phase": phase}
    assert result["client"]["phase"] == ("ready" if phase == "reported_done" else "blocked")


@pytest.mark.parametrize(
    ("status", "phase"),
    [
        ("queued", "waiting"),
        ("running", "waiting"),
        ("uncertain", "blocked"),
        ("cancelled", "blocked"),
        ("stale", "blocked"),
        ("review", "needs_review"),
        ("checked", "ready"),
    ],
)
def test_pending_work_holds_consumers_until_review(status, phase):
    reply = None
    if status in {"checked", "review"}:
        reply = {"review": "r", "status": status, "text": "Untrusted suggestion"}
    heads = {
        "api": head("api", queue=status, reply=reply),
        "client": head("client", needs={"api": OLD}),
    }
    result = describe(heads)
    assert result["api"] == {"task": "api", "revision": OLD, "phase": phase}
    assert result["client"]["phase"] == ("ready" if phase == "ready" else "blocked")


def test_deep_cycle_only_blocks_affected_components():
    heads = {"t0": head("t0")}
    for i in range(1, 1400):
        heads[f"t{i}"] = head(f"t{i}", needs={f"t{i - 1}": OLD})
    assert describe(heads)["t1399"]["phase"] == "ready"
    heads["t1"] = head("t1", needs={"t1200": OLD})
    result = describe(heads)
    assert result["t0"]["phase"] == "ready"
    assert result["t1"]["blocked_by"] == ["t1200"]
    assert result["t1399"]["blocked_by"] == ["t1398"]
    assert all(result[f"t{i}"]["phase"] == "blocked" for i in range(1, 1400))
