"""Directional compatibility for declared, flat JSON service contracts."""

import hashlib
import re

from local_mcp.muse import SENSITIVE
from local_mcp.server import strict_json
from local_mcp.store import Problem

IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,47}")
FIELD_TYPE = re.compile(r"(?:string|integer|number|boolean|object|array)\??")


def _require(condition):
    if not condition:
        raise Problem("invalid_team_contract")


def _identifier(value):
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) and not SENSITIVE.search(value)


def validate(contract):
    """Share only message shapes and the optional behavior revision."""
    _require(
        isinstance(contract, dict)
        and contract.keys() - {"behavior"} == {"semantics", "request", "response"}
    )
    _require(_identifier(contract["semantics"]))
    if "behavior" in contract:
        revision = contract["behavior"]
        _require(type(revision) is int and 1 <= revision <= 2**53 - 1)
    for direction in ("request", "response"):
        shape = contract[direction]
        _require(isinstance(shape, dict) and shape.keys() == {"fields", "required", "extra"})
        _require(type(shape["extra"]) is bool)
        fields, required = shape["fields"], shape["required"]
        _require(isinstance(fields, dict) and len(fields) <= 32)
        for name, kind in fields.items():
            _require(_identifier(name) and isinstance(kind, str) and FIELD_TYPE.fullmatch(kind))
        _require(isinstance(required, list) and len(required) <= len(fields))
        _require(all(isinstance(k, str) and k in fields for k in required))
        _require(len(required) == len(set(required)))
    return contract


def _fits(sent, expected):
    if sent.endswith("?") and not expected.endswith("?"):
        return False
    source, target = sent.removesuffix("?"), expected.removesuffix("?")
    return source == target or (source == "integer" and target == "number")


def _issues(direction, sender, receiver):
    """Every message the sender can emit must be valid for the receiver."""
    sent, expected = sender["fields"], receiver["fields"]
    for name in sorted(sent.keys() | expected.keys()):
        field = f"{direction}.{name}"
        if name in receiver["required"] and name not in sender["required"]:
            yield f"{field} required"
        elif name not in expected:
            if not receiver["extra"]:
                yield f"{field} unexpected"
        elif name not in sent:
            # A free-form extra can collide with a typed optional receiver field.
            if sender["extra"]:
                yield f"{field} unrestricted -> {expected[name]}"
        elif not _fits(sent[name], expected[name]):
            yield f"{field} {sent[name]} -> {expected[name]}"
    if sender["extra"] and not receiver["extra"]:
        yield f"{direction}.* unexpected"


def compare(offered, accepted):
    """Compare message shapes and explicit behavior revisions within one service."""
    for contract in (offered, accepted):
        if contract is not None:
            validate(contract)
    if offered is None or accepted is None:
        return {"status": "unknown", "reasons": ["missing_contract"]}
    if offered["semantics"] != accepted["semantics"]:
        return {"status": "unknown", "reasons": ["semantics_changed"]}
    current, expected = offered.get("behavior"), accepted.get("behavior")
    if current != expected:
        if current is None or expected is None:
            return {"status": "unknown", "reasons": ["missing_behavior"]}
        if current < expected:
            return {"status": "unknown", "reasons": ["behavior_downgrade"]}
    issues = [
        *_issues("request", accepted["request"], offered["request"]),
        *_issues("response", offered["response"], accepted["response"]),
    ]
    if current != expected:
        issues.append("behavior_changed")
    return {"status": "breaking" if issues else "compatible", "reasons": issues}


def parse(raw, fingerprint):
    """Reject duplicate keys, excessive inputs and a file swapped after the checkpoint."""
    _require(raw and len(raw) <= 16384 and hashlib.sha256(raw).hexdigest() == fingerprint)
    try:
        return validate(strict_json(raw.decode("utf-8")))
    except (ValueError, RecursionError) as exc:
        raise Problem("invalid_team_contract") from exc
