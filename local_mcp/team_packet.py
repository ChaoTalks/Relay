"""Typed, untrusted snapshots for a paired team channel. No local authority travels."""

import re

from local_mcp import memory, muse, team_contract
from local_mcp.server import REV, SPECS, valid
from local_mcp.store import Problem, content_id

FORMAT = "relay-team-v1"
STREAM = re.compile(r"rt-[0-9a-f]{48}")
SOURCE = {"version", "state", "digest", "goal", "context", "evidence", "queue", "check", "reply"}
BODY = SOURCE | {"format", "name", "parents", "task", "needs"}


def _require(condition):
    if not condition:
        raise Problem("invalid_team_packet")


def _identifier(value):
    try:
        memory.check_name(value)
    except Problem as exc:
        raise Problem("invalid_team_packet") from exc


def _hash(value):
    return isinstance(value, str) and memory.HASH.fullmatch(value)


def _source(row):
    _require(valid(row["version"], REV["version"]))
    state = row["state"]
    if state in ("blocked", "withdrawn"):
        _require(all(row[k] == "" for k in ("goal", "context", "evidence")))
        _require(all(row[k] is None for k in ("digest", "queue", "check", "reply")))
        return
    _require(state in ("open", "active", "done") and _hash(row["digest"]))
    _, fields, _ = SPECS["work_create"]
    for key in ("goal", "context", "evidence"):
        text = row[key]
        if key == "evidence" and text == "":
            continue
        _require(valid(text, fields[key]) and not muse.SENSITIVE.search(text))

    check = row["check"]
    if check is not None:
        _require(
            isinstance(check, dict) and check.keys() == {"status", "input_digest", "argv_sha256"}
        )
        _require(check["status"] in ("passed", "failed", "running", "stale"))
        _require(check["input_digest"] == row["digest"] and _hash(check["argv_sha256"]))

    queue, reply = row["queue"], row["reply"]
    if queue in ("review", "checked"):
        _require(isinstance(reply, dict) and reply.keys() == {"status", "review", "text"})
        _identifier(reply["review"])
        _require(reply["status"] == queue and muse.reply_rejection(reply["text"]) is None)
    else:
        _require(queue in (None, "queued", "running", "uncertain", "cancelled", "stale"))
        _require(reply is None)


def _interface(row):
    if "interface" not in row:
        return
    data = row["interface"]
    _require(row["state"] not in ("blocked", "withdrawn"))
    _require(isinstance(data, dict) and data.keys() == {"provides", "accepts"})
    accepts = data["accepts"]
    _require(isinstance(accepts, dict) and accepts.keys() <= row["needs"].keys())
    _require(data["provides"] is not None or accepts)
    try:
        if data["provides"] is not None:
            team_contract.validate(data["provides"])
        for contract in accepts.values():
            team_contract.validate(contract)
    except Problem as exc:
        raise Problem("invalid_team_packet") from exc


def _body(name, row):
    _require(isinstance(name, str) and STREAM.fullmatch(name))
    _require(row["format"] == FORMAT and row["name"] == name)
    _identifier(row["task"])
    parents, needs = row["parents"], row["needs"]
    _require(isinstance(parents, list) and len(parents) <= memory.MAX_PARENTS)
    _require(all(map(_hash, parents)) and len(set(parents)) == len(parents))
    _require(isinstance(needs, dict) and len(needs) <= 8 and row["task"] not in needs)
    for task, revision in needs.items():
        _identifier(task)
        _require(_hash(revision))
    _source(row)
    _interface(row)


def make(name, task, source, needs, parents):
    _require(isinstance(source, dict) and source.keys() - {"interface"} == SOURCE)
    row = {
        "format": FORMAT,
        "name": name,
        "task": task,
        "needs": needs,
        "parents": parents,
        **source,
    }
    _body(name, row)
    return row | {"revision": content_id(row)}


def validate(name, packet):
    _require(isinstance(packet, dict) and packet.keys() - {"interface"} == BODY | {"revision"})
    _body(name, packet)
    _require(packet["revision"] == content_id({k: v for k, v in packet.items() if k != "revision"}))
    return packet
