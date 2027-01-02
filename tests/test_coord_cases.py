"""Negotiating one question in a room with more than two members."""

import argparse
from copy import deepcopy

import pytest

from local_mcp import coord_cases as cases
from local_mcp.store import Problem

PARSER = argparse.ArgumentParser()
cases.add_commands(PARSER.add_subparsers(dest="action", required=True))
PROPOSE = ("propose", "slot", "billing", "When can we test?", "After noon")


@pytest.fixture
def room():
    return {"members": ["shipping", "billing", "search"], "cases": {}}


def run(room, actor, *argv):
    args = PARSER.parse_args([str(v) for v in argv])
    result = cases.apply(room, actor, args)
    cases.validate(room)
    assert result == room["cases"][args.id]
    return result


def reject(room, actor, *argv, code=None):
    before = deepcopy(room)
    with pytest.raises(Problem, match=code):
        run(room, actor, *argv)
    assert room == before


def test_agreement_after_counters_preserves_old_views(room):
    first = run(room, "shipping", *PROPOSE)
    assert first["version"] == 1 and cases.todo(first) == ["billing"]
    reject(room, "shipping", "counter", "slot", 1, "Before noon")
    reject(room, "billing", "confirm", "slot", 1)
    second = run(room, "billing", "counter", "slot", 1, "Before noon")
    assert first["positions"] == {"shipping": "After noon"}
    assert second["version"] == 2 and cases.todo(second) == ["shipping"]
    reject(room, "shipping", "counter", "slot", 2, "After noon", code="coord_unchanged_plan")
    run(room, "shipping", "counter", "slot", 2, "11 AM")
    reject(room, "billing", "agree", "slot", 1, "Fine", code="coord_stale_case")
    agreed = run(room, "billing", "agree", "slot", 3, "Leaves an hour free")
    assert agreed["state"] == "agreed"
    assert agreed["resolution"] == "11 AM"
    assert agreed["reason"] == "Leaves an hour free"
    assert cases.todo(agreed) == ["shipping"]
    reject(room, "billing", "confirm", "slot", 4)
    reject(room, "shipping", "withdraw", "slot", 4, "Too late")
    reject(room, "coordinator", "decide", "slot", 4, "Too late", "--human")
    final = run(room, "shipping", "confirm", "slot", 4)
    assert final["state"] == "closed" and cases.todo(final) == []
    assert agreed["confirmed"] == ["billing"]
    reject(room, "shipping", *PROPOSE)
    reject(room, "shipping", "confirm", "slot", 5)


def test_escalate_requires_two_positions_and_one_explicit_decision(room):
    run(room, "shipping", *PROPOSE)
    reject(room, "billing", "escalate", "slot", 1, "No", code="coord_distinct_positions_required")
    for same in ("After noon", " After   noon. ", "Ａfter noon。"):
        reject(room, "billing", "counter", "slot", 1, same, code="coord_same_plan_use_agree")
    run(room, "billing", "counter", "slot", 1, "Before noon")
    reject(room, "billing", "escalate", "slot", 2, "My own proposal")
    raised = run(room, "shipping", "escalate", "slot", 2, "Deadlines conflict")
    assert raised["positions"] == {"shipping": "After noon", "billing": "Before noon"}
    assert raised["state"] == "needs_user" and cases.todo(raised) == []
    assert raised["turn"] is None and raised["resolution"] == ""
    reject(room, "shipping", "escalate", "slot", 3, "Duplicate")
    reject(room, "billing", "agree", "slot", 3, "Fine")
    reject(room, "billing", "confirm", "slot", 3)
    for role in ("shipping", "billing", "search", "unknown"):
        reject(room, role, "decide", "slot", 3, "Cancel", "--human")
    reject(room, "coordinator", "decide", "slot", 2, "Cancel", "--human")
    decision = run(room, "coordinator", "decide", "slot", 3, "Move to Monday", "--human")
    assert decision["resolution"] == "Move to Monday"
    assert decision["state"] == "decided"
    assert cases.todo(decision) == ["shipping", "billing"]
    reject(room, "coordinator", "decide", "slot", 4, "Cancel", "--human")
    reject(room, "shipping", "withdraw", "slot", 4, "Cancel")
    for role in ("coordinator", "search", "unknown"):
        reject(room, role, "confirm", "slot", 4)
    first = run(room, "shipping", "confirm", "slot", 4)
    assert cases.todo(first) == ["billing"]
    reject(room, "billing", "confirm", "slot", 4)
    final = run(room, "billing", "confirm", "slot", 5)
    assert final["state"] == "closed" and final["version"] == 6
    assert cases.todo(final) == []


def test_approval_even_on_consensus(room):
    run(room, "shipping", *PROPOSE, "--approval")
    reject(room, "coordinator", "decide", "slot", 1, "Go", "--human")
    ready = run(room, "billing", "agree", "slot", 1, "The time works")
    assert ready["approval"] and ready["state"] == "needs_user"
    assert ready["confirmed"] == [] and ready["resolution"] == ""
    assert set(ready["positions"].values()) == {"After noon"}
    for suffix in ([], ["--hum"]):
        with pytest.raises(SystemExit):
            PARSER.parse_args(["decide", "slot", "2", "No", *suffix])
    args = PARSER.parse_args(["decide", "slot", "2", "No", "--human"])
    for value in (False, 1, "true"):
        args.human = value
        with pytest.raises(Problem, match="coord_human_decision_required"):
            cases.apply(room, "coordinator", args)
    declined = run(room, "coordinator", "decide", "slot", 2, "Defer", "--human")
    assert cases.todo(declined) == ["shipping", "billing"]


@pytest.mark.parametrize("after_agreement", [True, False])
def test_only_proposer_can_withdraw_before_resolution(room, after_agreement):
    current = run(room, "shipping", *PROPOSE, "--approval")
    if after_agreement:
        current = run(room, "billing", "agree", "slot", 1, "OK")
    v = current["version"]
    for role in ("coordinator", "billing", "search"):
        reject(room, role, "withdraw", "slot", v, "No longer needed")
    end = run(room, "shipping", "withdraw", "slot", v, "No longer needed")
    assert end["state"] == "withdrawn" and cases.todo(end) == []
    reject(room, "coordinator", "decide", "slot", v + 1, "Go", "--human")


def test_pairs_and_case_ids_are_scoped(room):
    for bad in ("A", "a" * 33, "b.c", "sk-" + "x" * 9, "x\n", "1"):
        reject(room, "shipping", "propose", bad, *PROPOSE[2:])
    for actor in ("coordinator", "shipping", "unknown"):
        reject(room, actor, "propose", "slot", "shipping", "When?", "Soon")
    for peer in ("coordinator", "shipping", "unknown"):
        reject(room, "shipping", "propose", "slot", peer, "When?", "Soon")
    reject(room, "billing", "agree", "slot", 1, "Fine", code="coord_case_not_found")
    run(room, "shipping", *PROPOSE)
    for actor in ("search", "unknown", "coordinator"):
        reject(room, actor, "agree", "slot", 1, "Fine")
    args = PARSER.parse_args(["agree", "slot", "1", "Fine"])
    args.version = True
    with pytest.raises(Problem, match="coord_stale_case"):
        cases.apply(room, "billing", args)
    other = run(room, "search", "propose", "a" * 32, "billing", "Window?", "a" * 240)
    run(room, "billing", "agree", "slot", 1, "Fine")
    assert cases.todo(other) == ["billing"]


@pytest.mark.parametrize("bad", [" ", "a" * 241, "x\ny", "notes/file", "notes／file", "key.pem"])
def test_rejected_inputs_do_not_mutate_positions_or_turn(room, bad):
    reject(room, "shipping", "propose", "slot", "billing", bad, "Plan")
    reject(room, "shipping", "propose", "slot", "billing", "Question", bad)
    run(room, "shipping", *PROPOSE, "--approval")
    for action in ("counter", "agree"):
        reject(room, "billing", action, "slot", 1, bad)
    reject(room, "shipping", "withdraw", "slot", 1, bad)
    run(room, "billing", "agree", "slot", 1, "Fine")
    reject(room, "coordinator", "decide", "slot", 2, bad, "--human")


def invalid(room, **changes):
    before = deepcopy(room)
    before["cases"]["slot"].update(changes)
    with pytest.raises(Problem, match="coord_invalid_case"):
        cases.validate(before)


def test_invalid_persisted_cases_cannot_be_routed(room):
    first = run(room, "shipping", *PROPOSE)
    first["at"] = "2026-01-01T00:00:00Z"
    cases.validate(room)
    for name in first.keys() - {"at"}:
        damaged = deepcopy(room)
        del damaged["cases"]["slot"][name]
        with pytest.raises(Problem, match="coord_invalid_case"):
            cases.validate(damaged)
        for bad in (None, False, [], {}):
            if bad != first[name]:
                invalid(room, **{name: bad})
    invalid(room, id="another")
    invalid(room, unexpected="extra")
    invalid(room, state="unknown")
    invalid(room, proposer="billing")
    invalid(room, peer="coordinator")
    invalid(room, peer="unknown")
    invalid(room, question="key.pem")
    invalid(room, positions={"shipping": "notes/file"})
    invalid(room, turn="shipping")
    invalid(room, version=0)
    invalid(room, version=3)
    invalid(room, version=True)
    invalid(room, reason="Premature")
    invalid(room, state="needs_user", turn=None, reason="Missing a position")
    first.update(state="needs_user", turn=None, reason="Missing a position")
    reject(room, "coordinator", "decide", "slot", 1, "No", "--human", code="coord_invalid_case")


def test_verify_decision_and_receipt_invariants(room):
    run(room, "shipping", *PROPOSE)
    run(room, "billing", "counter", "slot", 1, "Before noon")
    invalid(room, turn="billing")
    run(room, "shipping", "escalate", "slot", 2, "Deadlines conflict")
    invalid(room, version=2)
    invalid(room, reason="")
    invalid(room, positions={"shipping": "A", "billing": "A."})
    invalid(room, positions={"shipping": "A", "billing": "A"})
    invalid(room, positions={"shipping": "A", "search": "B"})
    invalid(room, resolution="A")
    run(room, "coordinator", "decide", "slot", 3, "Cancel", "--human")
    invalid(room, resolution="")
    invalid(room, resolution="key.pem")
    invalid(room, confirmed=["search"])
    invalid(room, confirmed=["billing"])
    run(room, "billing", "confirm", "slot", 4)
    invalid(room, state="closed")
    run(room, "shipping", "confirm", "slot", 5)
    invalid(room, confirmed=["billing", "billing"])


def test_verify_autonomous_agreement_and_withdrawal(room):
    run(room, "shipping", *PROPOSE)
    run(room, "billing", "agree", "slot", 1, "Enough time")
    invalid(room, approval=True)
    invalid(room, confirmed=["shipping"])
    invalid(room, resolution="Not the accepted plan")
    run(room, "shipping", "confirm", "slot", 2)
    invalid(room, confirmed=["shipping", "billing"])
    run(room, "shipping", "propose", "next", *PROPOSE[2:])
    run(room, "billing", "counter", "next", 1, "Monday")
    run(room, "shipping", "escalate", "next", 2, "No overlap")
    run(room, "shipping", "withdraw", "next", 3, "Cancelled")
