"""Project-local recall preferences and revision-specific file evidence."""

import json
import math
import re
import unicodedata
from collections import Counter
from contextlib import closing

from local_mcp import memory
from local_mcp.server import BODY, KEY, valid
from local_mcp.store import SPACE, Board, Problem, snapshot

WEIGHTS = {"name": 4, "goal": 3, "next_step": 3, "context": 2, "constraints": 1, "evidence": 1}
HAN = "\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U0002fa1f"
WORDS = re.compile(rf"([{HAN}]+)|([^\W_{HAN}]+)")
FILLER = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "at",
        "by",
        "for",
        "from",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "the",
        "this",
        "to",
        "with",
    ]
)


def _terms(text):
    """Split mixed identifiers and Han runs without requiring a dictionary or model."""
    terms = set()
    for han, word in WORDS.findall(unicodedata.normalize("NFKC", text).casefold()):
        if word:
            terms.add(word)
        elif len(han) == 1:
            terms.add(han)
        else:
            terms.update(han[i : i + 2] for i in range(len(han) - 1))
    return terms - FILLER


def _query(board, opts):
    if opts.task is None:
        if not valid(opts.query, BODY["context"]):
            raise Problem("invalid_memory_query")
        return dict.fromkeys(_terms(opts.query), 1)
    if not valid(opts.task, KEY["task"]):
        raise Problem("invalid_task")
    brief = memory._shareable_brief(board, opts.task)
    weights = {}
    for field, text in brief.items():
        for term in _terms(text):
            weights[term] = max(weights.get(term, 0), WEIGHTS[field])
    return weights


def _rank(db, query):
    # A pending fork has no reviewed winner. Don't rank even its local branch.
    rows = db.execute("""
        SELECT m.name, m.body FROM relay_memories m
        LEFT JOIN memory_sync s ON s.name=m.name
        WHERE s.name IS NULL OR (s.forgotten=0 AND s.branches='[]')
    """)
    frequency = Counter()
    candidates = []
    total = 0
    for name, body in rows:
        memory.check_name(name)
        packet = memory._read(name, body)
        total += 1
        fields = {"name": name, **packet["brief"]}
        hits = {}
        matched = []
        for field, weight in WEIGHTS.items():
            overlap = _terms(fields[field]).intersection(query)
            if overlap:
                matched.append(field)
                # Repetition in a long note must not outweigh a concise match.
                for term in overlap:
                    hits[term] = max(hits.get(term, 0), weight)
        if hits:
            frequency.update(hits.keys())
            candidates.append((name, packet["revision"], matched, hits))

    # Give terms shared by many notes less influence. Keep only field names
    # and revision pins in the output, never text from the task or the note.
    results = []
    for name, revision, matched, hits in candidates:
        score = math.fsum(
            query[t] * weight * (1 + math.log2((total + 1) / (frequency[t] + 1)))
            for t, weight in hits.items()
        )
        results.append(
            {
                "name": name,
                "revision": revision,
                "matched_fields": matched,
                "score": round(score, 3),
                "terms": len(hits),
            }
        )
    results.sort(key=lambda hit: (-hit["score"], hit["name"]))
    return results[:10]


# The original single-row table uses id 1 for the master preference.
PREFERENCES = {None: 1, "lazy": 2, "validity": 3, "gate": 4}


def _settings(db):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_intelligence'"
    ).fetchone():
        return set()
    ids = {row[0] for row in db.execute("SELECT id FROM memory_intelligence")}
    return {key for key, value in PREFERENCES.items() if value in ids}


def _status(settings, feature):
    result = {"enabled": feature in settings}
    if feature:
        result["effective"] = None in settings and feature in settings
    return result


def _anchor(db, packet, files):
    db.execute("""CREATE TABLE IF NOT EXISTS memory_anchors(
        name TEXT PRIMARY KEY, revision TEXT NOT NULL, files TEXT NOT NULL)""")
    db.execute(
        "INSERT OR REPLACE INTO memory_anchors VALUES(?,?,?)",
        (packet["name"], packet["revision"], json.dumps(files, sort_keys=True)),
    )


def anchor_task(board, packet, task):
    """Save only the direct file digests already checked by the disclosure gate."""
    if {None, "validity"} <= _settings(board.db):
        doc = json.loads(board._get(task)["body"])
        # The task's own files cannot vouch for its upstream contracts.
        if doc["fingerprints"] and not doc.get("pins"):
            _anchor(board.db, packet, doc["fingerprints"])


def _review(board, opts):
    memory.check_name(opts.name)
    packet = memory.get_packet(board.db, opts.name)
    if not packet or packet["revision"] != opts.expect:
        raise Problem("memory_version_conflict")
    if board.db.execute(
        "SELECT 1 FROM memory_sync WHERE name=? AND (forgotten OR branches!='[]')", (opts.name,)
    ).fetchone():
        raise Problem("memory_conflict_changed")
    if not valid(opts.file, BODY["files"]):
        raise Problem("invalid_memory_files")
    files = snapshot(board.root, opts.file)
    if None in files.values():
        raise Problem("missing_memory_file")
    _anchor(board.db, packet, files)
    return {"name": opts.name, "revision": opts.expect, "validity": "current"}


def _check_files(board, matches):
    has_table = board.db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_anchors'"
    ).fetchone()
    observed = {}
    for hit in matches:
        hit["validity"] = "unknown"
        row = (
            has_table
            and board.db.execute(
                "SELECT files FROM memory_anchors WHERE name=? AND revision=?",
                (hit["name"], hit["revision"]),
            ).fetchone()
        )
        if not row:
            continue
        expected = json.loads(row[0])
        for path in expected:
            if path not in observed:
                try:
                    observed.update(snapshot(board.root, [path]))
                except Problem:
                    observed[path] = None
        hit["validity"] = (
            "current" if all(observed[p] == h for p, h in expected.items()) else "stale"
        )


def _activation(matches):
    usable = [m for m in matches if m.get("validity", "current") == "current"]
    if not usable:
        return {"active": False, "reason": "no_current_match" if matches else "no_match"}
    best = usable[0]
    if best["terms"] < 2:
        return {"active": False, "reason": "weak_match"}
    if len(usable) > 1:
        # Compare in thousandths so exactly 90% passes the gate.
        first = round(best["score"] * 1000)
        second = round(usable[1]["score"] * 1000)
        if second * 10 > first * 9:
            return {"active": False, "reason": "ambiguous"}
    matches.insert(0, matches.pop(matches.index(best)))
    return {
        "active": True,
        "reason": "distinct_match",
        "name": best["name"],
        "revision": best["revision"],
    }


def _recall(board, opts, settings):
    request = (opts.load, opts.expect, opts.field)
    if any(arg is not None for arg in request):
        if not all(request):
            raise Problem("incomplete_memory_load")
        if "lazy" not in settings:
            raise Problem("memory_lazy_disabled")
    query = _query(board, opts)
    if not query:
        raise Problem("invalid_memory_query")
    matches = _rank(board.db, query)
    result = {}
    if "validity" in settings:
        _check_files(board, matches if "gate" in settings else matches[: opts.limit])
    if "gate" in settings:
        result["activation"] = _activation(matches)
    matches = matches[: opts.limit]
    for match in matches:
        del match["terms"]
    if not opts.load:
        return {**result, "matches": matches}
    if "gate" in settings and result["activation"].get("name") != opts.load:
        raise Problem("memory_inactive")
    hit = next((m for m in matches if m["name"] == opts.load), None)
    if not hit or hit["revision"] != opts.expect:
        raise Problem("memory_version_conflict")
    if hit.get("validity", "current") != "current":
        raise Problem("memory_review_required")
    packet = memory.get_packet(board.db, opts.load)
    return {
        "name": opts.load,
        "revision": opts.expect,
        "field": opts.field,
        "untrusted_text": packet["brief"][opts.field],
    }


def run(root, opts):
    action = opts.memory_action
    setting = opts.setting if action == "intelligence" else "status"
    if setting != "on" and not (root / SPACE / "workspace.sqlite3").exists():
        if action != "intelligence":
            raise Problem("memory_intelligence_disabled")
        return _status(set(), opts.feature)

    readonly = setting == "status" and action != "anchor"
    with closing(Board(root, "relay-recall", read_only=readonly)) as board, board.db as db:
        db.execute("BEGIN" if readonly else "BEGIN IMMEDIATE")
        settings = _settings(db)
        if action == "intelligence":
            key = (PREFERENCES[opts.feature],)
            if setting == "on":
                memory.ensure(db)
                db.execute("CREATE TABLE IF NOT EXISTS memory_intelligence(id INTEGER PRIMARY KEY)")
                db.execute("INSERT OR IGNORE INTO memory_intelligence VALUES(?)", key)
            elif setting == "off" and opts.feature in settings:
                db.execute("DELETE FROM memory_intelligence WHERE id=?", key)
            return _status(_settings(db), opts.feature)
        if None not in settings:
            raise Problem("memory_intelligence_disabled")
        if action == "anchor":
            if "validity" not in settings:
                raise Problem("memory_validity_disabled")
            return _review(board, opts)
        return _recall(board, opts, settings)
