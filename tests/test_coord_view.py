"""The coordination board only publishes escaped, public summary fields."""

from copy import deepcopy

import pytest

from local_mcp.coord_view import render

_TIME = "2027-01-02T13:15:00Z"


def _board():
    return {
        "revision": 8,
        "at": _TIME,
        "coordinator_bound": False,
        "continuous": False,
        "members": ["client", "server"],
        "joined": ["client"],
        "paused": False,
        "posts": {},
        "resources": {},
        "cases": {},
        "reports": [],
    }


def _full():
    board = _board()
    board.update(coordinator_bound=True, continuous=True, joined=["client", "server"])
    post = {"version": 1, "text": "Running local checks.", "at": _TIME}
    board["posts"]["client"] = post
    board["resources"]["gpu"] = dict(post, owner="server", text="One run left.")
    board["resources"]["staging"] = dict(post, owner=None, text="Available again.")
    case = {
        "id": "rollout",
        "version": 3,
        "question": "Ship today?",
        "state": "needs_user",
        "positions": {"client": "Ship today", "server": "Wait for QA"},
        "approval": True,
        "reason": "Timing conflict",
        "turn": None,
        "confirmed": [],
        "resolution": "",
    }
    board["cases"]["logging"] = dict(
        case,
        id="logging",
        question="Change logs?",
        state="agreed",
        approval=False,
        resolution="Keep logging",
        confirmed=["client"],
    )
    board["cases"]["rollout"] = case
    report = {
        "id": "smoke",
        "role": "client",
        "at": _TIME,
        "conclusion": "Local tests passed.",
        "evidence": "8/8 locally, staging untested.",
        "dependency": "Wait for the server.",
        "plan": "Test staging.",
        "continuation": "blocked",
    }
    board["reports"] = [report, dict(report, id="unit", continuation="started")]
    return board


def test_offline_empty_snapshot_in_both_languages():
    board = _board()
    en = render(board)
    assert '<html lang="en">' in en
    assert "No decisions needed." in en
    assert "No completion reports yet." in en
    assert "No coordinator" in en
    assert "Joined · No updates" in en and "Awaiting member" in en
    assert "default-src 'none'" in en
    assert not any(tag in en for tag in ("<script", "<link", "<iframe", "<form", "http:", "https:"))
    zh = render(board, "zh")
    assert '<html lang="zh-CN">' in zh
    assert "当前没有需要你决定的事项。" in zh
    assert "还没有完工报告。" in zh
    assert "手动模式" in zh
    with pytest.raises(ValueError):
        render(board, "fr")


def test_decisions_first_and_preserve_report_order():
    board = _full()
    original = deepcopy(board)
    page = render(board)
    assert board == original
    assert render(board) == page
    assert page.index("Ship today?") < page.index("Running local checks.") < page.index("gpu")
    assert page.index("gpu") < page.index("smoke") < page.index("unit") < page.index("Change logs?")
    for value in (
        "2027-01-02 13:15:00 UTC",
        "Wait for QA",
        "Human approval required",
        "Timing conflict",
        "Keep logging",
        "Confirmed by",
        "Reserved by",
        "Released",
        "Auto-continue on",
        "8/8 locally, staging untested.",
        "Wait for the server.",
        "Test staging.",
        "Blocked",
        "Next step started",
    ):
        assert value in page
    board["paused"] = True
    zh = render(board, "zh")
    assert "已暂停" in zh and "自动接续已开启" not in zh
    assert "占用方" in zh and "已释放" in zh
    assert "验证与局限" in zh and "暂时受阻" in zh and "下一步已开始" in zh


def test_no_untrusted_markup_or_private_details():
    board = _full()
    board.update(thread_id="private-thread", transcript="private-chat")
    board["reports"][0].update(
        plan='<img src=x onerror="oops"> & \u202evote',
        dependency="name＠example.com",
        evidence="/Users/private/evidence",
        chat="private-summary",
    )
    board["posts"]["client"]["text"] = "password=private-key"
    board["cases"]["rollout"]["question"] = "12345678-1234-1234-1234-123456789abc"
    board["cases"]["rollout"]["positions"]["<code>"] = "مرحبا"
    board["resources"]["gpu"]["owner"] = {"id": "private-owner"}
    page = render(board)
    assert '<bdi dir="auto">&lt;img src=x onerror=&quot;oops&quot;&gt; &amp; �vote</bdi>' in page
    assert "&lt;code&gt;" in page and '<bdi dir="auto">مرحبا</bdi>' in page
    for value in ("private", "<img", "\u202e", "example.com", "12345678", "<code>"):
        assert value not in page
    assert "[redacted]" in page


def test_receipts_and_settled_approvals_are_not_open_decisions():
    board = _full()
    item = board["cases"]["rollout"]
    item.update(state="decided", resolution="Check tomorrow")
    page = render(board)
    assert "No decisions needed." in page and "Human approval required" not in page
    assert "Check tomorrow" in page and "Awaiting confirmation" in page
    board["cases"].pop("logging")
    item.update(state="closed", confirmed=["client", "server"])
    page = render(board)
    assert "Awaiting confirmation" not in page
    assert "Confirmed by" in page and "Closed" in page


def test_only_show_replying_roles_for_the_current_post():
    board = _full()
    board["at"] = "2027-01-02T13:15:00+00:00"
    board["replies"] = {"client": {"server": {"version": 1, "text": "private-reply"}}}
    en = render(board)
    assert "Replies from" in en and "private-reply" not in en
    assert "+00:00" not in en
    board["posts"]["client"]["version"] = 2
    assert "Replies from" not in render(board)
