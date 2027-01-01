"""Offline queue tests with real project state and no access to external workers."""

import argparse
import hashlib
import json
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from local_mcp import devices, dispatch, exchange, remote
from local_mcp.server import invoke
from local_mcp.store import SPACE, Board, Problem

DEVICE = {
    "host": "offline-reviewer",
    "worker": "/opt/relay/test-worker",
    "fingerprint": "a" * 64,
    "timeout": 60,
}
TASK = "count"
EXPECTED = "seventeen-unique"


def create(board, task=TASK, **fields):
    return invoke(
        board,
        "work_create",
        {
            "task": task,
            "goal": "Count observations.",
            "context": "The two samples contain 9 and 8 observations.",
            "next_step": "Give the result only.",
            **fields,
        },
    )


@pytest.fixture
def lab(tmp_path, monkeypatch):
    parser = argparse.ArgumentParser()
    dispatch.add_parser(parser.add_subparsers(required=True))

    def queue(*args):
        opts = parser.parse_args(["queue", *args])
        return dispatch.run(tmp_path, opts)

    def row(task=TASK):
        return next(item for item in queue("list")["items"] if item["task"] == task)

    def offline(*args, **kwargs):
        pytest.fail("Only the local dispatch double may run")

    def get(root, name, *, verify=True):
        assert root == tmp_path and name == "spark"
        state.lookups.append(verify)
        if state.device is None:
            raise Problem("device_not_found")
        return dict(state.device)

    def send(root, opts, offer_id):
        assert root == tmp_path
        for field in ("host", "worker", "timeout"):
            assert getattr(opts, field) == DEVICE[field]
        packet = exchange.read(root, opts.task, offer_id)
        state.calls.append((opts.task, packet))
        if state.during_send:
            state.during_send()
        return {**exchange.reply(root, opts.task, offer_id, state.answer), "dispatched": True}

    monkeypatch.setattr(devices, "get", get)
    monkeypatch.setattr(remote, "_dispatch", send)
    monkeypatch.setattr(remote, "_request", offline)
    with closing(Board(tmp_path, "owner")) as board:
        state = SimpleNamespace(
            queue=queue,
            row=row,
            board=board,
            device=dict(DEVICE),
            lookups=[],
            calls=[],
            during_send=None,
            answer=EXPECTED,
        )
        (tmp_path / "counts.txt").write_text("9 and 8")
        create(board, files=["counts.txt"])
        yield state


def check(item, status, route):
    assert (item["task"], item["status"], item["route"]) == (TASK, status, route)


def trial(lab):
    return dispatch.test_handoff(lab.board.root, "spark", DEVICE["fingerprint"])


def test_fresh_session_finds_only_its_pinned_local_review(lab):
    from local_mcp import automatic_handoff, memory

    root = lab.board.root

    def auto(action, **kwargs):
        opts = SimpleNamespace(client="codex", action=action, **kwargs)
        return automatic_handoff.run(root, opts)

    auto("on", shared=False)
    lab.queue("add", TASK, "--device", "spark")
    saved = auto("save", expect="new", task=TASK)
    assert "local_review" not in auto("read", facts=True)
    lab.queue("run", "--task", TASK)
    receipt = lab.queue("receipt", TASK)
    trial(lab)  # Another newer response must not win.
    lab.lookups.clear()
    facts = auto("read", facts=True)
    assert facts["local_review"] == {k: receipt[k] for k in ("task", "version", "review")}
    assert EXPECTED not in json.dumps(facts)
    assert lab.lookups == [False] and len(lab.calls) == 2
    assert "local_review" not in auto("read", facts=False)
    packet = memory.get_packet(lab.board.db, memory.CURRENT)
    assert set(packet) == {"format", "name", "parents", "brief", "revision"}
    lab.device = None
    assert "local_review" not in auto("read", facts=True)
    lab.device = DEVICE
    create(lab.board, "same-text")
    same = memory.pause(
        root, SimpleNamespace(task="same-text", expect=saved["revision"], shared=False)
    )
    assert not same["changed"] and "local_review" not in auto("read", facts=True)
    auto("save", expect=saved["revision"], task=TASK)
    assert auto("read", facts=True)["local_review"]["task"] == TASK
    auto("save", expect=saved["revision"], task="same-text")
    assert "local_review" not in auto("read", facts=True)
    auto("save", expect=saved["revision"], task=TASK)
    (root / "counts.txt").write_text("edited")
    assert "local_review" not in auto("read", facts=True)
    auto("off")
    assert auto("read", facts=True) == {"enabled": False, "status": "off"}


@pytest.fixture
def continuity(lab):
    from local_mcp import automatic_handoff

    def auto(action="read", **kwargs):
        opts = SimpleNamespace(client="codex", action=action, facts=True, **kwargs)
        return automatic_handoff.run(lab.board.root, opts)

    auto("on", shared=False)
    (lab.board.root / "branch.txt").write_text("left input only")
    for task in ("left", "right", "focused"):
        # Identical briefs must not merge distinct offers or hide a changed selection.
        create(lab.board, task, files=["branch.txt"] if task == "left" else [])
        lab.queue("add", task, "--device", "spark")
    return auto


def test_waiting_and_uncertain_work_require_a_valid_receipt(lab, continuity):
    continuity("save", expect="new", task=TASK, rewrite="focused")

    def check_phase(status, phase):
        [item] = continuity()["local_work"]
        assert (item["status"], item["phase"], item["review"]) == (status, phase, None)

    def timeout():
        check_phase("running", "waiting")
        raise Problem("worker_timeout")

    check_phase("queued", "waiting")
    lab.during_send = timeout
    lab.queue("run", "--task", "focused")
    check_phase("uncertain", "uncertain")
    [(task, packet)] = lab.calls
    exchange.reply(lab.board.root, task, packet["id"], EXPECTED)
    [item] = continuity()["local_work"]
    assert item["phase"] == "needs_review"
    assert item["review"] == lab.queue("receipt", task)["review"]


def test_compact_work_only_returns_fields_needed_for_the_next_action(lab, continuity):
    pin = continuity("save", expect="new", task=TASK, split=["left", "right"])["expect"]

    def phases(*items):
        full = continuity()
        before = tuple(lab.board.db.iterdump())
        lab.lookups.clear()
        compact = continuity(compact=True)
        assert lab.lookups == [False, False]
        assert tuple(lab.board.db.iterdump()) == before
        assert full == continuity()
        assert set(compact) == {"status", "expect", "shared", "local_work", "save_input"}
        assert compact["status"] == "ready" and compact["expect"] == pin
        assert not compact["shared"] and compact["local_work"] == list(items)
        assert EXPECTED not in json.dumps(compact)
        assert len(json.dumps(compact)) < len(json.dumps(full))
        assert ("queue receipt" in compact["save_input"]) == any(
            item["phase"] == "needs_review" for item in items
        )

    left = {"task": "left", "version": 1}
    right = {"task": "right", "version": 1}
    queued = dict(left, phase="waiting", status="queued")
    phases(queued, dict(right, phase="waiting", status="queued"))
    assert not lab.calls

    def timeout():
        phases(queued, dict(right, phase="waiting", status="running"))
        raise Problem("worker_timeout")

    lab.during_send = timeout
    lab.queue("run", "--task", "right")
    lab.during_send = None
    uncertain = dict(right, phase="uncertain", reason="worker_timeout")
    phases(queued, uncertain)
    lab.queue("run", "--task", "left")
    review = lab.queue("receipt", "left")["review"]
    available = dict(left, phase="needs_review", review=review)
    phases(available, uncertain)
    result = lab.board.root / "result.txt"
    result.write_text("checked")
    pin = continuity("save", task="left", complete=review, files=[result.name], expect=pin)[
        "expect"
    ]
    phases(dict(left, phase="completed"), uncertain)
    result.write_text("needs another look")
    phases(available, uncertain)
    assert len(lab.calls) == 2


def test_compact_single_review_omits_duplicate_receipt_and_stops_on_completion(lab, continuity):
    pin = continuity("save", expect="new", task="left")["expect"]
    lab.queue("run", "--task", "left")
    review = lab.queue("receipt", "left")["review"]
    compact = continuity(compact=True)
    assert "local_review" not in compact
    assert compact["local_work"] == [
        {"task": "left", "phase": "needs_review", "version": 1, "review": review}
    ]
    result = lab.board.root / "result.txt"
    result.write_text("checked")
    continuity("save", task="left", complete=review, files=[result.name], expect=pin)
    done = continuity(compact=True)
    assert done["local_work"] == [{"task": "left", "phase": "completed", "version": 1}]
    assert "queue receipt" not in done["save_input"] and review not in json.dumps(done)
    assert len(lab.calls) == 1


def test_completion_requires_own_receipt_and_existing_safe_files(lab, continuity):
    pin = continuity("save", expect="new", task=TASK, split=["left", "right"])["expect"]
    result = lab.board.root / "result.txt"
    result.write_text("local conclusion")
    lab.queue("run", "--task", "right")
    other = lab.queue("receipt", "right")["review"]

    def rejected(review, files):
        before = continuity()
        with pytest.raises(Problem):
            continuity("save", expect=pin, task="left", complete=review, files=files)
        assert continuity() == before

    rejected(other, [result.name])  # No reply yet.
    lab.queue("run", "--task", "left")
    rejected(other, [result.name])  # Same answer, different receipt.
    own = lab.queue("receipt", "left")["review"]
    (lab.board.root / "alias.txt").symlink_to(result)
    for files in ([], ["missing.txt"], ["../result.txt"], [result.name, "alias.txt"]):
        rejected(own, files)
    assert len(lab.calls) == 2


def test_completion_stays_local_survives_sibling_rewrite_and_reopens_on_drift(lab, continuity):
    from hashlib import sha256

    from local_mcp import memory

    pin = continuity("save", expect="new", task=TASK, split=["left", "right"])["expect"]
    lab.queue("run", "--task", "left")
    review = lab.queue("receipt", "left")["review"]
    result = lab.board.root / "result.txt"
    result.write_text("local conclusion")
    digest = sha256(result.read_bytes()).hexdigest()
    args = {"task": "left", "complete": review, "files": [result.name]}
    assert continuity()["local_work"][0]["phase"] == "needs_review"
    done = continuity("save", expect=pin, **args)
    assert done["changed"] and done["expect"] != pin
    with pytest.raises(Problem, match="memory_version_conflict"):
        continuity("save", expect=pin, **args)
    same = continuity("save", expect=done["expect"], **args)
    assert not same["changed"] and same["expect"] == done["expect"]
    continuity("save", expect=done["expect"], task="right", rewrite="focused")
    facts = continuity()
    left, focused = facts["local_work"]
    assert (left["task"], left["phase"], left["review"]) == ("left", "completed", review)
    assert (focused["task"], focused["phase"]) == ("focused", "waiting")
    opts = SimpleNamespace(memory_action="export", name=memory.CURRENT, expect=facts["expect"])
    packet = memory.run(lab.board.root, opts)
    assert review not in json.dumps(packet) and "local_work" not in packet
    result.write_text("edited")
    drift = continuity()
    assert drift["expect"] == facts["expect"] and drift["local_work"][1] == focused
    assert drift["local_work"][0]["phase"] == "needs_review"
    public = json.dumps([done, facts, packet, drift])
    for private in (result.name, digest, "local conclusion", EXPECTED):
        assert private not in public
    assert len(lab.calls) == 1


def test_single_task_keeps_local_review_until_explicit_completion(lab, continuity):
    pin = continuity("save", expect="new", task="left")["expect"]
    lab.queue("run", "--task", "left")
    review = lab.queue("receipt", "left")["review"]
    same = continuity("save", expect=pin, task="left")
    assert not same["changed"] and same["expect"] == pin
    assert continuity()["local_review"] == {"task": "left", "version": 1, "review": review}
    (lab.board.root / "result.txt").write_text("local conclusion")
    continuity("save", expect=pin, task="left", complete=review, files=["result.txt"])
    [item] = continuity()["local_work"]
    assert (item["task"], item["review"], item["phase"]) == ("left", review, "completed")


def test_split_then_rewrite_preserves_sibling_and_ignores_unrelated_reply(lab, continuity):
    first = continuity("save", expect="new", task=TASK, split=["left", "right"])
    assert [(i["task"], i["review"]) for i in continuity()["local_work"]] == [
        ("left", None),
        ("right", None),
    ]
    lab.queue("run", "--task", "right")
    lab.queue("run", "--task", "left")
    second = continuity("save", expect=first["expect"], task="left", rewrite="focused")
    assert first["revision"] != second["revision"]
    with pytest.raises(Problem):
        continuity("save", expect=first["expect"], task="right", retry=True)
    with pytest.raises(Problem):
        continuity("save", expect=second["expect"], task="left", retry=True)
    lab.queue("run", "--task", "focused")
    trial(lab)
    (lab.board.root / "branch.txt").write_text("superseded input")
    expected = [lab.queue("receipt", task) for task in ("focused", "right")]
    lab.lookups.clear()
    before = tuple(lab.board.db.iterdump())
    facts = continuity()
    assert facts["expect"] == second["expect"]
    for item, receipt in zip(facts["local_work"], expected, strict=True):
        for field in ("task", "version", "status", "review"):
            assert item[field] == receipt[field]
    assert EXPECTED not in json.dumps(facts) and not any(lab.lookups)
    assert len(lab.calls) == 4 and tuple(lab.board.db.iterdump()) == before


def test_retry_keeps_the_same_offer_and_discovers_a_late_reply(lab, continuity):
    def timeout():
        raise Problem("worker_timeout")

    first = continuity("save", expect="new", task=TASK, rewrite="focused")
    repeated = continuity("save", expect=first["expect"], task="focused", retry=True)
    assert not repeated["changed"] and repeated["revision"] == first["revision"]
    assert not lab.calls
    lab.during_send = timeout
    lab.queue("run", "--task", "focused")
    [(task, packet)] = lab.calls
    [pending] = continuity()["local_work"]
    assert pending["status"] == "uncertain" and pending["review"] is None
    exchange.reply(lab.board.root, task, packet["id"], EXPECTED)
    [resolved] = continuity()["local_work"]
    assert resolved["review"] == lab.queue("receipt", task)["review"]
    assert dispatch._get(lab.board, task)["offer"] == packet["id"]
    assert not lab.queue("run", "--task", task)["items"] and len(lab.calls) == 1


def test_cancelled_source_cannot_be_rewritten(lab, continuity):
    pin = continuity("save", expect="new", task="left")["expect"]
    lab.queue("cancel", "left")
    with pytest.raises(Problem, match="inactive_review"):
        continuity("save", expect=pin, task="left", rewrite="focused")
    assert continuity()["expect"] == pin and not lab.calls


def test_split_with_invalid_reply_keeps_question_and_valid_sibling(lab, continuity):
    saved = continuity("save", expect="new", task=TASK, split=["left", "right"])
    lab.queue("run", "--task", "left")
    lab.answer = "invalid/path"
    lab.queue("run", "--task", "right")
    facts = continuity()
    left, right = facts["local_work"]
    assert left["review"] == lab.queue("receipt", "left")["review"]
    assert right == {
        "task": "right",
        "version": 1,
        "review": None,
        "status": "uncertain",
        "phase": "uncertain",
        "reason": "invalid_reply",
    }
    assert lab.answer not in json.dumps(facts) and "read TASK" in facts["save_input"]
    retry = continuity("save", expect=saved["expect"], task="right", retry=True)
    assert retry["expect"] == saved["expect"] and continuity() == facts
    assert not lab.queue("run", "--task", "right")["items"] and len(lab.calls) == 2


def test_concurrent_valid_reply_does_not_inherit_worker_rejection(lab):
    def competing_reply():
        [(_, packet)] = lab.calls
        exchange.reply(lab.board.root, TASK, packet["id"], EXPECTED)
        raise remote.RejectedReply({"dispatched": True, "reply_rejection": "path_separator"})

    lab.queue("add", TASK, "--device", "spark")
    lab.during_send = competing_reply
    [item] = lab.queue("run", "--task", TASK)["items"]
    assert item["status"] == "review" and item["reason"] == "independent_review"
    assert item["dispatched"] and "reply_rejection" not in item


def test_parent_without_offer_can_split_but_cannot_retry_a_later_offer(lab, continuity):
    pin = continuity("save", expect="new", task=TASK)["expect"]
    lab.queue("add", TASK, "--device", "spark")
    with pytest.raises(Problem, match="review_binding_changed"):
        continuity("save", expect=pin, task=TASK, retry=True)
    continuity("save", expect=pin, task=TASK, split=["left", "right"])
    assert len(continuity()["local_work"]) == 2 and not lab.calls


def test_switch_away_from_split_with_same_brief_invalidates_old_pin(lab, continuity):
    from local_mcp import memory

    pin = continuity("save", expect="new", task=TASK, split=["left", "right"])["expect"]
    saved = memory.pause(lab.board.root, SimpleNamespace(task="focused", expect=pin, shared=False))
    assert saved["changed"] and saved["revision"] != pin
    assert "local_work" not in continuity()
    with pytest.raises(Problem, match="memory_version_conflict"):
        continuity("save", expect=pin, task="right", retry=True)


def test_validity_gate_hides_linked_review_metadata(lab, continuity):
    from local_mcp import memory_recall

    continuity("save", expect="new", task=TASK, split=["right", "left"])
    for feature in (None, "validity"):
        memory_recall.run(
            lab.board.root,
            SimpleNamespace(memory_action="intelligence", setting="on", feature=feature),
        )
    facts = continuity()
    assert facts["status"] == "review" and facts["validity"] == "unknown"
    assert "local_work" not in facts and "expect" not in facts


def test_rewrite_requires_the_current_source_and_cannot_revive_a_retired_offer(lab, continuity):
    original = continuity("save", expect="new", task="left")["expect"]
    with pytest.raises(Problem, match="unrelated_handoff"):
        continuity("save", expect=original, task="right", rewrite="focused")
    pin = continuity("save", expect=original, task="left", rewrite="focused")["expect"]
    with pytest.raises(Problem, match="invalid_task_links"):
        continuity("save", expect=pin, task="focused", rewrite="left")
    with pytest.raises(Problem, match="inactive_branch"):
        continuity("save", expect=pin, task="right", rewrite="left")
    assert continuity()["expect"] == pin and not lab.calls
    assert [i["task"] for i in continuity()["local_work"]] == ["focused"]


def test_local_review_links_are_not_shared_or_implicitly_enabled(lab, continuity, tmp_path_factory):
    from local_mcp import memory, memory_pair

    saved = continuity("save", expect="new", task=TASK, split=["left", "right"])
    continuity("off")
    assert continuity() == {"enabled": False, "status": "off"}
    opts = SimpleNamespace(
        name=memory.CURRENT,
        init=True,
        folder=str(tmp_path_factory.mktemp("room")),
        ssh=None,
        remote_cli=None,
        via=None,
    )
    memory_pair.pair(lab.board.root, opts)
    continuity("on", shared=True)
    assert "local_work" not in continuity()
    with pytest.raises(Problem, match="local_task_required"):
        continuity("save", expect=saved["expect"], task="left", rewrite="focused")
    assert not lab.calls


@pytest.mark.parametrize("case", ["duplicate", "private", "cancelled"])
def test_invalid_split_leaves_no_partial_selection(lab, continuity, case):
    target = "right" if case == "duplicate" else case
    if case == "private":
        create(lab.board, target)
        lab.queue("add", target, "--intent", "private")
    if case == "cancelled":
        target = "left"
        lab.queue("cancel", target)
    with pytest.raises(Problem):
        continuity("save", expect="new", task=TASK, split=["right", target])
    assert continuity()["status"] == "empty" and not lab.calls


@pytest.mark.parametrize("case", ["files", "binding"])
def test_stale_child_blocks_the_entire_split(lab, continuity, case):
    from local_mcp import memory

    saved = continuity("save", expect="new", task=TASK, split=["left", "right"])
    lab.queue("run", "--task", "right")
    lab.queue("run", "--task", "left")
    if case == "files":
        (lab.board.root / "branch.txt").write_text("edited")
    else:
        lab.device = None
    facts = continuity()
    assert facts["status"] == "review"
    assert not {"local_work", "local_review", "expect", "untrusted_brief"} & set(facts)
    assert memory.pickup(lab.board.root) == facts
    with pytest.raises(Problem, match="automatic_handoff_review"):
        continuity("save", expect=saved["expect"], task="right", retry=True)
    assert len(lab.calls) == 2


@pytest.mark.parametrize(
    ("answer", "status", "route", "matches"),
    [
        ("17", "checked", "verified", True),
        ("18", "review", "codex", False),
        ("17 records", "review", "codex", False),
    ],
)
def test_first_handoff_only_sends_the_sample_and_reuses_the_receipt(
    lab, answer, status, route, matches
):
    lab.answer = answer
    create(lab.board, "unrelated", context="PRIVATE PROJECT TEXT")
    lab.queue("add", "unrelated", "--device", "spark")
    original = lab.row("unrelated")
    item = trial(lab)
    assert item["dispatched"] is True and item["reused"] is False
    assert (item["status"], item["route"]) == (status, route)
    assert item["answer_matches"] is matches
    assert item["review"] == exchange.status(lab.board, item["task"])["review"]
    assert item["review"].startswith("relay-")
    assert True in lab.lookups
    [(task, packet)] = lab.calls
    assert task == item["task"] and task not in (TASK, "unrelated")
    assert "PRIVATE PROJECT TEXT" not in packet["brief"]
    assert "9" in packet["brief"] and "8" in packet["brief"] and "17" not in packet["brief"]
    sample = invoke(lab.board, "work_read", {"task": task})
    assert sample["files"] == [] and sample["version"] == 1

    again = trial(lab)
    assert again["reused"] is True and again["dispatched"] is False
    assert again["review"] == item["review"] and again["answer_matches"] is matches
    assert lab.row("unrelated") == original and len(lab.calls) == 1


def test_first_handoff_never_retries_a_lost_reply(lab):
    def lose_reply():
        raise Problem("worker_timeout")

    lab.during_send = lose_reply
    item = trial(lab)
    assert item["status"] == "uncertain" and item["reason"] == "worker_timeout"
    assert item["answer_matches"] is None and item["review"] is None
    lab.during_send = None
    again = trial(lab)
    assert again["reused"] is True and again["dispatched"] is False
    assert again["status"] == "uncertain" and again["answer_matches"] is None
    assert len(lab.calls) == 1


def test_first_handoff_already_claimed_before_sending(lab):
    def competing_trial():
        lab.during_send = None
        other = trial(lab)
        assert other["status"] == "running" and other["answer_matches"] is None
        assert other["reused"] is True and other["dispatched"] is False
        assert lab.queue("run")["items"] == []

    lab.answer = "17"
    lab.during_send = competing_trial
    assert trial(lab)["status"] == "checked"
    assert len(lab.calls) == 1


def test_first_handoff_never_adopts_a_user_task_with_the_sample_id(lab, monkeypatch):
    name = trial(lab)["task"]
    other = lab.board.root / "another-project"
    other.mkdir()
    monkeypatch.setattr(devices, "get", lambda *a, **kw: dict(DEVICE))
    with closing(Board(other, "owner")) as board:
        create(board, name, context="Do not send this user task.")
        before = invoke(board, "work_read", {"task": name})
        with pytest.raises(Problem):
            dispatch.test_handoff(other, "spark", DEVICE["fingerprint"])
        assert invoke(board, "work_read", {"task": name}) == before
        assert exchange.status(board, name) == {"status": "unshared"}
    assert len(lab.calls) == 1


def test_first_handoff_rejects_a_changed_local_binding(lab):
    lab.device["fingerprint"] = "b" * 64
    with pytest.raises(Problem, match="device_binding_changed"):
        trial(lab)
    assert not lab.calls and not lab.queue("list")["items"]


def test_first_handoff_rechecks_the_worker_before_dispatch(lab, monkeypatch):
    def get(root, name, *, verify=True):
        if verify:
            raise Problem("device_changed")
        return dict(DEVICE)

    monkeypatch.setattr(devices, "get", get)
    item = trial(lab)
    assert item["status"] == "stale" and item["reason"] == "device_changed"
    assert item["answer_matches"] is None and not lab.calls


def read_receipt(lab, *selector):
    # A failed read must not persist a refresh, even when a reply is stale.
    before = tuple(lab.board.db.iterdump())
    sent = len(lab.calls)
    lab.lookups.clear()
    try:
        return lab.queue("receipt", *selector)
    finally:
        assert tuple(lab.board.db.iterdump()) == before
        assert len(lab.calls) == sent and not any(lab.lookups)


@pytest.mark.parametrize(
    ("options", "matches"),
    [
        (["--intent", "check", "--expect", EXPECTED], True),
        (["--intent", "check", "--expect", "different"], False),
        (["--intent", "check"], None),
        ([], None),
    ],
)
def test_receipt_shows_the_original_brief_and_untrusted_reply(lab, options, matches):
    lab.queue("add", TASK, "--device", "spark", *options)
    [item] = lab.queue("run", "--task", TASK)["items"]
    [(_, packet)] = lab.calls
    result = read_receipt(lab, TASK)
    assert result["task"] == TASK and result["review"] == item["review"]
    assert result["brief"] == packet["brief"]
    assert result["untrusted_reply"] == lab.answer
    assert result["answer_matches"] is matches
    assert "counts.txt" not in json.dumps(result)


def test_receipt_explains_which_id_to_use_without_resolving_other_tasks(lab):
    lab.queue("add", TASK, "--device", "spark")
    [item] = lab.queue("run", "--task", TASK)["items"]
    with pytest.raises(Problem, match="not_queued") as error:
        read_receipt(lab, item["review"])
    details = error.value.details
    assert "task" in details["hint"] and "review" in details["hint"]
    assert item["review"] not in str(details) and EXPECTED not in str(details)
    assert read_receipt(lab, TASK)["review"] == item["review"]
    assert len(lab.calls) == 1


def test_receipt_pins_and_source_evidence_do_not_expose_text_or_approve_work(lab):
    from local_mcp.verification import run_check

    def digest(text):
        return hashlib.sha256(text.encode()).hexdigest()

    create(
        lab.board,
        "proof",
        evidence="Prior check",
        constraints="Only whole units",
        files=["counts.txt"],
    )
    lab.queue("add", "proof", "--device", "spark")
    [item] = lab.queue("run", "--task", "proof")["items"]
    plain = read_receipt(lab, "proof")
    flags = ("--expect-version", "1", "--expect-review", item["review"])
    assert read_receipt(lab, "proof", *flags) == plain
    for bad in (("--expect-version", "2"), ("--expect-review", "other")):
        with pytest.raises(Problem, match="receipt_mismatch"):
            read_receipt(lab, "proof", "--usage", "--evidence", *bad)

    # Simulate a receipt imported by a legacy client or another transport.
    def details():
        return read_receipt(lab, "proof", "--usage", "--evidence", *flags)

    result = details()
    assert result["usage"] is None
    assert result["evidence"] == {
        "format": "relay-receipt-evidence-v1",
        "input_digest": invoke(lab.board, "work_read", {"task": "proof"})["input_digest"],
        "brief_sha256": digest(plain["brief"]),
        "constraints_sha256": digest("Only whole units"),
        "evidence_sha256": digest("Prior check"),
        "reply_sha256": digest(EXPECTED),
        "source_check": None,
    }
    assert "brief" not in result and "untrusted_reply" not in result
    for text in ("Prior check", "Only whole units", "counts.txt", EXPECTED, "The two samples"):
        assert text not in json.dumps(result)

    for code, status in [(0, "passed"), (1, "failed")]:
        proof = run_check(lab.board, "proof", [sys.executable, "-c", f"exit({code})"])
        checked = details()
        assert checked["status"] == "review" and checked["answer_matches"] is None
        assert checked["evidence"]["source_check"] == {
            "status": status,
            "argv_sha256": proof["argv_sha256"],
            "input_digest": proof["input_digest"],
        }
    for key, value in (("version", 2), ("input_digest", "0" * 64), ("task", "other")):
        lab.board.db.execute(
            "UPDATE local_checks SET body=? WHERE task='proof'",
            (json.dumps(proof | {key: value}),),
        )
        assert details()["evidence"]["source_check"] is None


def test_receipt_options_do_not_initialize_a_workspace(tmp_path):
    parser = argparse.ArgumentParser()
    dispatch.add_parser(parser.add_subparsers(required=True))
    opts = parser.parse_args(["queue", "receipt", TASK, "--usage", "--evidence"])
    with pytest.raises(Problem, match="not_queued"):
        dispatch.run(tmp_path, opts)
    assert not (tmp_path / SPACE).exists()


@pytest.mark.parametrize(("answer", "matches"), [("17", True), ("17 records", False)])
def test_receipt_selects_only_the_bound_sample_even_after_another_job(lab, answer, matches):
    lab.answer = answer
    sample = trial(lab)
    lab.answer = "Unrelated work"
    lab.queue("add", TASK, "--device", "spark")
    lab.queue("run", "--task", TASK)
    result = read_receipt(lab, "--test-device", "spark")
    assert result == read_receipt(lab, sample["task"])
    assert result["task"] == sample["task"] and result["review"] == sample["review"]
    assert result["brief"] == lab.calls[0][1]["brief"]
    assert result["untrusted_reply"] == answer and result["answer_matches"] is matches
    assert "Unrelated work" not in json.dumps(result)


@pytest.mark.parametrize("args", [(), (TASK, "--test-device", "spark")])
def test_receipt_requires_exactly_one_selector(lab, args):
    with pytest.raises(SystemExit) as error:
        read_receipt(lab, *args)
    assert error.value.code == 2


@pytest.mark.parametrize("args", [(TASK,), ("--test-device", "spark")])
def test_receipt_does_not_initialize_an_empty_project(tmp_path, args, monkeypatch):
    def local_device(root, name, *, verify=True):
        assert not verify
        return dict(DEVICE)

    monkeypatch.setattr(devices, "get", local_device)
    parser = argparse.ArgumentParser()
    dispatch.add_parser(parser.add_subparsers(required=True))
    opts = parser.parse_args(["queue", "receipt", *args])
    with pytest.raises(Problem):
        dispatch.run(tmp_path, opts)
    assert not (tmp_path / SPACE).exists()


@pytest.mark.parametrize("change", ["pending", "reply", "file", "revoked", "binding"])
def test_receipt_rejects_missing_or_stale_replies_without_echoing_text(lab, change):
    lab.answer = "Untrusted private reply"
    lab.queue("add", TASK, "--device", "spark")
    if change != "pending":
        [item] = lab.queue("run", "--task", TASK)["items"]
        if change == "reply":
            with closing(Board(lab.board.root, "codex")) as reviewer:
                invoke(reviewer, "work_claim", {"task": item["review"], "version": 1})
        elif change == "file":
            (lab.board.root / "counts.txt").write_text("Changed after the review")
        elif change == "revoked":
            exchange.revoke(lab.board.root, TASK)
        else:
            lab.device["fingerprint"] = "b" * 64
    with pytest.raises(Problem) as error:
        read_receipt(lab, TASK)
    details = json.dumps(error.value.details)
    assert lab.answer not in details and "The two samples" not in details
    with pytest.raises(Problem) as compact:
        read_receipt(lab, TASK, "--usage", "--evidence")
    assert compact.value.details == error.value.details


def test_receipt_never_uses_an_old_sample_after_device_replacement(lab):
    old = trial(lab)
    lab.device["fingerprint"] = "b" * 64
    with pytest.raises(Problem):
        read_receipt(lab, "--test-device", "spark")
    new = dispatch.test_handoff(lab.board.root, "spark", lab.device["fingerprint"])
    assert old["task"] != new["task"]
    assert read_receipt(lab, "--test-device", "spark")["task"] == new["task"]


def test_receipt_never_confuses_a_user_task_with_the_builtin_sample(lab):
    name = dispatch._sample_task("spark", DEVICE["fingerprint"])
    create(lab.board, name, context="Private project context")
    lab.answer = "17"
    lab.queue("add", name, "--device", "spark", "--intent", "check", "--expect", "17")
    lab.queue("run", "--task", name)
    assert read_receipt(lab, name)["answer_matches"] is True
    with pytest.raises(Problem, match="queue_conflict") as error:
        read_receipt(lab, "--test-device", "spark")
    assert "Private project context" not in json.dumps(error.value.details)


def test_add_only_pins_local_authorization_and_keeps_expected_text_out_of_storage(lab):
    before = invoke(lab.board, "work_read", {"task": TASK})
    result = lab.queue("add", TASK, "--device", "spark", "--intent", "check", "--expect", EXPECTED)
    check(result, "queued", "remote")
    assert not lab.row()["review"]
    assert not lab.calls and lab.lookups and not any(lab.lookups)
    state = exchange.status(lab.board, TASK)
    assert state["status"] == "open"
    offer = exchange.read(lab.board.root, TASK, state["id"])
    assert EXPECTED not in json.dumps([offer, result, lab.queue("list")])
    for path in (lab.board.root / SPACE).rglob("*"):
        if path.is_file():
            assert EXPECTED.encode() not in path.read_bytes()
    items = lab.queue("run", "--task", TASK)["items"]
    assert len(items) == 1
    check(items[0], "checked", "verified")
    assert lab.calls == [(TASK, offer)] and True in lab.lookups
    assert lab.row()["review"] == exchange.status(lab.board, TASK)["review"]
    assert invoke(lab.board, "work_read", {"task": TASK}) == before
    lab.queue("run")
    assert len(lab.calls) == 1


@pytest.mark.parametrize(
    "options",
    [
        [],
        ["--intent", "judgment"],
        ["--intent", "check"],
        ["--intent", "check", "--expect", "seventeen"],
        ["--intent", "check", "--expect", EXPECTED.upper()],
    ],
)
def test_judgment_and_inexact_checks_only_recommend_codex(lab, options, monkeypatch):
    def no_client(*args, **kwargs):
        pytest.fail("A route recommendation must not start a client")

    monkeypatch.setattr(subprocess, "Popen", no_client)
    lab.queue("add", TASK, "--device", "spark", *options)
    lab.queue("run")
    item = lab.row()
    check(item, "review", "codex")
    assert item["review"].startswith("relay-") and len(lab.calls) == 1


def test_private_and_unqueued_work_never_issue_an_offer(lab):
    create(lab.board, "another", to="codex")
    check(lab.queue("add", TASK, "--intent", "private"), "private", "local")
    lab.queue("run", "--limit", "3")
    assert not lab.calls and not lab.lookups
    assert lab.row()["review"] is None
    for task in (TASK, "another"):
        assert exchange.status(lab.board, task) == {"status": "unshared"}


@pytest.mark.parametrize("when", ["before_add", "after_add"])
def test_reuse_an_existing_answer_without_dispatch(lab, when):
    key = exchange.issue(lab.board.root, TASK)["id"]
    args = ("add", TASK, "--device", "spark", "--intent", "check", "--expect", EXPECTED)
    if when == "after_add":
        lab.queue(*args)
    receipt = exchange.reply(lab.board.root, TASK, key, EXPECTED)
    if when == "before_add":
        check(lab.queue(*args), "checked", "verified")
    lab.queue("run")
    check(lab.row(), "checked", "verified")
    assert lab.row()["review"] == receipt["task"]
    assert not lab.calls


@pytest.mark.parametrize("change", ["version", "file", "revoked", "reissued", "device"])
def test_authorization_does_not_follow_a_new_version_offer_or_device(lab, change):
    root = lab.board.root
    lab.queue("add", TASK, "--device", "spark")
    if change == "version":
        invoke(lab.board, "work_claim", {"task": TASK, "version": 1})
    elif change == "file":
        (root / "counts.txt").write_text("Updated independently")
    elif change == "device":
        lab.device["fingerprint"] = "b" * 64
    else:
        exchange.revoke(root, TASK)
        if change == "reissued":
            exchange.issue(root, TASK)
    before = exchange.status(lab.board, TASK)
    lab.queue("run")
    assert lab.row()["status"] == "stale"
    assert exchange.status(lab.board, TASK) == before
    assert not lab.calls


def test_cancellation_and_limit_only_dispatch_the_selected_tasks(lab):
    for name in ("one", "two", "three"):
        create(lab.board, name)
        lab.queue("add", name, "--device", "spark")
    lab.queue("add", TASK, "--device", "spark")
    assert lab.queue("cancel", TASK)["status"] == "cancelled"
    lab.queue("run", "--task", "three")
    assert [task for task, _ in lab.calls] == ["three"]
    lab.queue("run", "--watch", "0", "--limit", "1")
    assert len(lab.calls) == 2
    lab.queue("run")
    assert sorted(task for task, _ in lab.calls) == ["one", "three", "two"]
    assert lab.row()["status"] == "cancelled"


def fail_first_probe(lab, monkeypatch, reason):
    lab.queue("add", TASK, "--device", "spark")
    original = dispatch._get(lab.board, TASK)["offer"]
    get = devices.get

    def unavailable(root, name, *, verify=True):
        if verify:
            raise Problem(reason)
        return get(root, name, verify=False)

    with monkeypatch.context() as patch:
        patch.setattr(devices, "get", unavailable)
        with pytest.raises(Problem, match="device_check_failed_before_dispatch") as caught:
            lab.queue("run", "--task", TASK)
        assert caught.value.details["dispatched"] is False and not lab.calls
        assert lab.row()["status"] == "queued" and dispatch._get(lab.board, TASK)["started"] is None
    return original


@pytest.mark.parametrize("reason", ["worker_failed", "worker_timeout"])
def test_only_failed_fingerprint_probe_releases_a_single_claim(lab, monkeypatch, reason):
    original = fail_first_probe(lab, monkeypatch, reason)
    lab.queue("run", "--task", TASK)
    assert lab.queue("receipt", TASK)["untrusted_reply"] == EXPECTED
    assert not lab.queue("run", "--task", TASK)["items"]
    assert len(lab.calls) == 1 and lab.calls[0][1]["id"] == original


def test_single_retry_after_failed_probe_stops_on_send_timeout(lab, monkeypatch):
    offer = fail_first_probe(lab, monkeypatch, "worker_timeout")

    def lose_reply():
        raise Problem("worker_timeout")

    lab.during_send = lose_reply
    [item] = lab.queue("run", "--task", TASK)["items"]
    assert item["status"] == "uncertain" and item["reason"] == "worker_timeout"
    assert len(lab.calls) == 1 and lab.calls[0][1]["id"] == offer
    lab.during_send = None
    with pytest.raises(Problem, match="review_not_available"):
        lab.queue("receipt", TASK)
    assert not lab.queue("run", "--task", TASK)["items"]
    assert lab.row()["status"] == "uncertain"

    exchange.reply(lab.board.root, TASK, offer, EXPECTED)
    assert lab.queue("receipt", TASK)["untrusted_reply"] == EXPECTED
    assert not lab.queue("run", "--task", TASK)["items"]
    assert len(lab.calls) == 1


@pytest.mark.parametrize("selection", [(), ("--task", TASK)])
def test_timeout_cannot_be_automatically_retried(lab, selection):
    def lose_reply():
        raise Problem("worker_timeout")

    lab.during_send = lose_reply
    lab.queue("add", TASK, "--device", "spark")
    lab.queue("run", *selection)
    assert lab.row()["status"] == "uncertain" and not lab.row()["review"]
    lab.during_send = None
    lab.queue("run")
    lab.queue("run", "--task", TASK)
    duplicate = lab.queue("add", TASK, "--device", "spark")
    assert duplicate["status"] == "uncertain" and not duplicate["created"]
    lab.queue("run")
    assert len(lab.calls) == 1 and lab.row()["status"] == "uncertain"


@pytest.mark.parametrize(
    "args",
    [
        ("add", TASK),
        ("add", TASK, "--device", "spark", "--expect", EXPECTED),
        ("add", TASK, "--intent", "private", "--expect", EXPECTED),
        ("add", TASK, "--device", "spark", "--intent", "check", "--expect", " "),
        ("run", "--limit", "0"),
        ("run", "--limit", "129"),
        ("run", "--watch", "-1"),
        ("run", "--watch", "nan"),
        ("run", "--watch", "3601"),
    ],
)
def test_invalid_approval_or_polling_bounds_fail_locally(lab, args):
    with pytest.raises(Problem):
        lab.queue(*args)
    assert not lab.calls and not lab.lookups
    assert lab.queue("list")["items"] == []


def test_repeated_add_preserves_the_original_consent(lab):
    lab.queue("add", TASK, "--device", "spark")
    original = exchange.status(lab.board, TASK)
    assert not lab.queue("add", TASK, "--device", "spark")["created"]
    with pytest.raises(Problem, match="queue_conflict"):
        lab.queue("add", TASK, "--device", "other")
    with pytest.raises(Problem, match="queue_conflict"):
        lab.queue("add", TASK, "--device", "spark", "--intent", "check")
    assert exchange.status(lab.board, TASK) == original
    assert not lab.calls


def test_unready_inputs_never_create_a_job_or_offer(lab):
    (lab.board.root / "counts.txt").unlink()
    with pytest.raises(Problem):
        lab.queue("add", TASK, "--device", "spark")
    assert lab.queue("list")["items"] == []
    assert exchange.status(lab.board, TASK) == {"status": "unshared"}
    assert not lab.calls and not any(lab.lookups)


def test_a_locally_edited_review_loses_verified_status(lab):
    lab.queue("add", TASK, "--device", "spark", "--intent", "check", "--expect", EXPECTED)
    lab.queue("run")
    receipt = lab.row()
    check(receipt, "checked", "verified")
    with closing(Board(lab.board.root, "codex")) as reviewer:
        invoke(reviewer, "work_claim", {"task": receipt["review"], "version": 1})
    assert lab.row()["status"] == "stale"
    lab.queue("run")
    assert len(lab.calls) == 1


def test_empty_watch_expires_and_only_new_explicit_approvals_are_dispatched(lab, monkeypatch):
    now = 0.0
    approve_after_wait = False

    def sleep(wait):
        nonlocal now
        assert 0 < wait <= 0.5
        now += wait
        if approve_after_wait:
            lab.queue("add", TASK, "--device", "spark")

    clock = SimpleNamespace(monotonic=lambda: now, sleep=sleep, time=time.time)
    monkeypatch.setattr(dispatch, "time", clock)
    assert lab.queue("run", "--watch", "1.25")["items"] == []
    assert now == 1.25 and not lab.calls and not lab.lookups
    approve_after_wait = True
    items = lab.queue("run", "--watch", "3", "--limit", "1")["items"]
    assert len(items) == 1 and len(lab.calls) == 1
    check(items[0], "review", "codex")


def test_withdraw_in_flight_rejects_a_late_reply(lab):
    lab.queue("add", TASK, "--device", "spark")
    lab.during_send = lambda: lab.queue("cancel", TASK)
    lab.queue("run")
    item = lab.row()
    assert item["status"] == "cancelled" and item["review"] is None
    assert exchange.status(lab.board, TASK) == {"status": "revoked"}
    lab.queue("run")
    assert len(lab.calls) == 1


def test_worker_does_not_hold_a_writer_lock_or_allow_a_second_process_to_dispatch(lab):
    # Launch an independent, fully stubbed queue runner during the simulated cold start.
    child = """
import argparse, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from local_mcp import devices, dispatch, remote
def forbidden(*args, **kwargs):
    raise SystemExit(88)
remote._dispatch = remote._request = forbidden
devices.get = lambda *a, **kw: json.loads(sys.argv[3])
parser = argparse.ArgumentParser()
dispatch.add_parser(parser.add_subparsers(required=True))
dispatch.run(Path(sys.argv[2]), parser.parse_args(["queue", "run"]))
"""

    def competing_runner():
        lab.board.db.execute("PRAGMA busy_timeout=100")
        lab.board.db.execute("BEGIN IMMEDIATE")
        lab.board.db.rollback()
        subprocess.run(
            [
                sys.executable,
                "-IB",
                "-c",
                child,
                str(ROOT),
                str(lab.board.root),
                json.dumps(DEVICE),
            ],
            check=True,
            cwd=lab.board.root,
            env={"PATH": str(lab.board.root)},
            timeout=5,
            capture_output=True,
        )

    lab.queue("add", TASK, "--device", "spark")
    lab.during_send = competing_runner
    lab.queue("run")
    assert len(lab.calls) == 1
    check(lab.row(), "review", "codex")


LATE_ROWS = '{"rows":[[9,8],[17]]}'
ROW_QUERY = ("rows", TASK, "--widths", "2,1")


@pytest.mark.parametrize("recorded", [False, True], ids=["late", "recorded"])
@pytest.mark.parametrize("expected", [None, LATE_ROWS, "different"])
@pytest.mark.parametrize("reason", ["device_binding_changed", "device_not_found"])
def test_list_invalidates_replies_when_binding_is_lost(lab, recorded, expected, reason):
    options = ("--intent", "check", "--expect", expected) if expected else ()
    lab.queue("add", TASK, "--device", "spark", *options)
    offer = exchange.status(lab.board, TASK)["id"]
    review = exchange.reply(lab.board.root, TASK, offer, LATE_ROWS)["task"]
    if recorded:
        item = lab.row()
        assert item["review"] == review
        assert item["route"] == ("verified" if expected == LATE_ROWS else "codex")
    if reason == "device_binding_changed":
        lab.device["fingerprint"] = "b" * 64
    else:
        lab.device = None
    for query in (("receipt", TASK), ROW_QUERY):
        with pytest.raises(Problem, match=reason):
            lab.queue(*query)
    item = lab.row()
    check(item, "stale", "local")
    assert item["reason"] == reason and item["review"] is None
    assert lab.row() == item
    assert not lab.calls and not any(lab.lookups)


def test_list_leaves_an_unanswered_job_queued_without_looking_up_a_device(lab):
    lab.queue("add", TASK, "--device", "spark")
    lab.device = None
    lab.lookups.clear()
    check(lab.row(), "queued", "remote")
    assert not lab.calls and not lab.lookups


def test_handoff_list_pending_filters_refreshed_rows(lab):
    cases = [
        ("late-review", "review", ()),
        ("private-job", "private", ("--intent", "private")),
        ("running-job", "running", ()),
        ("late-check", "checked", ("--intent", "check", "--expect", EXPECTED)),
        ("queued-job", "queued", ()),
        ("cancelled-job", "cancelled", ()),
        ("uncertain-job", "uncertain", ()),
        ("stale-job", "stale", ()),
    ]
    for task, status, options in cases:
        create(lab.board, task)
        lab.queue("add", task, "--device", "spark", *options)
        if status in {"review", "checked"}:
            offer = exchange.status(lab.board, task)["id"]
            exchange.reply(lab.board.root, task, offer, EXPECTED)
            assert dispatch._get(lab.board, task)["status"] == "queued"
        elif status == "cancelled":
            lab.queue("cancel", task)
        elif status in {"running", "uncertain"}:
            dispatch._claim(lab.board.root, task)

    with lab.board.db:
        lab.board.db.execute(
            "UPDATE relay_jobs SET started = ? WHERE task = ?",
            (int(time.time()) - 3701, "uncertain-job"),
        )
        stale = dispatch._get(lab.board, "stale-job")
        dispatch._set(lab.board, stale, "stale", reason="device_binding_changed")

    lab.lookups.clear()
    pending = lab.queue("list", "--pending")
    assert dispatch._get(lab.board, "late-review")["status"] == "review"
    assert dispatch._get(lab.board, "late-check")["status"] == "checked"
    assert dispatch._get(lab.board, "uncertain-job")["status"] == "uncertain"
    assert not lab.calls and not any(lab.lookups)

    items = lab.queue("list")["items"]
    assert [(item["task"], item["status"]) for item in items] == [
        (task, status) for task, status, _ in cases
    ]
    pending_statuses = {"queued", "running", "uncertain", "review"}
    assert pending == {"items": [item for item in items if item["status"] in pending_statuses]}


@pytest.mark.parametrize(
    ("pending", "expected", "reason"),
    [
        ("queued", None, "independent_review"),
        ("running", "another answer", "mismatch"),
        ("uncertain", LATE_ROWS, None),
    ],
    ids=["external-review", "in-flight-mismatch", "timeout-exact-match"],
)
@pytest.mark.parametrize("command", ["receipt", "rows"])
def test_late_reply_is_readable_before_queue_refresh(lab, pending, expected, reason, command):
    options = ("--intent", "check", "--expect", expected) if expected else ()
    lab.queue("add", TASK, "--device", "spark", *options)
    if pending == "running":
        dispatch._claim(lab.board.root, TASK)
    elif pending == "uncertain":

        def lose_reply():
            raise Problem("worker_timeout")

        lab.during_send = lose_reply
        lab.queue("run", "--task", TASK)

    # The peer committed a reply but no queue runner has reconciled it yet.
    row = dispatch._get(lab.board, TASK)
    assert row["status"] == pending and row["review"] is None
    reply = exchange.reply(lab.board.root, TASK, row["offer"], LATE_ROWS)["task"]
    before = tuple(lab.board.db.iterdump())
    sent = len(lab.calls)
    lab.lookups.clear()
    if command == "rows":
        rows = lab.queue(*ROW_QUERY)
        assert rows["review"] == reply and rows["rows"] == [[9, 8], [17]]
        assert rows["semantic_check_required"] is True
        with pytest.raises(Problem, match="invalid_rows"):
            lab.queue("rows", TASK, "--widths", "1,2")
    else:
        result = lab.queue("receipt", TASK)
        check(result, "review" if reason else "checked", "codex" if reason else "verified")
        assert result["review"] == reply and result["untrusted_reply"] == LATE_ROWS
        assert result["reason"] == reason
        assert result["answer_matches"] is (None if expected is None else expected == LATE_ROWS)
    assert tuple(lab.board.db.iterdump()) == before
    assert len(lab.calls) == sent and not any(lab.lookups)


@pytest.mark.parametrize(
    "case",
    [
        "unqueued",
        "pending",
        "binding",
        "binding-after-refresh",
        "source",
        "file",
        "revoke",
        "edited",
        "wrong-review",
        "private",
        "cancelled",
        "stale",
    ],
)
def test_late_reply_does_not_bypass_local_guards(lab, case):
    board = lab.board
    if case != "unqueued":
        lab.queue("add", TASK, "--device", "spark")
    if case not in ("unqueued", "pending"):
        offer = exchange.status(board, TASK)["id"]
        review = exchange.reply(board.root, TASK, offer, LATE_ROWS)["task"]
        if case in ("binding", "binding-after-refresh"):
            if case == "binding-after-refresh":
                assert lab.row()["review"] == review
            lab.device["fingerprint"] = "b" * 64
        elif case == "source":
            invoke(board, "work_claim", {"task": TASK, "version": 1})
        elif case == "file":
            (board.root / "counts.txt").write_text("different")
        elif case == "revoke":
            exchange.revoke(board.root, TASK)
        elif case == "edited":
            with closing(Board(board.root, "codex")) as reviewer:
                invoke(reviewer, "work_claim", {"task": review, "version": 1})
        elif case == "wrong-review":
            board.db.execute("UPDATE relay_jobs SET status='review',review='relay-other'")
        else:
            board.db.execute("UPDATE relay_jobs SET status=?", (case,))
    before = tuple(board.db.iterdump())
    lab.lookups.clear()
    for query in (("receipt", TASK), ROW_QUERY):
        with pytest.raises(Problem) as error:
            lab.queue(*query)
        details = json.dumps(error.value.details)
        assert "The two samples" not in details and "[[9,8],[17]]" not in details
    assert tuple(board.db.iterdump()) == before
    assert not lab.calls and not any(lab.lookups)


@pytest.fixture
def code_review(lab, continuity):
    root = lab.board.root
    source = root / "src" / "total.py"
    test = root / "tests" / "test_total.py"
    source.parent.mkdir()
    test.parent.mkdir()
    source.write_text("result = 16\n")
    other = source.with_name("other.py")
    other.write_text("previous_work = True\n")
    pin = continuity("save", expect="new", task=TASK, split=["left", "right"])["expect"]
    lab.queue("run", "--task", "left")
    review = lab.queue("receipt", "left")["review"]
    return SimpleNamespace(source=source, test=test, other=other, pin=pin, review=review)


def _edit_total(code):
    code.source.write_text("result = 17\n")
    code.test.write_text("import total\n\ndef test_total():\n    assert total.result == 17\n")


def test_evidence_tracks_only_this_reviews_changes(lab, continuity, code_review):
    from hashlib import sha256

    from local_mcp import memory

    code = code_review
    started = continuity("begin", expect=code.pin, task="left")
    assert (started["task"], started["review"], started["expect"]) == (
        "left",
        code.review,
        code.pin,
    )
    _edit_total(code)
    with pytest.raises(Problem):  # Restarting would discard the edits we need to track.
        continuity("begin", expect=code.pin, task="left")
    done = continuity("save", expect=code.pin, task="left", complete=code.review)
    assert done["expect"] != code.pin
    code.other.write_text("previous_work = False\n")
    facts = continuity()
    assert [item["phase"] for item in facts["local_work"]] == ["completed", "waiting"]
    with pytest.raises(Problem):
        continuity("begin", expect=done["expect"], task="left")
    for path in (code.source, code.test):
        original = path.read_bytes()
        path.write_bytes(original + b"# changed\n")
        assert continuity()["local_work"][0]["phase"] == "needs_review"
        path.write_bytes(original)
        assert continuity()["local_work"][0]["phase"] == "completed"
    packet = memory.get_packet(lab.board.db, memory.CURRENT)
    public = json.dumps([started, done, facts, packet])
    for path in (code.source, code.test, code.other):
        assert path.name not in public
        assert sha256(path.read_bytes()).hexdigest() not in public
    assert "result = 17" not in public and EXPECTED not in public
    assert code.review not in json.dumps(packet)
    assert len(lab.calls) == 1


def test_evidence_requires_the_active_task_and_review(lab, continuity, code_review):
    code = code_review
    with pytest.raises(Problem):  # Waiting on the worker.
        continuity("begin", expect=code.pin, task="right")
    with pytest.raises(Problem):
        continuity("begin", expect="0" * 64, task="left")
    lab.queue("run", "--task", "right")
    right = lab.queue("receipt", "right")["review"]
    continuity("begin", expect=code.pin, task="left")
    _edit_total(code)
    with pytest.raises(Problem):
        continuity("save", expect=code.pin, task="right", complete=right)
    with pytest.raises(Problem):
        continuity("save", expect=code.pin, task="left", complete=right)
    updated = continuity("save", expect=code.pin, task="left", rewrite="focused")["expect"]
    lab.queue("run", "--task", "focused")
    revised = lab.queue("receipt", "focused")["review"]
    with pytest.raises(Problem):
        continuity("save", expect=code.pin, task="left", complete=code.review)
    with pytest.raises(Problem):  # The replacement cannot inherit the old task's edits.
        continuity("save", expect=updated, task="focused", complete=revised)
    assert continuity("begin", expect=updated, task="focused")["review"] == revised


@pytest.mark.parametrize(
    "case", ["no-change", "no-test", "no-source", "unrelated", "two-pairs", "symlink", "too-many"]
)
def test_evidence_refuses_incomplete_or_ambiguous_changes(continuity, code_review, case):
    code = code_review
    continuity("begin", expect=code.pin, task="left")
    if case != "no-change":
        _edit_total(code)
    if case == "no-test":
        code.test.unlink()
    elif case == "no-source":
        code.source.write_text("result = 16\n")
    elif case == "unrelated":
        code.other.write_text("unrelated_work = True\n")
    elif case == "two-pairs":
        code.other.write_text("independent = True\n")
        code.test.with_name("test_other.py").write_text(
            "import other\n\ndef test_other():\n    assert other.independent\n"
        )
    elif case == "symlink":
        code.test.unlink()
        code.test.symlink_to(code.source)
    elif case == "too-many":
        for n in range(7):
            code.test.with_name(f"test_more_{n}.py").write_bytes(code.test.read_bytes())
    before = continuity()
    with pytest.raises(Problem) as failure:
        continuity("save", expect=code.pin, task="left", complete=code.review)
    assert code.test.name not in json.dumps(failure.value.details)
    assert continuity() == before
    assert before["local_work"][0]["phase"] == "needs_review"


def test_restoring_original_evidence_releases_the_interval(lab, continuity, code_review):
    code = code_review
    continuity("begin", expect=code.pin, task="left")
    _edit_total(code)
    done = continuity("save", expect=code.pin, task="left", complete=code.review)
    code.source.write_text("result = 18\n")
    code.test.write_text("# a different test\n")
    continuity("begin", expect=done["expect"], task="left")
    _edit_total(code)
    again = continuity("save", expect=done["expect"], task="left", complete=code.review)
    assert not again["changed"]
    lab.queue("run", "--task", "right")
    assert continuity("begin", expect=again["expect"], task="right")["task"] == "right"


def test_rediscovery_cannot_drop_an_earlier_dependency(continuity, code_review):
    code = code_review
    _edit_total(code)
    checked = ["src/total.py", "tests/test_total.py", "src/other.py"]
    done = continuity("save", expect=code.pin, task="left", complete=code.review, files=checked)
    code.other.write_text("updated_input = True\n")
    continuity("begin", expect=done["expect"], task="left")
    for path in (code.source, code.test):
        path.write_bytes(path.read_bytes() + b"# use new input\n")
    with pytest.raises(Problem):
        continuity("save", expect=done["expect"], task="left", complete=code.review)
    assert continuity()["local_work"][0]["phase"] == "needs_review"
    continuity("save", expect=done["expect"], task="left", complete=code.review, files=checked)
    assert continuity()["local_work"][0]["phase"] == "completed"


def test_reply_line_endings_match_expected_without_rewriting_old_receipts(lab, monkeypatch):
    add = ("add", TASK, "--device", "spark", "--intent", "check", "--expect", "one\r\ntwo")
    lab.queue(*add)
    assert lab.queue(*add[:-1], "one\ntwo")["created"] is False
    lab.answer = "one\rtwo"
    lab.queue("run", "--task", TASK)
    assert lab.queue("receipt", TASK)["answer_matches"] is True

    create(lab.board, "legacy")
    legacy = ("add", "legacy", *add[2:])
    with monkeypatch.context() as patch:
        patch.setattr(exchange, "canonical_answer", str.strip)
        lab.queue(*legacy)
    assert lab.queue(*legacy)["created"] is False
    with pytest.raises(Problem, match="queue_conflict"):
        lab.queue(*legacy[:-1], "one\nother")
