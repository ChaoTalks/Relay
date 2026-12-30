"""A provider can change the business rule while keeping both JSON shapes intact."""

import json
import sys

import pytest
import test_team as paired
from test_team import create, declare, interface, sync, verify
from test_team_discover import consumer

from local_mcp.store import Problem
from local_mcp.team_contract import compare, validate

cli, sites = paired.cli, paired.sites


@pytest.mark.parametrize("bad", [True, False, 0, -1, 2**53, 1.0, "1", None, [], {}])
def test_behavior_requires_a_positive_json_safe_integer(bad):
    with pytest.raises(Problem, match="invalid_team_contract"):
        validate(interface() | {"behavior": bad})


def test_behavior_does_not_mask_shape_changes_or_authorize_downgrades():
    old = interface() | {"behavior": 1}
    new = interface(cursor="string?") | {"behavior": 2**53 - 1}
    assert compare(new, new) == {"status": "compatible", "reasons": []}
    assert compare(new, old) == {
        "status": "breaking",
        "reasons": ["response.cursor string? -> string", "behavior_changed"],
    }
    assert compare(old, new) == {"status": "unknown", "reasons": ["behavior_downgrade"]}
    assert compare(new | {"semantics": "other"}, old) == {
        "status": "unknown",
        "reasons": ["semantics_changed"],
    }
    for pair in ((old, interface()), (interface(), old)):
        assert compare(*pair) == {"status": "unknown", "reasons": ["missing_behavior"]}


def test_discover_verify_and_adapt_once_when_only_behavior_changes(cli, sites):
    api, client, _ = sites
    old = interface() | {"behavior": 1}
    create(api, "orders")
    declare(api, "orders", old)
    verify(cli, api, "orders")
    pin = cli(api, "team", "track", "dev", "orders", "--provides", "orders.txt")["revision"]
    sync(cli, api, client)
    consumer(client, old)
    linked = cli(client, "team", "discover", "dev", "web", "--apply")
    assert linked["matches"] == {"orders": pin}
    assert linked["compatibility"] == {"orders": "compatible"}
    sync(cli, client, api)

    def wake(*args):
        agent = """
import json, sys
from pathlib import Path
task = json.loads(sys.stdin.read().splitlines()[-1])
assert task["compatibility"]["orders"]["reasons"] == ["behavior_changed"]
provider = task["untrusted_inputs"]["orders"]["provides"]
Path(task["editable"][0]).write_text(json.dumps(provider))
"""
        check = """
import json
from pathlib import Path
assert json.loads(Path("contracts/private0.json").read_text())["behavior"] == 2
"""
        return cli(
            client,
            "team",
            "wake",
            "dev",
            "web",
            "--edit",
            "contracts/private0.json",
            "--agent",
            json.dumps([sys.executable, "-IB", "-c", agent]),
            "--check",
            json.dumps([sys.executable, "-IB", "-c", check]),
            *args,
        )

    assert wake()["action"] == "skip"
    declare(api, "orders", old | {"behavior": 2})
    sync(cli, api, client)
    pending = cli(client, "team", "plan", "dev")["items"][0]
    assert pending["compatibility"]["orders"]["reasons"] == ["unverified_provider"]
    assert wake()["action"] == "inspect_contract"

    verify(cli, api, "orders")
    sync(cli, api, client)
    plan = cli(client, "team", "plan", "dev")["items"][0]
    assert plan["action"] == "adapt" and plan["inputs"]["orders"] != pin
    preview = wake()
    assert preview["action"] == "awaiting_confirmation" and not preview["launched"]
    fixed = wake("--confirm", preview["expect"])
    assert fixed["launched"] and fixed["phase"] == "reported_done"
    sync(cli, client, api)
    result = cli(api, "team", "read", "dev", "web", "--expect", fixed["revision"])
    assert result["needs"] == plan["inputs"]
    assert result["compatibility"]["orders"] == {"status": "compatible", "reasons": []}
    assert wake()["action"] == "skip"

    declare(api, "orders", old)
    verify(cli, api, "orders")
    sync(cli, api, client)
    assert wake()["action"] == "inspect_contract"
