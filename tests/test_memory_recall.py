"""Opt-in, project-local recall through the owner CLI."""

import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from local_mcp.memory_recall import _activation
from local_mcp.server import invoke
from local_mcp.store import Board

PROGRAM = Path(__file__).resolve().parents[1] / "local_mcp/pair.py"


def cli(root, *args, fail=False):
    proc = subprocess.run(
        [sys.executable, "-IB", str(PROGRAM), "--project", str(root), *args],
        cwd=root,
        input="",
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if fail:
        assert proc.returncode and not proc.stdout and "Traceback" not in proc.stderr
        return proc.stderr
    assert not proc.stderr, proc.stderr
    result = json.loads(proc.stdout)
    assert proc.returncode == (1 if result.get("status") == "conflict" else 0)
    return result


def create(root, task="source", **fields):
    brief = {
        "goal": "Check Mercury rollout",
        "context": "核对断线重连后的结果",
        "next_step": "do-not-echo",
    }
    with closing(Board(root, "owner")) as board:
        invoke(board, "work_create", {"task": task, **brief, **fields})


def feature(root, name, setting="on"):
    return cli(root, "memory", "intelligence", setting, "--feature", name)


def load_field(revision, name="release"):
    return ("--load", name, "--expect", revision, "--field", "context")


def test_disabled_recall_does_not_initialize_or_probe_the_workspace(tmp_path):
    assert cli(tmp_path, "memory", "intelligence", "status") == {"enabled": False}
    for option in ("--query", "--task"):
        error = cli(tmp_path, "memory", "recall", option, "missing", fail=True)
        assert json.loads(error) == {"error": "memory_intelligence_disabled"}
    assert not (tmp_path / ".agent-space/workspace.sqlite3").exists()


def test_recall_is_read_only_ranked_and_returns_only_metadata(tmp_path):
    create(tmp_path)
    names = ["delta", "charlie", "bravo", "alpha"]
    revisions = {
        name: cli(tmp_path, "memory", "save", name, "--task", "source")["revision"]
        for name in names
    }
    assert cli(tmp_path, "memory", "intelligence", "on") == {"enabled": True}
    db = tmp_path / ".agent-space/workspace.sqlite3"
    before = db.read_bytes()
    query = ("memory", "recall", "--query", "mERCUrY 重连")
    result = cli(tmp_path, *query)
    assert "do-not-echo" not in str(result) and "mERCUrY" not in str(result)
    matches = result["matches"]
    assert [m["name"] for m in matches] == sorted(names)[:3]
    for match in matches:
        assert set(match) == {"name", "revision", "matched_fields", "score"}
        assert match["revision"] == revisions[match["name"]]
        assert set(match["matched_fields"]) == {"goal", "context"}
        assert match["score"] == matches[0]["score"] > 0
    assert cli(tmp_path, *query, "--limit", "1")["matches"] == matches[:1]
    assert len(cli(tmp_path, *query, "--limit", "10")["matches"]) == 4
    by_name = cli(tmp_path, "memory", "recall", "--query", "DELTA")["matches"]
    assert len(by_name) == 1 and by_name[0]["matched_fields"] == ["name"]
    ranked = cli(tmp_path, "memory", "recall", "--query", "delta mercury")["matches"]
    assert ranked[0]["name"] == "delta" and ranked[0]["score"] > ranked[1]["score"]
    assert not cli(tmp_path, "memory", "recall", "--query", "potassium")["matches"]
    assert db.read_bytes() == before
    assert cli(tmp_path, "memory", "intelligence", "off") == {"enabled": False}
    assert json.loads(cli(tmp_path, *query, fail=True)) == {"error": "memory_intelligence_disabled"}
    assert len(cli(tmp_path, "memory", "list")["memories"]) == 4


@pytest.mark.parametrize(
    "args",
    [
        (),
        ("--query", "   "),
        ("--query", "x", "--task", "source"),
        ("--query", "Mercury", "--limit", "0"),
        ("--query", "Mercury", "--limit", "11"),
    ],
)
def test_invalid_recall_arguments_fail(tmp_path, args):
    cli(tmp_path, "memory", "intelligence", "on")
    cli(tmp_path, "memory", "recall", *args, fail=True)


def test_task_queries_require_a_shareable_ready_brief(tmp_path):
    create(tmp_path)
    saved = cli(tmp_path, "memory", "save", "release", "--task", "source")
    cli(tmp_path, "memory", "intelligence", "on")
    create(tmp_path, "review", goal="Inspect Mercury", context="pending", next_step="Begin")
    query = ("memory", "recall", "--task")
    result = cli(tmp_path, *query, "review")
    assert result["matches"][0]["revision"] == saved["revision"]
    assert "do-not-echo" not in str(result)
    cli(tmp_path, "queue", "add", "review", "--intent", "private")
    assert json.loads(cli(tmp_path, *query, "review", fail=True)) == {"error": "private_task"}
    (tmp_path / "pending.txt").write_text("unverified")
    create(tmp_path, "unchecked", verification="required", files=["pending.txt"])
    error = cli(tmp_path, *query, "unchecked", fail=True)
    assert "do-not-echo" not in error and json.loads(error)["error"] == "muse_source_not_ready"
    create(tmp_path, "sensitive", evidence="password=do-not-echo")
    error = cli(tmp_path, *query, "sensitive", fail=True)
    assert json.loads(error) == {"error": "muse_sensitive_text", "field": "evidence"}


def test_recall_prefers_cross_field_matches_over_repetition_and_respects_revision(tmp_path):
    cli(tmp_path, "memory", "intelligence", "on")
    create(tmp_path, "wan", goal="Check the hotspot", next_step="核对公网出口是否变化")
    create(tmp_path, "other", goal="The hotspot " * 30, next_step="Wait")
    create(tmp_path, "later", goal="Archive the findings", context="ready", next_step="Done")
    for task in ("wan", "other", "later"):
        cli(tmp_path, "memory", "save", task, "--task", task)
    query = ("memory", "recall", "--query", "the ＨＯＴＳＰＯＴ 公网出口")
    hits = cli(tmp_path, *query)["matches"]
    assert [m["name"] for m in hits] == ["wan", "other"]
    rev = hits[0]["revision"]
    cli(tmp_path, "memory", "save", "wan", "--task", "later", "--expect", rev)
    assert [m["name"] for m in cli(tmp_path, *query)["matches"]] == ["other"]
    error = cli(tmp_path, "memory", "export", "wan", "--expect", rev, fail=True)
    assert json.loads(error)["error"] == "memory_version_conflict"


def test_sync_keeps_preferences_local_and_hides_conflicts_until_resolution(tmp_path):
    home, peer = tmp_path / "home", tmp_path / "peer"
    home.mkdir()
    peer.mkdir()
    sync = ("memory", "sync", "release", "--folder", str(tmp_path / "room"))
    save = ("memory", "save", "release", "--task")
    query = ("memory", "recall", "--query", "Mercury")
    cli(home, "memory", "intelligence", "on")
    create(home)
    first = cli(home, *save, "source")["revision"]
    cli(home, *sync, "--init")
    assert cli(peer, *sync)["revision"] == first
    assert cli(peer, "memory", "intelligence", "status") == {"enabled": False}
    for project in (home, peer):
        create(project, "edit", context=project.name)
        cli(project, *save, "edit", "--expect", first)
    chosen = cli(peer, *sync)["revision"]
    assert cli(home, *sync)["status"] == "conflict"
    assert not cli(home, *query)["matches"]
    token = cli(home, "memory", "conflicts", "release")["token"]
    merged = cli(home, "memory", "resolve", "release", "--expect", token, "--take", chosen)
    assert cli(home, *query)["matches"][0]["revision"] == merged["revision"]
    cli(home, "memory", "forget", "release", "--expect", merged["revision"])
    assert not cli(home, *query)["matches"]


def test_lazy_load_requires_master_switch_and_matching_revision(tmp_path):
    create(tmp_path)
    save = ("memory", "save", "release", "--task")
    rev = cli(tmp_path, *save, "source")["revision"]
    query = ("memory", "recall", "--query", "Mercury rollout")
    for name in ("lazy", "validity", "gate"):
        assert feature(tmp_path, name, "status") == {"enabled": False, "effective": False}
    cli(tmp_path, "memory", "intelligence", "on")
    cli(tmp_path, *query, *load_field(rev), fail=True)
    assert feature(tmp_path, "lazy") == {"enabled": True, "effective": True}
    result = cli(tmp_path, *query)
    assert "activation" not in result and "validity" not in result["matches"][0]
    assert cli(tmp_path, *query, *load_field(rev)) == {
        "name": "release",
        "revision": rev,
        "field": "context",
        "untrusted_text": "核对断线重连后的结果",
    }
    cli(tmp_path, *query, "--load", "release", "--field", "context", fail=True)
    cli(tmp_path, "memory", "intelligence", "off")
    assert feature(tmp_path, "lazy", "status") == {"enabled": True, "effective": False}
    cli(tmp_path, *query, *load_field(rev), fail=True)
    cli(tmp_path, "memory", "intelligence", "on")
    create(tmp_path, "updated", context="changed")
    current = cli(tmp_path, *save, "updated", "--expect", rev)["revision"]
    cli(tmp_path, *query, *load_field(rev), fail=True)
    assert cli(tmp_path, *query, *load_field(current))["untrusted_text"] == "changed"
    cli(tmp_path, "memory", "forget", "release", "--expect", current)
    cli(tmp_path, *query, *load_field(current), fail=True)


def test_validity_rechecks_saved_files_before_load(tmp_path):
    cli(tmp_path, "memory", "intelligence", "on")
    feature(tmp_path, "lazy")
    feature(tmp_path, "validity")
    basis = tmp_path / "basis.txt"
    basis.write_text("first")
    create(tmp_path, files=[basis.name])
    rev = cli(tmp_path, "memory", "save", "release", "--task", "source")["revision"]
    query = ("memory", "recall", "--query", "Mercury")
    assert cli(tmp_path, *query)["matches"][0]["validity"] == "current"
    basis.write_text("other")
    cli(tmp_path, *query, *load_field(rev), fail=True)
    assert cli(tmp_path, *query)["matches"][0]["validity"] == "stale"
    basis.unlink()
    cli(tmp_path, *query, *load_field(rev), fail=True)
    assert cli(tmp_path, *query)["matches"][0]["validity"] == "stale"
    feature(tmp_path, "validity", "off")
    assert cli(tmp_path, *query, *load_field(rev))["revision"] == rev


def test_sync_requires_local_evidence_even_when_files_match(tmp_path):
    home, peer = tmp_path / "home", tmp_path / "peer"
    for project in (home, peer):
        project.mkdir()
        (project / "basis.txt").write_text("first")
        cli(project, "memory", "intelligence", "on")
        feature(project, "validity")
    create(home, files=["basis.txt"])
    rev = cli(home, "memory", "save", "release", "--task", "source")["revision"]
    sync = ("memory", "sync", "release", "--folder", str(tmp_path / "room"))
    cli(home, *sync, "--init")
    assert cli(peer, *sync)["revision"] == rev
    feature(peer, "lazy")
    query = ("memory", "recall", "--query", "Mercury")
    assert cli(peer, *query)["matches"][0]["validity"] == "unknown"
    cli(peer, *query, *load_field(rev), fail=True)
    extra = peer / "extra.txt"
    extra.write_text("second")
    anchor = ("memory", "anchor", "release", "--file", "basis.txt", "--file", extra.name)
    cli(peer, *anchor, "--expect", "0" * 64, fail=True)
    assert cli(peer, *query)["matches"][0]["validity"] == "unknown"
    cli(peer, *anchor, "--expect", rev)
    assert cli(peer, *query, *load_field(rev))["revision"] == rev
    extra.write_text("changed")
    cli(peer, *query, *load_field(rev), fail=True)
    assert cli(home, *query)["matches"][0]["validity"] == "current"

    # A stronger text match with stale evidence must not hide a usable runner-up.
    feature(peer, "gate")
    create(peer, "fallback", files=["basis.txt"])
    other = cli(peer, "memory", "save", "fallback", "--task", "fallback")["revision"]
    limited = ("memory", "recall", "--query", "release Mercury rollout", "--limit", "1")
    assert cli(peer, *limited)["activation"]["name"] == "fallback"
    assert cli(peer, *limited, *load_field(other, "fallback"))["revision"] == other


@pytest.mark.parametrize(
    "runner_up, reason",
    [(11.366, "distinct_match"), (11.367, "distinct_match"), (11.368, "ambiguous")],
)
def test_gate_ninety_percent_boundary(runner_up, reason):
    matches = [
        {"name": "first", "revision": "a", "terms": 2, "score": 12.630},
        {"name": "second", "revision": "b", "terms": 2, "score": runner_up},
    ]
    result = _activation(matches)
    assert result["reason"] == reason
    assert result["active"] == (reason == "distinct_match")


def test_gate_checks_runner_up_outside_display_limit(tmp_path):
    cli(tmp_path, "memory", "intelligence", "on")
    feature(tmp_path, "gate")
    feature(tmp_path, "lazy")
    goal = "Mercury rollout retry queue folder dispatch"
    create(tmp_path, goal=goal, evidence="pilot")
    rev = cli(tmp_path, "memory", "save", "release", "--task", "source")["revision"]
    query = ("memory", "recall", "--limit", "1", "--query")
    assert cli(tmp_path, *query, goal)["activation"]["active"]
    cli(tmp_path, *query, goal, *load_field(rev))
    cli(tmp_path, *query, "Mercury", *load_field(rev), fail=True)
    create(tmp_path, "rival", goal=goal)
    cli(tmp_path, "memory", "save", "second", "--task", "rival")
    # Exact tie, then a single low-weight evidence term gives a lead below 10%.
    for text in (goal, goal + " pilot"):
        result = cli(tmp_path, *query, text)
        assert len(result["matches"]) == 1
        assert not result["activation"]["active"] and result["activation"]["reason"]
        cli(tmp_path, *query, text, *load_field(rev), fail=True)
    feature(tmp_path, "gate", "off")
    assert cli(tmp_path, *query, goal, *load_field(rev))["revision"] == rev


def test_partial_or_unsafe_evidence_cannot_authorize_a_load(tmp_path):
    cli(tmp_path, "memory", "intelligence", "on")
    feature(tmp_path, "validity")
    feature(tmp_path, "lazy")
    spec = tmp_path / "contract.txt"
    spec.write_text("original")
    (tmp_path / "client.txt").write_text("client")
    create(tmp_path, "spec", files=[spec.name])
    create(tmp_path, files=["client.txt"], depends_on=["spec"])
    rev = cli(tmp_path, "memory", "save", "release", "--task", "source")["revision"]
    query = ("memory", "recall", "--query", "Mercury")
    assert cli(tmp_path, *query)["matches"][0]["validity"] == "unknown"
    anchor = ("memory", "anchor", "release", "--expect", rev, "--file", "client.txt", "--file")
    cli(tmp_path, *anchor, "../outside", fail=True)
    cli(tmp_path, *anchor, "missing", fail=True)
    cli(tmp_path, *anchor, spec.name)
    assert cli(tmp_path, *query, *load_field(rev))["revision"] == rev
    spec.rename(tmp_path / "moved.txt")
    spec.symlink_to("moved.txt")
    assert cli(tmp_path, *query)["matches"][0]["validity"] == "stale"
    cli(tmp_path, *query, *load_field(rev), fail=True)
    cli(tmp_path, *anchor, spec.name, fail=True)
