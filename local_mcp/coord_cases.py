"""Two members negotiate a versioned question. Only their coordinator records a human reply."""

import re
import unicodedata
from copy import deepcopy

from local_mcp import muse, server
from local_mcp.store import Problem

_HELP = {
    "propose": "Ask another member about one proposed plan",
    "counter": "Suggest a different plan and pass the turn back",
    "agree": "Accept the other member's current plan",
    "escalate": "Refer two conflicting proposals to the user",
    "withdraw": "Withdraw your unresolved proposal",
    "decide": "Record the user's explicit answer as coordinator",
    "confirm": "Acknowledge the agreed plan or human decision",
}
ACTIONS = tuple(_HELP)
_FIELDS = {
    "id",
    "version",
    "state",
    "proposer",
    "peer",
    "question",
    "positions",
    "turn",
    "approval",
    "reason",
    "resolution",
    "confirmed",
}


def add_commands(sub):
    for action, help_text in _HELP.items():
        p = sub.add_parser(action, allow_abbrev=False, help=help_text, description=help_text)
        p.set_defaults(action=action)
        p.add_argument("id", help="Short lowercase case ID")
        if action == "propose":
            p.add_argument("peer", help="Another member of this board")
            p.add_argument("question")
            p.add_argument("plan")
            p.add_argument(
                "--approval", action="store_true", help="Require a human decision even on agreement"
            )
            continue
        p.add_argument("version", type=int, help="Current case version")
        if action in ("agree", "counter"):
            p.add_argument("--approval", action="store_true", help="Require human approval")
        if action == "counter":
            p.add_argument("plan")
        elif action == "decide":
            p.add_argument("answer")
            p.add_argument(
                "--human", required=True, action="store_true", help="The user gave this answer"
            )
        elif action != "confirm":
            p.add_argument("reason")


def todo(case):
    """Members with a pending response. The human decision queue is separate."""
    if case["state"] == "negotiating":
        return [case["turn"]]
    if case["state"] in ("decided", "agreed"):
        pair = (case["proposer"], case["peer"])
        return [member for member in pair if member not in case["confirmed"]]
    return []


def _identifier(value):
    return (
        isinstance(value, str)
        and re.fullmatch("[a-z][a-z0-9_-]{0,31}", value)
        and not muse.SENSITIVE.search(value)
    )


def _safe_text(value):
    return (
        server.valid(value, server.string(240, "short summary"))
        and value.isprintable()
        and not muse.SENSITIVE.search(value)
        and not muse.SENSITIVE.search(unicodedata.normalize("NFKC", value))
    )


def _text(value):
    if not _safe_text(value):
        raise Problem("coord_invalid_case_text")
    return value.strip()


def _normalized(plan):
    # Ignore presentation differences. Do not infer semantic equivalence or change case.
    return " ".join(unicodedata.normalize("NFKC", plan).split()).rstrip("。.").strip()


def _require(condition):
    if not condition:
        raise Problem("coord_invalid_case")


def _validate_case(key, case, members):
    _require(isinstance(case, dict) and case.keys() - {"at"} == _FIELDS)
    _require(_identifier(key) and case["id"] == key)
    pair = case["proposer"], case["peer"]
    _require(pair[0] != pair[1] and "coordinator" not in pair)
    _require(all(_identifier(role) and role in members for role in pair))
    version, status, approval = case["version"], case["state"], case["approval"]
    _require(type(version) is int and version > 0 and type(approval) is bool)
    _require(status in ("negotiating", "withdrawn", "agreed", "needs_user", "decided", "closed"))
    positions, confirmed = case["positions"], case["confirmed"]
    _require(isinstance(positions, dict) and {pair[0]} <= positions.keys() <= set(pair))
    _require(isinstance(confirmed, list) and all(role in pair for role in confirmed))
    _require(len(confirmed) == len(set(confirmed)))
    reason, resolution = case["reason"], case["resolution"]
    for text in (case["question"], *positions.values()):
        _require(_safe_text(text) and text.strip() == text)
    for text in (reason, resolution):
        _require(text == "" or (_safe_text(text) and text.strip() == text))
    _require(bool(reason) == (status != "negotiating"))
    _require(bool(resolution) == (status in ("decided", "agreed", "closed")))

    both = len(positions) == 2
    same = both and positions[pair[0]] == positions[pair[1]]
    if both and not same:
        _require(_normalized(positions[pair[0]]) != _normalized(positions[pair[1]]))
    if status == "negotiating":
        # Each counter increments the version and passes the turn to the other member.
        _require(case["turn"] == pair[version % 2] and not confirmed)
        _require(both == (version > 1) and not same)
        return
    _require(case["turn"] is None)
    if status == "withdrawn":
        _require(not confirmed and version >= 2 and both == (version > 2))
        _require(not same or approval)
        return

    _require(both and (len(confirmed) == 2) == (status == "closed"))
    if same and not approval:
        # The agreeing member was the first to confirm, on their own turn.
        previous = version - len(confirmed)
        _require(status in ("agreed", "closed") and resolution == positions[pair[0]])
        _require(previous >= 1 and confirmed and confirmed[0] == pair[previous % 2])
    else:
        # A human reply and each receipt add one version after raising a question.
        _require(status in ("needs_user", "decided", "closed"))
        _require(status != "needs_user" or not confirmed)
        raised = version - len(confirmed) - int(status != "needs_user")
        _require(raised >= (2 if same else 3))


def validate(state):
    """Check persisted cases before routing a reminder or requesting a decision."""
    _require(isinstance(state, dict) and isinstance(state.get("members"), list))
    _require(isinstance(state.get("cases"), dict))
    for key, case in state["cases"].items():
        _validate_case(key, case, state["members"])


def _propose(state, actor, args):
    if (
        not _identifier(actor)
        or not _identifier(args.peer)
        or actor not in state["members"]
        or args.peer not in state["members"]
        or actor == args.peer
        or "coordinator" in (actor, args.peer)
    ):
        raise Problem("coord_invalid_pair")
    if args.id in state["cases"]:
        raise Problem("coord_case_exists")
    if type(args.approval) is not bool:
        raise Problem("coord_invalid_approval")
    return {
        "id": args.id,
        "version": 1,
        "state": "negotiating",
        "proposer": actor,
        "peer": args.peer,
        "question": _text(args.question),
        "positions": {actor: _text(args.plan)},
        "turn": args.peer,
        "approval": args.approval,
        "reason": "",
        "resolution": "",
        "confirmed": [],
    }


def _respond(case, actor, args):
    if case["state"] != "negotiating" or case["turn"] != actor:
        raise Problem("coord_not_your_turn")
    other = case["peer"] if actor == case["proposer"] else case["proposer"]
    positions = case["positions"]
    plan = positions[other]
    if args.action in ("agree", "counter") and args.approval:
        case["approval"] = True
    if args.action == "counter":
        alternative = _text(args.plan)
        if _normalized(alternative) == _normalized(plan):
            raise Problem("coord_same_plan_use_agree")
        if actor in positions and _normalized(alternative) == _normalized(positions[actor]):
            raise Problem("coord_unchanged_plan")
        positions[actor] = alternative
        case["turn"] = other
        return
    if args.action == "escalate":
        if actor not in positions or _normalized(plan) == _normalized(positions[actor]):
            raise Problem("coord_distinct_positions_required")
        case["state"] = "needs_user"
    else:
        positions[actor] = plan
        if case["approval"]:
            case["state"] = "needs_user"
        else:
            case.update(state="agreed", resolution=plan, confirmed=[actor])
    case.update(reason=_text(args.reason), turn=None)


def _update(case, actor, args):
    if args.action == "decide":
        if actor != "coordinator" or case["state"] != "needs_user" or args.human is not True:
            raise Problem("coord_human_decision_required")
        case.update(state="decided", resolution=_text(args.answer))
    elif actor not in (case["proposer"], case["peer"]):
        raise Problem("coord_not_case_member")
    elif args.action == "withdraw":
        if actor != case["proposer"] or case["state"] not in ("negotiating", "needs_user"):
            raise Problem("coord_cannot_withdraw")
        case.update(state="withdrawn", turn=None, reason=_text(args.reason))
    elif args.action == "confirm":
        if case["state"] not in ("decided", "agreed") or actor not in todo(case):
            raise Problem("coord_nothing_to_confirm")
        case["confirmed"].append(actor)
        if not todo(case):
            case["state"] = "closed"
    else:
        _respond(case, actor, args)


def apply(state, actor, args):
    """Replace one case after a complete transition, preserving prior versions on errors."""
    if args.action not in ACTIONS:
        raise Problem("coord_invalid_case_action")
    if not _identifier(args.id):
        raise Problem("coord_invalid_case_id")
    if args.action == "propose":
        case = _propose(state, actor, args)
    else:
        prior = state["cases"].get(args.id)
        if prior is None:
            raise Problem("coord_case_not_found")
        _validate_case(args.id, prior, state["members"])
        if type(args.version) is not int or prior["version"] != args.version:
            raise Problem("coord_stale_case", current=prior["version"])
        case = deepcopy(prior)
        _update(case, actor, args)
        case["version"] += 1
    state["cases"][args.id] = case
    return case
