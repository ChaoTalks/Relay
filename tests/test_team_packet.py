"""Reject malformed peer facts even when a sender recomputes the envelope digest."""

from contextlib import closing

import pytest

from local_mcp import memory, team_packet, team_source
from local_mcp.server import invoke
from local_mcp.store import Board, Problem, content_id

ROOM = "rt-" + "a" * 48
DIGEST = "b" * 64
PRIOR = "c" * 64


def sample():
    return {
        "version": 2,
        "state": "open",
        "digest": DIGEST,
        "goal": "Test an upstream change",
        "context": "API boundary updated",
        "evidence": "Checked range",
        "queue": "review",
        "reply": {"review": "review-1", "status": "review", "text": "Check the upper bound"},
        "check": {"status": "passed", "input_digest": DIGEST, "argv_sha256": PRIOR},
    }


def build(**updates):
    return team_packet.make(ROOM, "client", sample() | updates, {"api": PRIOR}, [PRIOR])


def tampered(**changes):
    packet = build() | changes
    del packet["revision"]
    packet["revision"] = content_id(packet)
    return packet


def test_real_capture_and_round_trip_are_distinct_from_a_memory(tmp_path):
    with closing(Board(tmp_path, "dev")) as board:
        invoke(
            board,
            "work_create",
            {"task": "api", "goal": "Review", "context": "Updated", "next_step": "Verify"},
        )
        source = team_source.capture(board, "api")
    packet = team_packet.make(ROOM, "api", source, {}, [])
    raw = memory.encode(packet)
    assert team_packet.validate(ROOM, memory._decode(raw)) == packet
    with pytest.raises(Problem, match="invalid_memory"):
        memory._read(ROOM, raw)


@pytest.mark.parametrize("status", ["review", "checked"])
def test_reply_and_check_binding(status):
    packet = build(queue=status, reply=sample()["reply"] | {"status": status})
    assert team_packet.validate(ROOM, packet) is packet
    assert packet == team_packet.validate(ROOM, memory._decode(memory.encode(packet)))
    with pytest.raises(Problem, match="invalid_team_packet"):
        team_packet.validate("rt-" + "d" * 48, packet)
    with pytest.raises(Problem, match="invalid_team_packet"):
        team_packet.validate(ROOM, packet | {"goal": "Replaced"})


@pytest.mark.parametrize("state", ["withdrawn", "blocked"])
def test_tombstones_contain_only_identifiers_and_state(state):
    redacted = {
        "state": state,
        "goal": "",
        "context": "",
        "evidence": "",
        "digest": None,
        "queue": None,
        "check": None,
        "reply": None,
    }
    packet = build(**redacted)
    assert team_packet.validate(ROOM, packet) == packet
    for field in redacted.keys() - {"state"}:
        with pytest.raises(Problem, match="invalid_team_packet"):
            build(**(redacted | {field: sample()[field]}))


@pytest.mark.parametrize(
    "change",
    [
        {"format": memory.FORMAT},
        {"task": "bad/path"},
        {"task": "sk-example12345"},
        {"needs": {"client": DIGEST}},
        {"needs": {"sk-example12345": DIGEST}},
        {"needs": {str(i): DIGEST for i in range(9)}},
        {"needs": {"api": "?"}},
        {"parents": [PRIOR] * 2},
        {"parents": [f"{i:064x}" for i in range(memory.MAX_PARENTS + 1)]},
        {"parents": [[]]},
        {"version": True},
        {"version": -1},
        {"state": "accepted"},
        {"owner": "dev"},
        {"goal": ""},
        {"context": "A" * 2401},
        {"evidence": "read local/file"},
        {"goal": "password: test"},
        {"digest": "A" * 64},
        {"queue": "private", "reply": None},
        {"queue": "checked"},
        {"queue": "queued"},
        {"reply": None},
        {"reply": sample()["reply"] | {"text": "Check private/data"}},
        {"reply": sample()["reply"] | {"text": "A" * 1801}},
        {"reply": sample()["reply"] | {"review": "sk-example12345"}},
        {"reply": sample()["reply"] | {"device": "dev"}},
        {"check": sample()["check"] | {"status": "succeeded"}},
        {"check": sample()["check"] | {"input_digest": PRIOR}},
        {"check": sample()["check"] | {"argv": ["run", "test"]}},
        {"check": sample()["check"] | {"argv_sha256": None}},
    ],
)
def test_recomputed_hash_cannot_authorize_extra_or_unsafe_data(change):
    with pytest.raises(Problem, match="invalid_team_packet"):
        team_packet.validate(ROOM, tampered(**change))


def test_invalid_shapes_never_escape_as_type_errors():
    packet = build()
    for value in (True, None, [], {}, 3, "invalid"):
        with pytest.raises(Problem, match="invalid_team_packet"):
            team_packet.validate(ROOM, value)
        for field in packet:
            with pytest.raises(Problem, match="invalid_team_packet"):
                team_packet.validate(ROOM, packet | {field: value})
    with pytest.raises(Problem, match="invalid_team_packet"):
        build(task="override")
    with pytest.raises(Problem, match="invalid_team_packet"):
        team_packet.make("other", "api", sample(), {}, [])
