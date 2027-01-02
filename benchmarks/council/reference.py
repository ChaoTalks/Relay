"""Hidden from both advisors. Executable interpretations of the frozen service briefs."""

from itertools import product

HISTORICAL = {"R01", "R05"}
MUTATIONS = {"R04", "R07", "R09", "R11"}


def labels(key, service, events):
    """Expected A,B at the end of one nonempty input. False means rejection."""
    last = events[-1]
    if key == "R01":
        nfc = "composed" if last == "decomposed" else last
        return (last if service == "sender" else nfc), nfc
    if key == "R02":
        return "accept", (False if last == "short" else "accept")
    if key == "R03":
        return ("two" if len(set(events)) > 1 else "one"), "one"
    if key == "R04":
        current, merged = True, False
        for event in events:
            if event == "confirm":
                merged |= current or service == "reviewer"
            else:
                current = event == "refresh"
        state = "blocked" if last == "confirm" else "ready"
        return ("merged" if merged else state), state
    if key == "R05":
        return last, ("lf" if service == "worker" or last == "crlf" else last)
    if key == "R06":
        return events[0], last
    if key == "R07":
        if "pass" not in events:
            return "running", "running"
        stale = "change" in events[: events.index("pass")]
        return ("superseded" if stale and service == "consumer" else "published"), "superseded"
    if key == "R08":
        return (False if last == "blank" else "accept"), ("accept" if last == "plain" else False)
    if key == "R09":
        if "reply" in events:
            return "answered", "answered"
        status = "uncertain" if "timeout" in events else "sent"
        return status, ("sent" if service == "runner" and last == "retry" else status)
    if key == "R10":
        return "single", (False if last == "double" else "single")
    if key == "R11":
        before = events[: events.index("drift")] if "drift" in events else events
        status = "launched" if "approve" in before else "waiting"
        return status, ("launched" if service == "editor" and "agree" in before else status)
    if key == "R12":
        return "delivered", ("delivered" if len(set(events)) == 2 else "waiting")
    raise ValueError("Unknown study item")


def histories(case):
    for n in range(1, case["depth"] + 1):
        yield from product(case["events"], repeat=n)
