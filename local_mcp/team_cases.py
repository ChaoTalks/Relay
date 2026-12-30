"""Data-only business examples for a pair of locally configured checks."""

import json
import re
import tempfile
from dataclasses import dataclass, field

from local_mcp import muse, server, team_merge
from local_mcp.store import Problem, content_id

# Leave room for the decision and approval pin in the bounded launch request.
REQUEST_LIMIT = 32768


def _text(value):
    return (
        isinstance(value, str)
        and len(value) <= 1800
        and not any(ord(c) < 32 and c not in "\n\r\t" for c in value)
        and not muse.SENSITIVE.search(value)
    )


def validate(rows):
    if not isinstance(rows, list) or not 1 <= len(rows) <= 16:
        raise Problem("invalid_acceptance_cases")
    names, inputs = set(), set()
    for row in rows:
        if (
            not isinstance(row, dict)
            or row.keys() != {"id", "input", "A", "B"}
            or not isinstance(row["id"], str)
            or not re.fullmatch("[a-z][a-z0-9_-]{0,31}", row["id"])
            or muse.SENSITIVE.search(row["id"])
            or row["id"] in names
            or not _text(row["input"])
            or row["input"] in inputs
            or not all(row[k] is False or _text(row[k]) for k in ("A", "B"))
        ):
            raise Problem("invalid_acceptance_cases")
        names.add(row["id"])
        inputs.add(row["input"])
    try:
        if len(json.dumps(rows, ensure_ascii=False).encode()) > REQUEST_LIMIT - 4096:
            raise ValueError
    except ValueError:
        raise Problem("invalid_acceptance_cases") from None


def display(value):
    """Keep examples visible and on one JSON line, including Unicode separators."""
    text = json.dumps(value, ensure_ascii=False)
    return "".join(c if c.isprintable() else json.dumps(c)[1:-1] for c in text)


def select(rows, choice):
    return {r["id"]: {"input": r["input"], "expected": r[choice]} for r in rows}


@dataclass
class Probe:
    argv: list
    selected: dict
    failed: list = field(default_factory=list)

    @property
    def fingerprint(self):
        return content_id([self.argv, self.selected])

    def matches(self, root, timeout):
        """Withhold expected answers. Only approved case IDs can reach a retry."""
        payload = {k: v["input"] for k, v in self.selected.items()}
        try:
            with tempfile.TemporaryFile() as stream:
                stream.write(json.dumps(payload).encode() + b"\n")
                stream.seek(0)
                code, text = team_merge.captured_check(root, self.argv, timeout, stdin=stream)
            if code:
                raise ValueError
            actual = server.strict_json(text)
            if (
                not isinstance(actual, dict)
                or actual.keys() != payload.keys()
                or not all(value is False or isinstance(value, str) for value in actual.values())
            ):
                raise ValueError
        except (OSError, Problem, ValueError, RecursionError):
            raise Problem("team_probe_failed") from None
        self.failed = [k for k, v in self.selected.items() if actual[k] != v["expected"]]
        return not self.failed
