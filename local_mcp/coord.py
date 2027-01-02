"""Local, opt-in session coordination. The host owns scheduling and delivery."""

import json
import os
import re
import secrets
import time
import unicodedata
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from local_mcp import coord_cases, muse, server
from local_mcp.store import Board, Problem, content_id

LEAD = "coordinator"
LEASE = 120
REMINDER = 300
READS = ("status", "scan", "board")
STAGES = ("ready", "started", "blocked", "complete")


def add_parser(cmd):
    sub = cmd.add_parser(
        "coord", help="Coordinate local sessions, reports and human decisions", allow_abbrev=False
    ).add_subparsers(dest="action", required=True)

    def command(name, help_text, *fields):
        p = sub.add_parser(name, help=help_text, description=help_text, allow_abbrev=False)
        for field in fields:
            p.add_argument(field, type=int if field == "version" else str)
        return p

    for name, help_text in (
        ("demo", "Write an offline sample without opening the project board"),
        ("board", "Export a private, read-only HTML snapshot"),
    ):
        p = command(name, help_text)
        p.add_argument("--lang", choices=("en", "zh"), default="en")
        p.add_argument("--output", type=Path, required=True, help="New HTML file")
    p = command("init", "Bind this session as coordinator in the current project")
    p.add_argument("--member", action="append", required=True, help="Repeat for 2 to 12 roles")
    p.add_argument(
        "--continuous", action="store_true", help="Allow reminders to resume approved work"
    )
    command("join", "Bind this session to its assigned role", "role")
    command("status", "Read the board without session IDs or delivery credentials")
    command("pause", "Pause coordination and cancel outstanding delivery leases")
    command("resume", "Resume a paused board")
    command("mode", "Control follow-up reminders").add_argument(
        "mode", choices=("manual", "continuous")
    )
    command("post", "Share a short update", "text")
    command("ack", "Reply to the current version of a member update", "member", "version", "text")
    command("reserve", "Reserve one free shared resource", "resource", "text")
    command("release", "Release your reservation", "resource", "version", "text")
    p = command(
        "finish",
        "File a verified milestone and next plan",
        "id",
        "conclusion",
        "evidence",
        "plan",
        "dependency",
    )
    flag = p.add_mutually_exclusive_group()
    flag.add_argument("--complete", action="store_true", help="No follow-up")
    flag.add_argument("--blocked", action="store_true", help="Follow-up must wait")
    command("next", "Record actual progress on your latest plan", "id").add_argument(
        "stage", choices=STAGES
    )
    coord_cases.add_commands(sub)
    command("scan", "Read pending events without claiming them").add_argument(
        "--wait", type=int, default=0, help="Wait up to 300 seconds for work"
    )
    command("take", "Claim a current event for delivery for 120 seconds", "event")
    command("sent", "Confirm delivery after the host accepts the event", "event", "receipt")


def _session():
    value = os.environ.get("RELAY_SESSION_ID", os.environ.get("CODEX_THREAD_ID", ""))
    if not re.fullmatch(r"[!-~]{1,256}", value):
        raise Problem("coord_session_required", source="RELAY_SESSION_ID or CODEX_THREAD_ID")
    return content_id(["coord", value])


def _name(value):
    if not re.fullmatch("[a-z][a-z0-9_-]{0,31}", value) or muse.SENSITIVE.search(value):
        raise Problem("coord_invalid_name")
    return value


def _text(value):
    if (
        not server.valid(value, server.string(480, "short summary"))
        or not value.isprintable()
        or muse.SENSITIVE.search(value)
        or muse.SENSITIVE.search(unicodedata.normalize("NFKC", value))
    ):
        raise Problem("coord_invalid_text")
    return value.strip()


def _stamp(now):
    return datetime.fromtimestamp(now, UTC).isoformat(timespec="seconds")


def _new(members, session, continuous):
    if not 2 <= len(members) <= 12 or LEAD in members or len(set(members)) != len(members):
        raise Problem("coord_invalid_members")
    return {
        "schema": 1,
        "revision": 0,
        "members": [_name(name) for name in members],
        "continuous": continuous,
        "paused": False,
        "bindings": {LEAD: session},
        "posts": {},
        "replies": {},
        "resources": {},
        "cases": {},
        "reports": [],
        "delivery": {},
    }


def _snapshot(state):
    view = {k: v for k, v in state.items() if k not in ("bindings", "delivery", "schema")}
    view["coordinator_bound"] = LEAD in state["bindings"]
    view["joined"] = [role for role in state["members"] if role in state["bindings"]]
    return view


def _member_update(state, actor, args, at):
    if actor == LEAD:
        raise Problem("coord_member_required")
    posts = state["posts"]
    if args.action == "post":
        version = posts.get(actor, {}).get("version", 0) + 1
        posts[actor] = {"version": version, "text": _text(args.text), "at": at}
        state["replies"][actor] = {}
        return posts[actor]
    if args.action == "ack":
        post = posts.get(args.member)
        if not post or args.member == actor or post["version"] != args.version:
            raise Problem("coord_invalid_post")
        replies = state["replies"][args.member]
        if actor in replies:
            raise Problem("coord_already_replied")
        replies[actor] = {"version": args.version, "text": _text(args.text), "at": at}
        return replies[actor]
    key = _name(args.resource)
    prior = state["resources"].get(key, {"version": 0, "owner": None})
    if args.action == "reserve":
        if prior["owner"] is not None:
            raise Problem("coord_busy", owner=prior["owner"], version=prior["version"])
        owner = actor
    else:
        if prior["owner"] != actor or prior["version"] != args.version:
            raise Problem("coord_not_current_owner")
        owner = None
    item = {"version": prior["version"] + 1, "text": _text(args.text), "owner": owner, "at": at}
    state["resources"][key] = item
    return item


def _report(state, actor, args, at):
    if actor == LEAD:
        raise Problem("coord_member_required")
    reports = state["reports"]
    key = _name(args.id)
    latest = next((r for r in reports if r["role"] == actor), None)
    if args.action == "next":
        if not latest or latest["id"] != key or latest["continuation"] == "complete":
            raise Problem("coord_not_current_plan")
        if args.stage == "ready":
            if latest["continuation"] != "blocked":
                raise Problem("coord_not_blocked")
            latest["round"] += 1
            latest["continuation"] = "ready" if state["continuous"] else "manual"
        else:
            latest["continuation"] = args.stage
        return latest
    fields = {
        name: _text(getattr(args, name))
        for name in ("conclusion", "evidence", "plan", "dependency")
    }
    fields["followup"] = "complete" if args.complete else "blocked" if args.blocked else "planned"
    for prior in reports:
        if prior["role"] == actor and prior["id"] == key:
            if any(prior[k] != v for k, v in fields.items()):
                raise Problem("coord_report_exists")
            return prior
    stage = fields["followup"]
    if stage == "planned":
        stage = "ready" if state["continuous"] else "manual"
    report = dict(fields, role=actor, id=key, at=at, continuation=stage, round=1)
    reports.insert(0, report)
    return report


def _pending(state, actor, now):
    """Compute only live events. Superseded versions cannot be claimed or acknowledged."""
    if state["paused"]:
        return
    if actor != LEAD:
        for role, post in state["posts"].items():
            if role != actor and actor not in state["replies"][role]:
                yield {"kind": "post", "role": role, **post}
        for case in state["cases"].values():
            if actor in coord_cases.todo(case):
                yield {"kind": "respond", "case": case}
        return

    held = set()
    for case in state["cases"].values():
        key = f"{case['id']}:{case['version']}"
        if case["state"] == "needs_user":
            held.update(case["positions"])
            yield {"event": f"decision:{key}", "kind": "decision", "case": case}
        else:
            responders = coord_cases.todo(case)
            held.update(responders)
            if case["state"] == "negotiating":
                held.add(case["peer"])
                held.add(case["proposer"])
            # One confirmation must not prompt the other member a second time.
            if case["state"] == "decided":
                key = f"{case['id']}:{case['version'] - len(case['confirmed'])}"
            age = now - datetime.fromisoformat(case["at"]).timestamp()
            if age >= REMINDER:
                for role in responders:
                    if role in state["bindings"]:
                        yield {
                            "event": f"remind:{key}:{role}",
                            "kind": "remind",
                            "target": role,
                            "case": case,
                        }

    seen = set()
    for report in state["reports"]:
        role = report["role"]
        key = f"{role}:{report['id']}"
        if state["delivery"].get(f"report:{key}") != "sent":
            yield {"event": f"report:{key}", "kind": "report", "report": report}
        elif (
            state["continuous"]
            and role not in seen
            and role not in held
            and report["continuation"] == "ready"
        ):
            if report["round"] > 1:
                key += f":{report['round']}"
            yield {
                "event": f"continue:{key}",
                "kind": "continue",
                "target": role,
                "id": report["id"],
            }
        seen.add(role)


def _scan(state, actor, now):
    events = []
    waiting = []
    for item in _pending(state, actor, now):
        delivery = state["delivery"].get(item.get("event"))
        if delivery == "sent":
            if item["kind"] == "decision":
                waiting.append(item["event"])
        elif not delivery or delivery["until"] <= now:
            events.append(item)
    return {"events": events, "waiting": waiting}


def _deliver(state, actor, args, now):
    if actor != LEAD:
        raise Problem("coord_coordinator_required")
    key = args.event
    item = next((i for i in _pending(state, actor, now) if i["event"] == key), None)
    record = state["delivery"].get(key)
    if item is None or record == "sent":
        raise Problem("coord_event_not_pending")
    live = record and record["until"] > now
    if args.action == "take":
        if live:
            raise Problem("coord_claimed")
        receipt = secrets.token_hex(16)
        state["delivery"][key] = {"until": now + LEASE, "digest": content_id(receipt)}
        return {**item, "receipt": receipt, "expires": _stamp(now + LEASE)}
    if not live or record["digest"] != content_id(args.receipt):
        raise Problem("coord_invalid_receipt")
    state["delivery"][key] = "sent"
    return {"sent": key}


def _change(state, actor, args, now):
    action = args.action
    if action in ("pause", "resume", "mode"):
        if actor != LEAD:
            raise Problem("coord_coordinator_required")
        if action == "mode":
            state["continuous"] = args.mode == "continuous"
            if not state["continuous"]:
                # Turning reminders back on must not revive plans from a previous run.
                for report in state["reports"]:
                    if report["continuation"] == "ready":
                        report["continuation"] = "manual"
                state["delivery"] = {
                    key: value
                    for key, value in state["delivery"].items()
                    if value == "sent" or not key.startswith("continue:")
                }
        else:
            state["paused"] = action == "pause"
            if state["paused"]:
                state["delivery"] = {k: v for k, v in state["delivery"].items() if v == "sent"}
        return {"paused": state["paused"], "continuous": state["continuous"]}
    if state["paused"] and action != "release":
        raise Problem("coord_paused")
    if action in ("take", "sent"):
        return _deliver(state, actor, args, now)
    if action in coord_cases.ACTIONS:
        if action == "propose" and args.peer not in state["bindings"]:
            raise Problem("coord_peer_not_joined")
        item = coord_cases.apply(state, actor, args)
        if action != "confirm":
            item["at"] = _stamp(now)
        return {"case": item}
    if action in ("finish", "next"):
        return {"report": _report(state, actor, args, _stamp(now))}
    return {"update": _member_update(state, actor, args, _stamp(now))}


def _load(db):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='relay_coord'"
    ).fetchone():
        return None
    row = db.execute("SELECT body, digest FROM relay_coord WHERE id=1").fetchone()
    if not row:
        raise Problem("coord_invalid_board")
    try:
        state = server.strict_json(row["body"])
        if state["schema"] != 1 or content_id(state) != row["digest"]:
            raise ValueError
        coord_cases.validate(state)
        for case in state["cases"].values():
            if datetime.fromisoformat(case["at"]).tzinfo is None:
                raise ValueError
    except (KeyError, ValueError, TypeError, AttributeError, RecursionError) as exc:
        raise Problem("coord_invalid_board") from exc
    return state


def _store(db, state, now):
    state["revision"] += 1
    state["at"] = _stamp(now)
    db.execute(
        "INSERT OR REPLACE INTO relay_coord(id, body, digest) VALUES (1, ?, ?)",
        (json.dumps(state, ensure_ascii=False), content_id(state)),
    )


def _call(root, args, session):
    read = args.action in READS
    try:
        workspace = Board(root, "coord", read_only=read)
    except FileNotFoundError as exc:
        raise Problem("coord_not_initialized") from exc
    with closing(workspace), workspace.db as db:
        db.execute("BEGIN" if read else "BEGIN IMMEDIATE")
        now = int(time.time())
        state = _load(db)
        if args.action == "init":
            if state is not None:
                raise Problem("coord_already_initialized")
            state = _new(args.member, session, args.continuous)
            db.execute(
                "CREATE TABLE relay_coord(id INTEGER PRIMARY KEY, body TEXT NOT NULL, digest TEXT NOT NULL)"
            )
            actor = LEAD
            result = {"members": state["members"], "continuous": state["continuous"]}
        elif not state:
            raise Problem("coord_not_initialized")
        else:
            bindings = state["bindings"]
            actor = next((r for r, key in bindings.items() if key == session), None)
            if args.action == "join":
                if state["paused"]:
                    raise Problem("coord_paused")
                if args.role not in state["members"] or actor or args.role in bindings:
                    raise Problem("coord_role_unavailable")
                actor = args.role
                bindings[actor] = session
                result = {"joined": actor}
            elif not actor:
                raise Problem("coord_join_required")
            elif args.action in ("status", "board"):
                result = _snapshot(state)
            elif args.action == "scan":
                result = {
                    "paused": state["paused"],
                    "continuous": state["continuous"],
                    **_scan(state, actor, now),
                }
            else:
                result = _change(state, actor, args, now)
        if not read:
            _store(db, state, now)
        return {"role": actor, "revision": state["revision"], **result}


def _export(snapshot, args):
    from local_mcp.coord_view import render

    html = render(snapshot, args.lang)
    if args.output.suffix.lower() not in (".html", ".htm"):
        raise Problem("coord_html_required")
    try:
        fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise Problem("coord_output_exists") from exc
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(html)
    return {"exported": args.action, "revision": snapshot["revision"], "lang": args.lang}


def run(root, args):
    if args.action == "demo":
        return _export(_demo(args.lang), args)
    session = _session()
    if args.action == "scan":
        if not 0 <= args.wait <= 300:
            raise Problem("coord_invalid_wait")
        deadline = time.monotonic() + args.wait
        while True:
            result = _call(root, args, session)
            left = deadline - time.monotonic()
            if result["events"] or result["paused"] or left <= 0:
                return result
            time.sleep(min(1, left))
    result = _call(root, args, session)
    return _export(result, args) if args.action == "board" else result


def _demo(lang):
    """Exercise the same parser, storage and transition rules against disposable data."""
    import argparse
    import tempfile

    parser = argparse.ArgumentParser()
    add_parser(parser.add_subparsers())

    def tr(en, zh):
        return zh if lang == "zh" else en

    with tempfile.TemporaryDirectory() as folder:

        def run_as(role, *args):
            return _call(Path(folder), parser.parse_args(["coord", *args]), content_id(role))

        run_as(LEAD, "init", "--member", "checkout", "--member", "invoice", "--continuous")
        for member in ("checkout", "invoice"):
            run_as(member, "join", member)
        run_as("checkout", "reserve", "staging", tr("Checking totals.", "核对订单总额。"))
        run_as(
            "checkout",
            "finish",
            "totals",
            tr("The order discount is 21¢.", "整单优惠为 21 美分。"),
            tr(
                "4/4 checks passed on two $1.05 items at 10% off. Refunds untested.",
                "两件商品单价均为 1.05 美元，九折用例通过 4/4，尚未覆盖退款。",
            ),
            tr("Add cases for odd quantities.", "补充奇数件商品的测试。"),
            tr("Independent of the refund rule.", "不依赖退款规则。"),
        )
        run_as("checkout", "release", "staging", "1", tr("Totals verified.", "订单总额核对完毕。"))
        run_as("checkout", "next", "totals", "started")
        run_as(
            "checkout", "post", tr("Checking orders with three items.", "正在验证三件商品的订单。")
        )
        run_as(
            "invoice",
            "reserve",
            "staging",
            tr("Replaying refunds on sample orders.", "用样例订单复核退款金额。"),
        )
        run_as(
            "invoice",
            "finish",
            "split",
            tr("Rounding each line gives a 22¢ discount.", "逐行舍入后优惠为 22 美分。"),
            tr(
                "4/4 unit checks passed. The two services differ by 1¢ on the same order.",
                "单测通过 4/4。同一订单在两个服务里相差 1 美分。",
            ),
            tr(
                "Test returning one item under the approved rule.", "按选定规则验证只退一件的金额。"
            ),
            tr("The refund policy needs a decision.", "等待退款规则确定。"),
            "--blocked",
        )
        run_as("invoice", "post", tr("Reproduced the 1¢ difference.", "已复现 1 美分的差额。"))
        run_as(
            "invoice",
            "propose",
            "rounding",
            "checkout",
            tr("Where should we round?", "优惠金额在哪一步舍入？"),
            tr("Round once per order.", "按整单舍入。"),
        )
        run_as(
            "checkout",
            "agree",
            "rounding",
            "1",
            tr("Matches the advertised total.", "与顾客看到的总价一致。"),
        )
        run_as("invoice", "confirm", "rounding", "2")
        run_as(
            "checkout",
            "propose",
            "refund",
            "invoice",
            tr("Which item gets the extra cent of discount?", "多出来的 1 美分优惠给哪一件商品？"),
            tr(
                "Use the first line so the receipt is easy to explain.",
                "给订单第一行，方便顾客核对小票。",
            ),
            "--approval",
        )
        run_as(
            "invoice",
            "counter",
            "refund",
            "1",
            tr(
                "Use the lowest item ID so reordering never changes the refund.",
                "给编号最小的商品，调整顺序也不影响退款。",
            ),
        )
        run_as(
            "checkout",
            "escalate",
            "refund",
            "2",
            tr(
                "The two rules change the refund for one returned item.",
                "只退一件时，两种规则的退款额不同。",
            ),
        )
        return {**run_as(LEAD, "status"), "demo": True}
