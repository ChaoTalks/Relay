"""Contract discovery against real paired project snapshots, without network access."""

import json
from contextlib import closing
from types import SimpleNamespace

import pytest
import test_team as paired
from test_team import create, declare, interface, sync, verify

from local_mcp import team_discover
from local_mcp.server import invoke
from local_mcp.store import Board, Problem

cli, sites = paired.cli, paired.sites


def provider(cli, root, task="orders", *, checked=True, **kwargs):
    create(root, task)
    declare(root, task, interface(**kwargs))
    if checked:
        verify(cli, root, task)
    return cli(root, "team", "track", "dev", task, "--provides", f"{task}.txt")["revision"]


def consumer(root, *contracts):
    (root / "contracts").mkdir()
    files = {"manifest.json": {"token": "never publish this"}}
    files.update({f"contracts/private{i}.json": item for i, item in enumerate(contracts)})
    for path, doc in files.items():
        (root / path).write_text(json.dumps(doc))
    with closing(Board(root, "author")) as board:
        invoke(
            board,
            "work_create",
            {
                "task": "web",
                "goal": "Support new services",
                "context": "Client",
                "next_step": "Run tests",
                "files": list(files),
            },
        )


def discover(root, *, apply=False):
    return team_discover.run(root, SimpleNamespace(name="dev", task="web", apply=apply))


def test_preview_then_bind_two_services_including_initial_breakage(cli, sites):
    api, client, room = sites
    orders = provider(cli, api)
    tax = provider(cli, api, "tax", semantics="tax_v1", cursor="integer")
    consumer(client, interface(), interface(semantics="tax_v1"))
    cli(api, "team", "sync", "dev")
    assert discover(client, apply=True)["unresolved"] == {
        "orders_v1": "missing",
        "tax_v1": "missing",
    }
    cli(client, "team", "sync", "dev")
    preview = discover(client)
    assert preview["matches"] == {"orders": orders, "tax": tax}
    assert preview["compatibility"] == {"orders": "compatible", "tax": "breaking"}
    assert not preview["applied"]
    cli(client, "team", "read", "dev", "web", error="team_task_unknown")
    applied = discover(client, apply=True)
    assert applied["applied"] and applied["phase"] == "needs_rebase"
    with pytest.raises(Problem, match="team_task_exists"):
        discover(client, apply=True)
    assert cli(client, "team", "plan", "dev")["items"][0]["changed"] == ["tax"]
    cli(api, "team", "read", "dev", "web", error="team_task_unknown")
    sync(cli, client, api)
    report = cli(api, "team", "read", "dev", "web", "--expect", applied["revision"])
    assert report["needs"] == preview["matches"]
    payloads = json.dumps(applied) + "".join(path.read_text() for path in room.glob("*.json"))
    for secret in ("private0.json", "manifest.json", "never publish this"):
        assert secret not in payloads


def test_unverified_or_ambiguous_providers_never_partially_bind(cli, sites):
    api, client, _ = sites
    provider(cli, api)
    provider(cli, api, "old", checked=False)
    provider(cli, api, "prices", semantics="price_v1", checked=False)
    pin = provider(cli, api, "tax", semantics="tax_v1")
    sync(cli, api, client)
    consumer(client, interface(), interface(semantics="price_v1"), interface(semantics="tax_v1"))
    result = discover(client, apply=True)
    assert result["matches"] == {"tax": pin}
    assert result["ambiguous"] == {"orders_v1": ["old", "orders"]}
    assert result["unresolved"] == {"price_v1": "unverified"}
    assert not result["applied"]
    cli(client, "team", "read", "dev", "web", error="team_task_unknown")


def test_local_provider_drift_invalidates_preview_before_apply(cli, sites):
    _, client, _ = sites
    provider(cli, client)
    consumer(client, interface())
    assert discover(client)["matches"]
    (client / "orders.txt").write_text("{}")
    result = discover(client, apply=True)
    assert not result["applied"] and result["unresolved"]
    cli(client, "team", "read", "dev", "web", error="team_task_unknown")


@pytest.mark.parametrize(
    "contracts, error",
    [
        ([], "team_contract_not_found"),
        ([interface(), interface()], "invalid_dependencies"),
        (
            [interface(), interface(semantics="tax_v1") | {"example": "sensitive"}],
            "invalid_team_contract",
        ),
    ],
)
def test_no_matching_files_duplicates_and_invalid_shapes_fail_closed(cli, sites, contracts, error):
    api, client, _ = sites
    provider(cli, api)
    sync(cli, api, client)
    consumer(client, *contracts)
    with pytest.raises(Problem, match=error):
        discover(client, apply=True)
    cli(client, "team", "read", "dev", "web", error="team_task_unknown")


def test_forked_provider_is_never_selected(cli, sites):
    api, client, _ = sites
    provider(cli, api)
    provider(cli, client, cursor="integer")
    cli(api, "team", "sync", "dev")
    cli(client, "team", "sync", "dev", code=1)
    consumer(client, interface())
    result = discover(client, apply=True)
    assert not result["applied"] and result["unresolved"] == {"orders_v1": "conflict"}


def test_provider_needing_rebase_cannot_be_selected_even_with_passing_check(cli, sites):
    api, client, _ = sites
    create(api, "db")
    pin = cli(api, "team", "track", "dev", "db")["revision"]
    create(api, "orders")
    declare(api, "orders", interface())
    verify(cli, api, "orders")
    cli(api, "team", "track", "dev", "orders", "--provides", "orders.txt", "--needs", f"db={pin}")
    paired.update(api, "db", "Change index")
    sync(cli, api, client)
    consumer(client, interface())
    result = discover(client, apply=True)
    assert not result["applied"] and result["unresolved"] == {"orders_v1": "not_ready"}


def test_preview_does_not_authorize_changed_or_private_tasks(cli, sites):
    api, client, _ = sites
    provider(cli, api)
    sync(cli, api, client)
    consumer(client, interface())
    assert discover(client)["matches"]
    file = client / "contracts/private0.json"
    file.write_text(json.dumps(interface(cursor="number")))
    with pytest.raises(Problem, match="invalid_team_contract"):
        discover(client, apply=True)
    file.write_text(json.dumps(interface()))
    cli(client, "queue", "add", "web", "--intent", "private")
    with pytest.raises(Problem, match="team_task_not_shareable"):
        discover(client, apply=True)
    cli(client, "team", "read", "dev", "web", error="team_task_unknown")
