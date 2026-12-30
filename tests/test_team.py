"""Paired CLI sessions in isolated local projects. No device login or worker required."""

import json
import sys
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_mcp import exchange, memory_folder, memory_sync, pair, remote
from local_mcp.server import invoke
from local_mcp.store import Board


@pytest.fixture
def cli(monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        pytest.fail("Team sync cannot dispatch work or invoke an external service")

    monkeypatch.setattr(remote, "_request", forbidden)
    monkeypatch.setattr(remote, "_dispatch", forbidden)

    def call(root, *args, error=None, code=0):
        monkeypatch.setattr(sys, "argv", ["relay", "--project", str(root), *map(str, args)])
        try:
            pair.main()
        except SystemExit as exc:
            status = exc.code
        else:
            status = 0
        out, err = capsys.readouterr()
        if error:
            assert status == 2 and not out and json.loads(err)["error"] == error, err
            return None
        assert status == code and not err, err
        if "--watch" in args:
            return [json.loads(line) for line in out.splitlines()]
        return json.loads(out)

    return call


@pytest.fixture
def sites(cli, tmp_path):
    home, peer, room = (tmp_path / name for name in ("laptop", "工作站", "shared room"))
    home.mkdir()
    peer.mkdir()
    cli(home, "memory", "pair", "dev", "--folder", room, "--init")
    cli(peer, "memory", "pair", "dev", "--folder", room)
    return home, peer, room


def create(root, task, text="Current contract"):
    filename = task + ".txt"
    (root / filename).write_text(text)
    with closing(Board(root, "author")) as board:
        invoke(
            board,
            "work_create",
            {
                "task": task,
                "goal": "Check integration",
                "context": text,
                "next_step": "Check downstream",
                "files": [filename],
            },
        )


def update(root, task, text, state="open"):
    with closing(Board(root, "author")) as board:
        version = board._get(task)["version"]
        invoke(board, "work_claim", {"task": task, "version": version})
        invoke(
            board,
            "work_update",
            {
                "task": task,
                "version": version + 1,
                "context": text,
                "state": state,
                "evidence": "Checked locally",
                "next_step": "Review",
            },
        )


def sync(cli, source, destination):
    sent = cli(source, "team", "sync", "dev")
    received = cli(destination, "team", "sync", "dev")
    assert sent["revision"] == received["revision"]
    return sent["sent"], received["received"]


def verify(cli, root, task):
    return cli(root, "verify", task, sys.executable, "-I", "-c", "assert 1 + 1 == 2")


def test_team_projects_only_selected_tasks_and_never_grants_local_completion(sites, cli):
    home, peer, room = sites
    create(home, "api")
    create(home, "unsent", "Cannot leave this project")
    update(home, "api", "Stable", "done")
    proof = verify(cli, home, "api")
    pin = cli(home, "team", "track", "dev", "api")["revision"]
    assert not list(room.glob("*.json"))
    assert sync(cli, home, peer) == (1, 1)
    assert sync(cli, home, peer) == (0, 0)
    result = cli(peer, "team", "read", "dev", "api", "--expect", pin)
    assert result["phase"] == "reported_done"
    data = result["untrusted"]
    assert data["evidence"] == "Checked locally"
    assert data["check"] == {key: proof[key] for key in ("status", "input_digest", "argv_sha256")}
    cli(peer, "read", "api", error="not_found")
    cli(peer, "team", "read", "dev", "unsent", error="team_task_unknown")
    assert cli(peer, "memory", "list") == {"memories": []}
    (packet,) = room.glob("*.json")
    assert not any(s in packet.read_text() for s in ("Cannot leave", "api.txt", "assert 1"))
    (home / "api.txt").write_text("Drift")
    assert sync(cli, home, peer) == (1, 1)
    cli(peer, "team", "read", "dev", "api", "--expect", pin, error="team_revision_changed")
    result = cli(peer, "team", "read", "dev", "api")
    assert result["phase"] == "blocked" and "untrusted" not in result


def test_team_late_reply_and_revocation_with_follow(sites, cli):
    home, peer, _ = sites
    create(home, "review")
    offer = exchange.issue(home, "review")
    cli(home, "team", "track", "dev", "review")
    sync(cli, home, peer)
    assert cli(peer, "team", "read", "dev", "review")["phase"] == "waiting"
    reply = exchange.reply(home, "review", offer["id"], "Second opinion")
    sync(cli, home, peer)
    item = cli(peer, "team", "read", "dev", "review")
    assert item["phase"] == "needs_review"
    assert item["untrusted"]["reply"] == {
        "review": reply["task"],
        "status": "review",
        "text": "Second opinion",
    }
    cli(peer, "auto", "on")
    auto = ("auto", "read", "--facts", "--compact")
    before = cli(peer, *auto)
    assert "team" not in before
    cli(peer, "team", "follow", "dev")
    facts = cli(peer, *auto)
    assert facts["team"]["items"] == [{"task": "review", "phase": "needs_review"}]
    assert "Second opinion" not in json.dumps(facts)
    cli(peer, "team", "follow", "dev", "--off")
    assert cli(peer, *auto) == before
    exchange.revoke(home, "review")
    sync(cli, home, peer)
    result = cli(peer, "team", "read", "dev", "review")
    assert result["phase"] == "blocked" and "untrusted" not in result


def test_team_upstream_revision_blocks_descendants_and_requires_new_proof(sites, cli):
    home, peer, _ = sites
    create(home, "api")
    first = cli(home, "team", "track", "dev", "api")["revision"]
    sync(cli, home, peer)
    create(peer, "client")
    create(peer, "web")
    verify(cli, peer, "client")
    client = cli(peer, "team", "track", "dev", "client", "--needs", f"api={first}")
    cli(peer, "team", "track", "dev", "web", "--needs", "client=" + client["revision"])
    sync(cli, peer, home)
    old_offer = exchange.issue(peer, "client")
    update(home, "api", "Renamed response field")
    cli(home, "team", "sync", "dev")
    round_trip = cli(peer, "team", "sync", "dev")
    assert round_trip["received"] == round_trip["sent"] == 1
    current = cli(peer, "team", "read", "dev", "api")["revision"]
    changed = cli(peer, "team", "read", "dev", "client")
    assert changed["phase"] == "needs_rebase" and changed["changed"] == ["api"]
    assert "untrusted" not in changed
    web = cli(peer, "team", "read", "dev", "web")
    assert web["phase"] == "blocked" and web["blocked_by"] == ["client"]
    rebase = ("team", "rebase", "dev", "client", "--expect", changed["revision"])
    cli(peer, *rebase, error="team_dependency_changed")
    cli(peer, *rebase, "--needs", f"api={first}", error="team_dependency_changed")
    rebased = cli(peer, *rebase, "--needs", f"api={current}")
    assert rebased["phase"] == "blocked"
    cli(peer, *rebase, "--needs", f"api={current}", error="team_revision_changed")
    exchange.reply(peer, "client", old_offer["id"], "Late answer for old API")
    verify(cli, peer, "client")
    sync(cli, peer, home)
    client = cli(home, "team", "read", "dev", "client")
    assert client["phase"] == "ready" and "reply" not in client["untrusted"]
    assert cli(home, "team", "read", "dev", "web")["phase"] == "needs_rebase"


def test_team_conflicting_writers_preserve_both_branches(sites, cli):
    home, peer, _ = sites
    pins = set()
    for root, text in [(home, "first"), (peer, "second")]:
        create(root, "same", text)
        pins.add(cli(root, "team", "track", "dev", "same")["revision"])
    cli(home, "team", "sync", "dev")
    for root in (peer, home):
        assert cli(root, "team", "sync", "dev", code=1)["status"] == "conflict"
        result = cli(root, "team", "read", "dev", "same")
        assert result["phase"] == "conflict" and set(result["branches"]) == pins
        assert "untrusted" not in result


def test_team_private_and_untracked_work_are_withheld(sites, cli):
    home, peer, room = sites
    create(home, "private", "Not for sharing")
    cli(home, "queue", "add", "private", "--intent", "private")
    cli(home, "team", "track", "dev", "private", error="team_task_not_shareable")
    create(home, "public")
    pin = cli(home, "team", "track", "dev", "public")["revision"]
    sync(cli, home, peer)
    cli(
        home,
        "team",
        "untrack",
        "dev",
        "public",
        "--expect",
        "0" * 64,
        error="team_revision_changed",
    )
    cli(home, "team", "untrack", "dev", "public", "--expect", pin)
    update(home, "public", "Stop sharing")
    sync(cli, home, peer)
    result = cli(peer, "team", "read", "dev", "public")
    assert result["phase"] == "blocked" and "untrusted" not in result
    assert all(
        "Not for sharing" not in f.read_text() and "Stop sharing" not in f.read_text()
        for f in room.glob("*.json")
    )


def test_team_missing_and_duplicate_dependencies_are_rejected(sites, cli):
    home, _, _ = sites
    create(home, "consumer")
    create(home, "api")
    track = ("team", "track", "dev", "consumer")
    cli(home, *track, "--needs", "missing=" + "a" * 64, error="team_dependency_changed")
    pin = cli(home, "team", "track", "dev", "api")["revision"]
    needs = ("--needs", "api=" + pin)
    cli(home, *track, *needs, *needs, error="invalid_dependencies")
    assert cli(home, *track, *needs)["phase"] == "ready"


def test_team_replaced_channel_and_offline_recovery(sites, cli, tmp_path):
    home, peer, room = sites
    create(home, "api")
    cli(home, "team", "track", "dev", "api")
    original = room.rename(tmp_path / "offline")
    cli(home, "team", "sync", "dev", error="folder_unavailable")
    update(home, "api", "Last local edit")
    cli(home, "memory", "pair", "other", "--folder", room, "--init")
    cli(home, "team", "sync", "dev", error="memory_channel_changed")
    assert not list(room.glob("*.json"))
    room.rename(tmp_path / "replacement")
    original.rename(room)
    assert sync(cli, home, peer) == (1, 1)
    assert cli(peer, "team", "read", "dev", "api")["untrusted"]["context"] == "Last local edit"


def test_team_pairing_is_explicit(sites, cli):
    home, _, _ = sites
    cli(home, "team", "list", "unknown", error="memory_not_paired")
    cli(home, "team", "sync", "relay-current", error="team_dedicated_pair_required")


def test_team_watch_recovers_without_restarting(sites, cli, tmp_path, monkeypatch):
    home, peer, room = sites
    create(home, "api")
    cli(home, "team", "track", "dev", "api")
    original = room.rename(tmp_path / "offline")
    elapsed = 0

    def reconnect(delay):
        nonlocal elapsed
        elapsed += delay
        update(home, "api", "Latest version before reconnect")
        original.rename(room)

    clock = SimpleNamespace(monotonic=lambda: elapsed, sleep=reconnect)
    monkeypatch.setattr(memory_sync, "time", clock)
    events = cli(home, "team", "sync", "dev", "--watch", "1")
    assert [e["status"] for e in events] == ["offline", "current"]
    assert cli(peer, "team", "sync", "dev")["received"] == 1
    item = cli(peer, "team", "read", "dev", "api")
    assert item["untrusted"]["context"] == "Latest version before reconnect"


def test_team_plan_keeps_unrelated_work_out_and_waits_for_transitive_input(sites, cli):
    api, client, _ = sites
    create(api, "orders")
    old = cli(api, "team", "track", "dev", "orders")["revision"]
    sync(cli, api, client)
    for name in ("web", "deploy", "billing"):
        create(client, name)
    web = cli(client, "team", "track", "dev", "web", "--needs", "orders=" + old)
    cli(client, "team", "track", "dev", "deploy", "--needs", "web=" + web["revision"])
    cli(client, "team", "track", "dev", "billing")
    sync(cli, client, api)
    update(api, "orders", "Now returns null")
    sync(cli, api, client)
    assert not cli(api, "team", "plan", "dev")["items"]
    wait, adapt = cli(client, "team", "plan", "dev")["items"]
    assert (wait["task"], wait["action"], wait["blocked_by"]) == ("deploy", "wait", ["web"])
    latest = cli(client, "team", "read", "dev", "orders")["revision"]
    assert adapt == {
        "task": "web",
        "revision": web["revision"],
        "action": "adapt",
        "inputs": {"orders": latest},
        "changed": ["orders"],
    }
    cli(
        client,
        "team",
        "rebase",
        "dev",
        "web",
        "--expect",
        adapt["revision"],
        "--needs",
        "orders=" + latest,
    )
    assert cli(client, "team", "plan", "dev")["items"][1]["action"] == "check_inputs"
    verify(cli, client, "web")
    todo = cli(client, "team", "plan", "dev")["items"]
    assert [(i["task"], i["action"]) for i in todo] == [("deploy", "adapt")]


def test_auto_index_flags_remote_failures_without_exposing_task_text(sites, cli):
    home, peer, _ = sites
    create(home, "broken", "hidden from the index")
    cli(home, "team", "track", "dev", "broken")
    cli(home, "verify", "broken", sys.executable, "-I", "-c", "raise SystemExit(1)", code=1)
    sync(cli, home, peer)
    assert cli(home, "team", "plan", "dev")["items"][0]["action"] == "inspect_failure"
    cli(peer, "auto", "on")
    cli(peer, "team", "follow", "dev")
    report = cli(peer, "auto", "read", "--facts", "--compact")
    assert report["team"]["items"] == [{"task": "broken", "phase": "blocked"}]
    assert "hidden from the index" not in json.dumps(report)
    assert cli(peer, "team", "read", "dev", "broken")["reported_check"] == "failed"


def test_team_rechecks_each_task_before_publishing(sites, cli, monkeypatch):
    home, peer, room = sites
    for task in ("api", "client"):
        create(home, task)
        cli(home, "team", "track", "dev", task)
    put = memory_folder._Folder.put
    sent = []

    def interleaved_put(box, name, revision, data):
        packet = json.loads(data)
        sent.append((packet["task"], packet["context"]))
        created = put(box, name, revision, data)
        if packet["task"] == "api":
            update(home, "client", "Updated while publishing")
        return created

    monkeypatch.setattr(memory_folder._Folder, "put", interleaved_put)
    cli(home, "team", "sync", "dev", error="memory_sync_retry")
    assert sent == [("api", "Current contract")]
    assert len(list(room.glob("*.json"))) == 1
    assert sync(cli, home, peer) == (1, 2)
    assert sent[1:] == [("client", "Updated while publishing")]
    item = cli(peer, "team", "read", "dev", "client")
    assert item["untrusted"]["context"] == "Updated while publishing"


def test_reviewed_here_tracks_local_files_without_promoting_a_dependency(sites, cli):
    home, peer, room = sites
    create(home, "service")
    offer = exchange.issue(home, "service")
    exchange.reply(home, "service", offer["id"], "Check both response forms")
    pin = cli(home, "team", "track", "dev", "service")["revision"]
    sync(cli, home, peer)
    cli(peer, "auto", "on")
    cli(peer, "team", "follow", "dev")
    auto = ("auto", "read", "--facts", "--compact")
    mark = ("team", "reviewed", "dev", "service", "--expect")
    cli(peer, *mark, "0" * 64, "--files", "client.py", error="team_revision_changed")
    cli(peer, *mark, pin, "--files", "client.py", error="missing_completion_file")
    file = peer / "client.py"
    file.write_text("checked")
    cli(peer, *mark, pin, "--files", "client.py", "CLIENT.py", error="completion_files_required")
    assert cli(peer, *mark, pin, "--files", "client.py")["reviewed_here"]
    assert not cli(peer, "team", "plan", "dev")["items"]
    summary = cli(peer, *auto)["team"]
    assert not summary["items"] and summary["reviewed_here"] == 1
    assert "skip tests" in cli(peer, "team", "plan", "dev")["hint"]
    assert sync(cli, peer, home) == (0, 0)
    assert cli(home, "team", "plan", "dev")["items"][0]["action"] == "review"
    assert "client.py" not in next(room.glob("*.json")).read_text()
    create(peer, "web")
    cli(
        peer,
        "team",
        "track",
        "dev",
        "web",
        "--needs",
        "service=" + pin,
        error="team_dependency_changed",
    )
    file.write_text("drifted")
    assert cli(peer, "team", "plan", "dev")["items"][0]["action"] == "review"
    file.unlink()
    file.symlink_to(peer / "web.txt")
    assert cli(peer, *auto)["team"]["items"][0]["phase"] == "needs_review"
    file.unlink()
    file.write_text("checked")
    assert not cli(peer, "team", "plan", "dev")["items"]
    verify(cli, home, "service")
    sync(cli, home, peer)
    assert cli(peer, "team", "plan", "dev")["items"][0]["action"] == "review"
    cli(peer, *mark, pin, "--files", "client.py", error="team_revision_changed")
    exchange.revoke(home, "service")
    sync(cli, home, peer)
    latest = cli(peer, "team", "read", "dev", "service")
    cli(peer, *mark, latest["revision"], "--files", "client.py", error="team_review_unavailable")
