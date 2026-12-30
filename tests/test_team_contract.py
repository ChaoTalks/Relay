"""Test the same field change in both directions across a service boundary."""

import pytest

from local_mcp.store import Problem
from local_mcp.team_contract import compare, validate


def shape(**fields):
    return {"fields": fields, "required": list(fields), "extra": False}


def contract(**updates):
    return {
        "semantics": "orders_v1",
        "request": shape(limit="integer"),
        "response": shape(cursor="string"),
        **updates,
    }


def test_client_sends_narrower_requests_and_accepts_wider_responses():
    server = contract(
        request=shape(limit="number", filter="object") | {"required": ["limit"]},
        response=shape(cursor="string", count="integer"),
    )
    client = contract(response=shape(cursor="string?") | {"extra": True})
    assert compare(server, client) == {"status": "compatible", "reasons": []}
    assert compare(client, server) == {
        "status": "breaking",
        "reasons": [
            "request.filter unexpected",
            "request.limit number -> integer",
            "response.count required",
            "response.cursor string? -> string",
            "response.* unexpected",
        ],
    }


@pytest.mark.parametrize(
    ("sender", "receiver", "reason"),
    [
        (shape(), shape(x="string"), "x required"),
        (shape(x="string") | {"required": []}, shape(x="string?"), "x required"),
        (shape(x="string?"), shape(x="string") | {"required": []}, "x string? -> string"),
        (shape(x="boolean"), shape(x="integer"), "x boolean -> integer"),
        (shape(x="array"), shape(x="object"), "x array -> object"),
        (shape(x="integer?"), shape(x="number"), "x integer? -> number"),
        (shape(x="integer?"), shape(x="number?"), None),
        (shape(x="number"), shape(x="number?"), None),
        (shape(x="array"), shape() | {"extra": True}, None),
        (shape(), shape(x="array") | {"required": []}, None),
        (shape(x="array") | {"required": []}, shape(), "x unexpected"),
        (shape() | {"extra": True}, shape(), "* unexpected"),
        (
            shape() | {"extra": True},
            shape(x="array") | {"extra": True, "required": []},
            "x unrestricted -> array",
        ),
    ],
)
def test_required_types_and_extra_fields(sender, receiver, reason):
    for direction in ("request", "response"):
        sending = contract(**{direction: sender})
        receiving = contract(**{direction: receiver})
        pair = (receiving, sending) if direction == "request" else (sending, receiving)
        assert compare(*pair) == {
            "status": "breaking" if reason else "compatible",
            "reasons": [f"{direction}.{reason}"] if reason else [],
        }


def test_unknown_contract_or_behavior_cannot_authorize_a_skip():
    for offered, accepted in ((None, None), (None, contract()), (contract(), None)):
        assert compare(offered, accepted) == {"status": "unknown", "reasons": ["missing_contract"]}
    assert compare(contract(semantics="orders_v2"), contract()) == {
        "status": "unknown",
        "reasons": ["semantics_changed"],
    }


def test_declaration_limits_and_field_order():
    fields = {f"item_{i}": "array?" for i in range(32)}
    spec = contract(request=shape(**fields), semantics="_" * 48)
    assert validate(spec) is spec
    reverse = spec | {"request": shape(**dict(reversed(fields.items())))}
    assert compare(spec, reverse) == {"status": "compatible", "reasons": []}


@pytest.mark.parametrize(
    "bad",
    [
        None,
        [],
        {},
        {"semantics": "orders_v1", "request": shape()},
        contract(notes="private"),
        contract(semantics="tag\n"),
        contract(semantics="a" * 49),
        contract(semantics="ghp_12345678"),
        contract(semantics=["orders_v1"]),
        contract(request="invalid"),
        contract(request=shape() | {"extra": 1}),
        contract(response=shape() | {"default": 1}),
        contract(response=shape() | {"fields": []}),
        contract(request=shape(x="string") | {"required": "x"}),
        contract(request=shape(x="string") | {"required": ["y"]}),
        contract(request=shape(x="string") | {"required": [[]]}),
        contract(request=shape(x="string", y="number") | {"required": ["x", "x"]}),
        contract(request=shape(**{f"item_{i}": "array" for i in range(33)})),
        contract(response=shape(**{"1bad": "boolean"})),
        contract(response=shape(**{"bad-name": "integer"})),
        contract(response=shape(ghp_12345678="string")),
        contract(response=shape(x="integer??")),
        contract(response=shape(x="null")),
        contract(response=shape(x="string\n")),
        contract(response=shape(x=["string"])),
    ],
)
def test_reject_invalid_or_sensitive_declarations(bad):
    with pytest.raises(Problem, match="invalid_team_contract"):
        validate(bad)
