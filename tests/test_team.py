"""Paired CLI sessions in isolated local projects. No device login or worker required."""

import io
import json
import sys
from contextlib import closing
from types import SimpleNamespace

import pytest

from local_mcp import exchange, memory_folder, memory_sync, pair, remote, team_mcp
from local_mcp.server import invoke
from local_mcp.store import Board, Problem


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
    call = team_mcp.Assignment(client, "dev", "web", allow_adapt=True)
    plan = call("team_plan", {})
    assert plan["action"] == "inspect_contract"
    assert plan["compatibility"]["orders"]["reasons"] == ["missing_contract"]
    with pytest.raises(Problem, match="team_plan_required"):
        call("team_rebase", {})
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


def interface(*, semantics="orders_v1", cursor="string", **fields):
    return {
        "semantics": semantics,
        "request": {"fields": {}, "required": [], "extra": False},
        "response": {
            "fields": {"cursor": cursor, **fields},
            "required": ["cursor"],
            "extra": False,
        },
    }


def declare(root, task, body):
    """Change only the registered file. Keep both schema and path out of shared prose."""
    with closing(Board(root, "author")) as board:
        version = board._get(task)["version"]
        invoke(board, "work_claim", {"task": task, "version": version})
        (root / (task + ".txt")).write_text(body if isinstance(body, str) else json.dumps(body))
        view = invoke(board, "work_read", {"task": task})
        invoke(
            board,
            "work_update",
            {
                "task": task,
                "version": view["version"],
                "state": "open",
                "observed": view["observed"],
                "context": "Current schema",
                "next_step": "Check consumers",
            },
        )


@pytest.fixture
def linked_orders(sites, cli):
    api, client, _ = sites
    create(api, "orders")
    declare(api, "orders", interface())
    source = cli(api, "team", "track", "dev", "orders", "--provides", "orders.txt")
    sync(cli, api, client)
    create(client, "web")
    accepted = interface()
    accepted["response"]["extra"] = True
    declare(client, "web", accepted)
    web = cli(
        client,
        "team",
        "track",
        "dev",
        "web",
        "--needs",
        "orders=" + source["revision"],
        "--accepts",
        "orders=web.txt",
    )
    create(client, "release")
    cli(client, "team", "track", "dev", "release", "--needs", "web=" + web["revision"])
    sync(cli, client, api)
    return source["revision"], web["revision"]


def test_compatible_new_field_requires_proof_then_keeps_old_pin(sites, cli, linked_orders):
    api, client, room = sites
    original, web = linked_orders
    declare(api, "orders", interface(total="integer"))
    sync(cli, api, client)
    wait, adapt = cli(client, "team", "plan", "dev")["items"]
    assert wait["blocked_by"] == ["web"]
    assert adapt["action"] == "inspect_contract"
    assert adapt["compatibility"]["orders"] == {
        "status": "unknown",
        "reasons": ["unverified_provider"],
    }
    verify(cli, api, "orders")
    sync(cli, api, client)
    for root in (client, api):
        assert not cli(root, "team", "plan", "dev")["items"]
        current = cli(root, "team", "read", "dev", "orders")
        assert current["revision"] != original
        assert current["untrusted"]["interface"]["provides"] == interface(total="integer")
        item = cli(root, "team", "read", "dev", "web", "--expect", web)
        assert item["phase"] == "ready" and item["needs"] == {"orders": original}
        assert item["compatibility"]["orders"] == {"status": "compatible", "reasons": []}
        assert cli(root, "team", "read", "dev", "release")["phase"] == "ready"
    payloads = "".join(path.read_text() for path in room.glob("*.json"))
    assert "orders.txt" not in payloads and "web.txt" not in payloads


@pytest.mark.parametrize(
    ("change", "status", "reason"),
    [
        (interface(cursor="string?"), "breaking", "response.cursor string? -> string"),
        (interface(semantics="orders_v2"), "unknown", "semantics_changed"),
    ],
)
def test_change_holds_release_until_consumer_adapts_and_rechecks(
    sites, cli, linked_orders, change, status, reason
):
    api, client, _ = sites
    declare(api, "orders", change)
    verify(cli, api, "orders")
    sync(cli, api, client)
    wait, adapt = cli(client, "team", "plan", "dev")["items"]
    assert wait["task"] == "release" and wait["action"] == "wait"
    assert adapt["task"] == "web"
    assert adapt["action"] == ("inspect_contract" if status == "unknown" else "adapt")
    assert adapt["compatibility"]["orders"] == {"status": status, "reasons": [reason]}
    assert "untrusted" not in cli(api, "team", "read", "dev", "web")
    cli(
        client,
        "team",
        "rebase",
        "dev",
        "web",
        "--expect",
        adapt["revision"],
        "--needs",
        "orders=" + adapt["inputs"]["orders"],
    )
    # A new pin and even passing tests cannot repair an incompatible declaration.
    verify(cli, client, "web")
    assert cli(client, "team", "read", "dev", "web")["phase"] == "needs_rebase"
    declare(client, "web", change)
    assert cli(client, "team", "read", "dev", "web")["phase"] == "blocked"
    verify(cli, client, "web")
    sync(cli, client, api)
    assert cli(api, "team", "read", "dev", "web")["phase"] == "ready"
    (release,) = cli(client, "team", "plan", "dev")["items"]
    assert release["action"] == "adapt" and release["changed"] == ["web"]
    cli(
        client,
        "team",
        "rebase",
        "dev",
        "release",
        "--expect",
        release["revision"],
        "--needs",
        "web=" + release["inputs"]["web"],
    )
    verify(cli, client, "release")
    sync(cli, client, api)
    assert cli(api, "team", "read", "dev", "release")["phase"] == "ready"


def test_invalid_contract_registration_rolls_back(sites, cli):
    home, _, _ = sites
    create(home, "api")
    (home / "other.txt").write_text(json.dumps(interface()))
    track = ("team", "track", "dev", "api")
    cli(home, *track, "--provides", "other.txt", error="team_contract_not_registered")
    cli(home, *track, "--accepts", "other=api.txt", error="invalid_dependencies")
    for bad in (
        '{"semantics":"duplicate",' + json.dumps(interface())[1:],
        interface() | {"example": "private"},
        " " * 16385 + json.dumps(interface()),
    ):
        declare(home, "api", bad)
        cli(home, *track, "--provides", "api.txt", error="invalid_team_contract")
    assert not cli(home, "team", "list", "dev")["items"]
    declare(home, "api", interface())
    assert cli(home, *track, "--provides", "api.txt")["phase"] == "ready"


@pytest.mark.parametrize("checkpointed", [True, False])
def test_unsafe_edit_withdraws_declared_shape_and_holds_consumers(
    sites, cli, linked_orders, checkpointed
):
    api, client, room = sites
    private = interface() | {"example": "not-for-peers"}
    if checkpointed:
        declare(api, "orders", private)
    else:
        (api / "orders.txt").write_text(json.dumps(private))
    sync(cli, api, client)
    item = cli(client, "team", "read", "dev", "orders")
    assert item["phase"] == "blocked" and "untrusted" not in item
    assert cli(client, "team", "read", "dev", "web")["blocked_by"] == ["orders"]
    assert cli(client, "team", "read", "dev", "release")["blocked_by"] == ["web"]
    packets = [json.loads(path.read_text()) for path in room.glob("*.json")]
    (current,) = [row for row in packets if row["revision"] == item["revision"]]
    assert "interface" not in current and "not-for-peers" not in json.dumps(packets)


@pytest.fixture
def assigned_orders(sites, cli, linked_orders):
    api, client, _ = sites
    declare(api, "orders", interface(cursor="string?"))
    verify(cli, api, "orders")
    sync(cli, api, client)
    return team_mcp.Assignment(client, "dev", "web", allow_adapt=True)


def host_options(confirm=None):
    return SimpleNamespace(name="dev", task="web", allow_adapt=True, confirm=confirm)


@pytest.mark.parametrize(
    "allow,confirm", [(False, False), (True, False), (False, True), (True, True)]
)
def test_team_serve_scopes_stdio_to_one_task_and_explicit_tools(
    sites, assigned_orders, monkeypatch, capsys, allow, confirm
):
    _, client, _ = sites
    adapt = allow and confirm
    preview = team_mcp._HostAssignment(client, host_options())("team_plan", {})
    messages = [
        {"method": "tools/list"},
        {"method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"method": "tools/list"},
        {"method": "tools/call", "params": {"name": "team_rebase"}},
        {"method": "tools/call", "params": {"name": "team_plan", "arguments": {"task": "release"}}},
        {"method": "tools/call", "params": {"name": "team_plan"}},
        {"method": "tools/call", "params": {"name": "work_read", "arguments": {"task": "release"}}},
    ]
    if adapt:
        messages.append({"method": "tools/call", "params": {"name": "team_rebase"}})
    wire = "".join(
        json.dumps({"jsonrpc": "2.0", "id": i, **m}) + "\n" for i, m in enumerate(messages)
    )
    argv = ["relay", "--project", str(client), "team", "serve", "dev", "web"]
    if allow:
        argv.append("--allow-adapt")
    if confirm:
        argv.extend(["--confirm", preview["expect"]])
    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(wire.encode())))
    with pytest.raises(SystemExit) as stop:
        pair.main()
    assert stop.value.code == 0
    out, err = capsys.readouterr()
    assert not err
    responses = [json.loads(line) for line in out.splitlines()]
    assert [r["id"] for r in responses] == list(range(len(messages)))
    assert responses[0]["error"]["code"] == -32002
    assert responses[1]["result"]["serverInfo"]["name"] == "relay_team"
    tools = responses[2]["result"]["tools"]
    assert [t["name"] for t in tools] == (
        ["team_plan", "team_rebase", "team_finish"] if adapt else ["team_plan"]
    )
    assert all(not t["inputSchema"]["additionalProperties"] for t in tools)
    errors = [r["result"]["isError"] for r in responses[3:7]]
    assert errors == [True, True, False, True]
    rebase, scope, plan, other = [
        json.loads(r["result"]["content"][0]["text"]) for r in responses[3:7]
    ]
    assert rebase["error"] == ("team_plan_required" if adapt else "unknown_tool")
    assert scope["error"] == "invalid_arguments" and other["error"] == "unknown_tool"
    assert plan["task"] == "web"
    if adapt:
        assert plan["action"] == "adapt"
    else:
        assert plan["action"] == "awaiting_confirmation" and plan["expect"] == preview["expect"]
    assert set(plan["untrusted_inputs"]) == {"orders"}
    assert plan["untrusted_inputs"]["orders"]["provides"] == interface(cursor="string?")
    assert "release" not in json.dumps(plan) and "web.txt" not in out
    if adapt:
        assert json.loads(responses[-1]["result"]["content"][0]["text"])["claimed"]
    with closing(Board(client, "observer")) as board:
        web = invoke(board, "work_read", {"task": "web"})
        assert web["state"] == "open" and web["owner"] is None
        assert web["action"] == ("work_release" if adapt else "work_update")


def test_assignment_refuses_stale_inputs_before_claim_and_finish(sites, cli, assigned_orders):
    api, client, _ = sites
    call = assigned_orders
    assert call("team_plan", {})["action"] == "adapt"
    declare(api, "orders", interface(cursor="string?", total="integer"))
    sync(cli, api, client)
    with pytest.raises(Problem, match="team_dependency_changed"):
        call("team_rebase", {})
    plan = call("team_plan", {})
    assert plan["action"] == "inspect_contract"
    assert plan["compatibility"]["orders"]["reasons"] == ["unverified_provider"]
    verify(cli, api, "orders")
    sync(cli, api, client)
    assert call("team_plan", {})["untrusted_inputs"]["orders"]["context"] == "Current schema"
    assert call("team_rebase", {})["claimed"]
    (client / "web.txt").write_text(json.dumps(interface(cursor="string?")))
    verify(cli, client, "web")
    sync(cli, client, api)
    update(api, "orders", "Another change")
    sync(cli, api, client)
    with pytest.raises(Problem, match="team_dependency_changed"):
        call("team_finish", {"summary": "Handled nullable cursors"})
    assert cli(client, "read", "web")["state"] == "active"


def test_assignment_requires_current_verified_compatible_edits(sites, cli, assigned_orders):
    api, client, _ = sites
    call = assigned_orders
    summary = {"summary": "Handled nullable cursors"}
    update(client, "web", "Reviewed previous interface", state="done")
    with closing(Board(client, "observer")) as board, pytest.raises(Problem, match="already_done"):
        invoke(board, "work_claim", {"task": "web", "version": board._get("web")["version"]})
    with pytest.raises(Problem, match="team_claim_required"):
        call("team_finish", summary)
    with pytest.raises(Problem, match="invalid_arguments"):
        call("team_finish", summary | {"command": "test"})
    verify(cli, client, "web")
    call("team_plan", {})
    assert call("team_rebase", {})["claimed"]
    with pytest.raises(Problem, match="team_plan_required"):
        call("team_rebase", {})
    with pytest.raises(Problem, match="verification_required"):
        call("team_finish", summary)
    verify(cli, client, "web")
    with pytest.raises(Problem, match="team_result_not_ready"):
        call("team_finish", summary)
    path = client / "web.txt"
    path.write_text(json.dumps(interface(cursor="string?")))
    cli(client, "verify", "web", sys.executable, "-I", "-c", "raise SystemExit(1)", code=1)
    with pytest.raises(Problem, match="verification_required"):
        call("team_finish", summary)
    verify(cli, client, "web")
    path.write_text(path.read_text() + "\n")
    with pytest.raises(Problem, match="verification_required"):
        call("team_finish", summary)
    proof = verify(cli, client, "web")
    with pytest.raises(Problem, match="team_result_not_ready"):
        call("team_finish", {"summary": "See src/private.py"})
    assert cli(client, "read", "web")["state"] == "active"
    done = call("team_finish", summary)
    assert done["phase"] == "reported_done" and done["check"] == "passed"
    assert done["input_digest"] == proof["input_digest"]
    with pytest.raises(Problem, match="team_claim_required"):
        call("team_finish", summary)
    sync(cli, client, api)
    received = cli(api, "team", "read", "dev", "web", "--expect", done["revision"])
    assert received["phase"] == "reported_done"
    assert received["untrusted"]["context"] == summary["summary"]
    assert received["untrusted"]["check"]["input_digest"] == proof["input_digest"]


@pytest.fixture
def interrupted_orders(sites, cli, assigned_orders, monkeypatch):
    api, client, _ = sites
    path = client / "web.txt"

    def disconnect(name, instructions, tools, call):
        assert call("team_plan", {})["action"] == "adapt"
        assert call("team_rebase", {})["claimed"]
        path.write_text(json.dumps(interface(cursor="string?")))
        verify(cli, client, "web")
        # EOF before a finish should release the lease without publishing these edits.

    monkeypatch.setattr(team_mcp.server, "serve_tools", disconnect)
    preview = team_mcp._HostAssignment(client, host_options())("team_plan", {})
    team_mcp.serve(client, host_options(preview["expect"]))
    assert cli(client, "read", "web")["state"] == "open"
    sync(cli, client, api)
    remote = cli(api, "team", "read", "dev", "web")
    assert remote["phase"] == "blocked" and "untrusted" not in remote
    return team_mcp.Assignment(client, "dev", "web", allow_adapt=True)


def test_host_rechecks_interrupted_edits_and_requires_new_confirmation(
    sites, cli, interrupted_orders
):
    _, client, _ = sites
    pending = team_mcp._HostAssignment(client, host_options())("team_plan", {})
    assert pending["resume"] and pending["action"] == "awaiting_confirmation"
    opts = host_options(pending["expect"])
    call = team_mcp._HostAssignment(client, opts)
    assert call("team_plan", {})["action"] == "adapt"
    path = client / "web.txt"
    path.write_text(path.read_text() + "\n")
    with pytest.raises(Problem, match="team_confirmation_changed"):
        call("team_rebase", {})
    changed = call("team_plan", {})
    assert changed["action"] == "awaiting_confirmation" and changed["expect"] != opts.confirm
    with pytest.raises(Problem, match="team_plan_required"):
        call("team_rebase", {})
    assert cli(client, "read", "web")["state"] == "open"
    fresh = team_mcp._HostAssignment(client, host_options(changed["expect"]))
    assert fresh("team_plan", {})["resume"] and fresh("team_rebase", {})["claimed"]
    fresh.release()


def test_host_confirmation_does_not_follow_a_new_upstream_revision(sites, cli, assigned_orders):
    api, client, _ = sites
    pending = team_mcp._HostAssignment(client, host_options())("team_plan", {})
    declare(api, "orders", interface(cursor="string?", total="integer"))
    verify(cli, api, "orders")
    sync(cli, api, client)
    call = team_mcp._HostAssignment(client, host_options(pending["expect"]))
    changed = call("team_plan", {})
    assert changed["action"] == "awaiting_confirmation" and changed["expect"] != pending["expect"]
    with pytest.raises(Problem, match="invalid_arguments"):
        call("team_rebase", {"confirm": changed["expect"]})
    with pytest.raises(Problem, match="team_plan_required"):
        call("team_rebase", {})


def test_interrupted_team_edit_requires_reclaim_and_new_proof(sites, cli, interrupted_orders):
    api, client, _ = sites
    call = interrupted_orders
    plan = call("team_plan", {})
    assert plan["action"] == "adapt" and plan["resume"] and plan["hint"]
    assert plan["untrusted_inputs"]["orders"]["provides"] == interface(cursor="string?")
    assert call("team_rebase", {})["claimed"]
    summary = {"summary": "Accepted nullable cursor"}
    with pytest.raises(Problem, match="verification_required"):
        call("team_finish", summary)
    proof = verify(cli, client, "web")
    done = call("team_finish", summary)
    sync(cli, client, api)
    result = cli(api, "team", "read", "dev", "web", "--expect", done["revision"])
    assert result["phase"] == "reported_done"
    assert result["untrusted"]["check"]["input_digest"] == proof["input_digest"]
    assert call("team_plan", {})["action"] == "skip"


@pytest.mark.parametrize("change", ["drift", "upstream", "deleted"])
def test_interrupted_claim_rechecks_local_files_and_dependency_pins(
    sites, cli, interrupted_orders, change
):
    api, client, _ = sites
    call = interrupted_orders
    assert call("team_plan", {})["resume"]
    path = client / "web.txt"
    if change == "upstream":
        declare(api, "orders", interface(semantics="orders_v2"))
        verify(cli, api, "orders")
        sync(cli, api, client)
    elif change == "deleted":
        path.unlink()
    else:
        path.write_text(path.read_text() + "\n")
    with pytest.raises(Problem, match="team_revision_changed"):
        call("team_rebase", {})
    assert cli(client, "read", "web")["state"] == "open"
    fresh = call("team_plan", {})
    if change == "drift":
        assert fresh["resume"]
    else:
        assert fresh["phase"] == "blocked" and "untrusted_inputs" not in fresh
        with pytest.raises(Problem, match="team_plan_required"):
            call("team_rebase", {})


@pytest.mark.parametrize(
    ("semantics", "proof", "action", "reasons"),
    [
        ("orders_v1", True, "skip", []),
        ("orders_v1", False, "inspect_contract", ["unverified_provider"]),
        ("orders_v2", True, "inspect_contract", ["semantics_changed"]),
    ],
)
def test_compatible_or_unknown_replan_clears_prior_permission_to_claim(
    sites, cli, assigned_orders, semantics, proof, action, reasons
):
    api, client, _ = sites
    call = assigned_orders
    assert call("team_plan", {})["action"] == "adapt"
    declare(api, "orders", interface(semantics=semantics, total="integer"))
    if proof:
        verify(cli, api, "orders")
    sync(cli, api, client)
    plan = call("team_plan", {})
    assert plan["action"] == action and plan["hint"]
    assert plan["compatibility"]["orders"]["reasons"] == reasons
    assert "untrusted_inputs" not in plan
    with pytest.raises(Problem, match="team_plan_required"):
        call("team_rebase", {})
    assert cli(client, "read", "web")["state"] == "open"
