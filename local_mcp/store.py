"""Small, versioned work briefs. Every transition is a single SQLite transaction."""

import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
import time
import unicodedata
from pathlib import Path

from local_mcp.verification import receipt

SPACE = ".agent-space"
MAX_SIZE = 8 * 1024 * 1024


class Problem(Exception):
    def __init__(self, code, **info):
        self.details = {"error": code, **info}
        super().__init__(code)


def path_key(name):
    # Conservative on case-sensitive volumes. Never allow two writers via case aliases.
    return unicodedata.normalize("NFC", name).casefold()


def snapshot(root, names, *, contents=False):
    """Read explicit regular files through pinned directories. Return digests by default."""
    hashes = {}
    for name in names:
        parts = name.split("/")
        if (
            not name
            or len(name) > 300
            or "\\" in name
            or any(ord(c) < 32 for c in name)
            or any(not p or p.startswith(".") for p in parts)
            or name.lower().endswith((".pem", ".key", ".p12", ".pfx", ".env"))
        ):
            raise Problem("unsafe_reference", file=name)
        # Open relative to a pinned directory fd, without following symlinks at any level.
        d = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            for part in parts[:-1]:
                child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=d)
                os.close(d)
                d = child
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=d)
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_SIZE or st.st_nlink != 1:
                    raise Problem("unsupported_reference", file=name)
                with os.fdopen(fd, "rb", closefd=False) as f:
                    data = f.read(MAX_SIZE + 1)
                if len(data) > MAX_SIZE or st.st_mtime_ns != os.fstat(fd).st_mtime_ns:
                    raise Problem("file_changing", file=name)
                hashes[name] = data if contents else hashlib.sha256(data).hexdigest()
            finally:
                os.close(fd)
        except FileNotFoundError:
            hashes[name] = None  # A not-yet-created file can still be claimed.
        except OSError as exc:
            raise Problem("unsafe_reference", file=name) from exc
        finally:
            os.close(d)
    return hashes


def content_id(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def inspect_files(root, record):
    before = record["fingerprints"]
    actual = snapshot(root, before)
    drift = [p for p in before if before[p] != actual[p]]
    return drift, content_id(actual), actual


class Board:
    def __init__(self, project, actor, clock=time.time, *, visible_tasks=None, read_only=False):
        self.root = Path(project).resolve(strict=True)
        if not self.root.is_dir() or not re.fullmatch(r"[a-zA-Z0-9_-]{1,48}", actor):
            raise ValueError("invalid project or agent")
        self.actor = actor
        self.visible_tasks = None if visible_tasks is None else frozenset(visible_tasks)
        self.session = secrets.token_hex(16)
        self.clock = clock
        folder = self.root / SPACE
        if not read_only:
            folder.mkdir(mode=0o700, exist_ok=True)
        st = folder.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise ValueError("expected a private, non-symlink .agent-space directory (0700)")
        ignore = folder / ".gitignore"
        if not read_only and not ignore.exists():
            temp = folder / (".ignore-" + self.session)
            # Device pairing also reads this file and rejects group-writable rules.
            fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w") as file:
                file.write("*\n")
            try:
                os.link(temp, ignore)
            except FileExistsError:
                pass  # Another client published the complete file first.
            finally:
                temp.unlink()
        if ignore.is_symlink() or not ignore.is_file() or ignore.read_bytes() != b"*\n":
            raise ValueError("unsafe .agent-space/.gitignore")
        db = folder / "workspace.sqlite3"
        for suffix in ("", "-journal", "-shm", "-wal"):
            path = Path(str(db) + suffix)
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ValueError("invalid database path")
        self.db = sqlite3.connect(
            db.as_uri() + "?mode=ro" if read_only else db,
            uri=read_only,
            timeout=5,
            isolation_level=None,
        )
        self.db.row_factory = sqlite3.Row
        if read_only:
            self.db.execute("PRAGMA trusted_schema=OFF")
            return
        self.db.executescript("""
            PRAGMA trusted_schema=OFF;
            CREATE TABLE IF NOT EXISTS events(
                seq INTEGER PRIMARY KEY, task TEXT NOT NULL, version INTEGER NOT NULL,
                actor TEXT NOT NULL, action TEXT NOT NULL, at INTEGER NOT NULL,
                body TEXT NOT NULL, UNIQUE(task, version)
            );
            CREATE TABLE IF NOT EXISTS heads(
                task TEXT PRIMARY KEY, seq INTEGER NOT NULL, holder TEXT, until INTEGER
            );
        """)

    def close(self):
        self.db.close()

    def _get(self, task):
        row = self.db.execute(
            "SELECT * FROM heads JOIN events USING(task,seq) WHERE task=?", (task,)
        ).fetchone()
        if not row:
            raise Problem("not_found", task=task)
        return row

    def _inspect(self, doc, cache=None):
        """Recheck the declared DAG from disk, once per distinct ancestor per read.

        Edges are immutable and can only point to existing tasks. A lease renewal or
        text-only checkpoint must not invalidate a consumer of the same bytes.
        """
        if cache is None:
            cache = {}
        changed, observed, actual = inspect_files(self.root, doc)
        missing = [p for p, h in actual.items() if h is None]
        dependencies = []
        current = {}
        blocked = False
        upstream_paths = set()
        for task, expected in doc.get("pins", {}).items():
            if task not in cache:
                if len(cache) >= 16:
                    raise Problem("too_many_ancestors", limit=16)
                cache[task] = None
                row = self._get(task)
                parent = json.loads(row["body"])
                cache[task] = (row["version"], parent, self._inspect(parent, cache))
            if cache[task] is None:
                raise Problem("dependency_cycle")
            version, parent, check = cache[task]
            files = list(parent["fingerprints"])
            upstream_paths.update(map(path_key, files))
            upstream_paths.update(check["upstream_paths"])
            current[task] = check["input_digest"]
            reasons = []
            if parent.get("publication") == "hold":
                reasons.append("hold")
            if not files or check["missing_files"]:
                reasons.append("missing")
            if check["changed_files"] or parent.get("rechecking"):
                reasons.append("unpublished")
            if check["dependency_status"] != "ready":
                reasons.append("upstream_" + check["dependency_status"])
            if (
                check["verification"] == "required"
                and (check["receipt"] or {}).get("status") != "passed"
            ):
                reasons.append("unverified")
            blocked |= bool(reasons)
            dependencies.append(
                {
                    "task": task,
                    "version": version,
                    "files": files,
                    "changed_files": check["changed_files"],
                    "changed": expected != current[task],
                    "blocked_by": reasons,
                }
            )
        status = "blocked" if blocked else "review" if current != doc.get("pins", {}) else "ready"
        digest = content_id([observed, current])
        verification = doc.get("verification", "optional")
        proof = None
        if verification == "required":
            proof = receipt(self, doc["check_task"], digest)
        return {
            "dependency_status": status,
            "dependencies": dependencies,
            "input_digest": digest,
            "review_token": content_id(current) if status == "review" else None,
            "changed_files": changed,
            "missing_files": missing,
            "observed": observed,
            "verification": verification,
            "receipt": proof,
            "rechecking": doc.get("rechecking", False),
            "actual": actual,
            "current": current,
            "upstream_paths": upstream_paths,
        }

    def _view(self, row, now, short=False):
        doc = json.loads(row["body"])
        out = {k: row[k] for k in ("task", "version", "seq", "actor", "action", "at")}
        active = (row["until"] or 0) > now
        out.update(
            state="open" if doc["state"] == "active" and not active else doc["state"],
            owner=row["actor"] if active else None,
            mine=active and row["holder"] == self.session,
            lease_until=row["until"] if active else None,
            to=doc["to"],
            goal=doc["goal"],
            next_step=doc["next_step"],
            files=list(doc["fingerprints"]),
            publication=doc.get("publication", "ready"),
        )
        if not short:
            check = self._inspect(doc)
            if check["verification"] == "optional":
                check["receipt"] = receipt(self, row["task"], check["input_digest"])
            out.update(
                {k: v for k, v in check.items() if k not in ("actual", "current", "upstream_paths")}
            )
            out.update(
                context=doc["context"],
                evidence=doc["evidence"],
                constraints=doc["constraints"],
            )
        return out

    def _brief(self, args, now):
        filters = ""
        params = [args.get("after", 0)]
        if self.visible_tasks is not None:
            filters = " AND task IN (" + ",".join("?" for _ in self.visible_tasks) + ")"
            params.extend(self.visible_tasks)
        rows = self.db.execute(
            "SELECT * FROM heads JOIN events USING(task,seq) WHERE seq>?"
            + filters
            + " ORDER BY seq LIMIT 21",
            params,
        ).fetchall()
        items = [self._view(r, now, short=True) for r in rows[:20]]
        for it in items:
            it["goal"] = it["goal"][:180]
            it["next_step"] = it["next_step"][:220]
        items.sort(key=lambda it: (it["to"] != self.actor, it["state"] == "done", -it["seq"]))
        return {
            "project": self.root.name,
            "agent": self.actor,
            "tasks": items,
            "cursor": rows[min(19, len(rows) - 1)]["seq"] if rows else args.get("after", 0),
            "more": len(rows) > 20,
        }

    def _check_scope(self, task, files, now):
        selected = {path_key(p) for p in files}
        if len(selected) != len(files):
            raise Problem("duplicate_paths")
        for r in self.db.execute(
            "SELECT * FROM heads JOIN events USING(task,seq) WHERE until>? AND task!=?", (now, task)
        ):
            conflict = [p for p in json.loads(r["body"])["fingerprints"] if path_key(p) in selected]
            if conflict:
                raise Problem(
                    "file_busy",
                    task=r["task"],
                    owner=r["actor"],
                    files=conflict,
                    lease_until=r["until"],
                )

    def _protect_consumers(self, task, files):
        # Edges are immutable and always point backwards in creation order.
        # An inactive descendant must still be able to reclaim its own files.
        affected = {task}
        selected = {path_key(p) for p in files}
        for row in self.db.execute("SELECT task,body FROM events WHERE version=1 ORDER BY seq"):
            if not affected.intersection(json.loads(row["body"]).get("pins", {})):
                continue
            if not selected:
                raise Problem("dependency_needs_files", task=row["task"])
            affected.add(row["task"])
            downstream = json.loads(self._get(row["task"])["body"])
            if selected.intersection(map(path_key, downstream["fingerprints"])):
                raise Problem("dependency_scope_conflict", task=row["task"])

    def _release(self, args, now):
        """Abandon a lease without publishing anything, even when inputs are blocked."""
        row = self._get(args["task"])
        if row["version"] != args["version"]:
            raise Problem("version_conflict", current_version=row["version"])
        if row["holder"] != self.session or (row["until"] or 0) <= now:
            raise Problem("lease_required")
        doc = json.loads(row["body"])
        doc["state"] = "open"
        return self._publish("work_release", row["task"], row["version"] + 1, doc, now, 0)

    def _change(self, method, a, now, *, team_rebase=False):
        task = a["task"]
        if method == "work_create":
            if self.db.execute("SELECT 1 FROM heads WHERE task=?", (task,)).fetchone():
                raise Problem("already_exists", task=task)
            version = 1
            doc = {
                "goal": a["goal"],
                "constraints": a.get("constraints", ""),
                "evidence": "",
                "context": "",
                "state": "open",
                "to": a.get("to"),
                "fingerprints": {},
            }
            parents = a.get("depends_on", [])
            if len(set(parents)) != len(parents) or task in parents:
                raise Problem("invalid_dependencies")
            if parents:
                doc["pins"] = dict.fromkeys(parents)
                initial = self._inspect(doc)
                if initial["dependency_status"] == "blocked":
                    raise Problem("dependency_blocked", dependencies=initial["dependencies"])
                doc["pins"] = initial["current"]
            if a.get("verification") == "required":
                doc.update(verification="required", check_task=task)
        else:
            row = self._get(task)
            if a["version"] != row["version"]:
                raise Problem("version_conflict", current_version=row["version"], retry="work_read")
            version = row["version"] + 1
            doc = json.loads(row["body"])
            live = (row["until"] or 0) > now
            check = self._inspect(doc)
            changed, digest, actual = check["changed_files"], check["observed"], check["actual"]
            if doc["state"] == "done" and not (
                method == "work_claim"
                and (
                    team_rebase
                    or check["dependency_status"] == "review"
                    or (changed and "observed" in a)
                    or (
                        check["verification"] == "required"
                        and (check["receipt"] or {}).get("status") != "passed"
                    )
                )
            ):
                raise Problem("already_done")
            if method == "work_claim":
                if live and row["holder"] != self.session:
                    raise Problem("busy", owner=row["actor"], lease_until=row["until"])
                if doc["to"] and doc["to"] != self.actor:
                    raise Problem("assigned_elsewhere", to=doc["to"])
                doc.update(state="active", to=None)
            else:
                if not live or row["holder"] != self.session:
                    raise Problem("lease_required", retry="work_read then work_claim")
                if method == "work_handoff":
                    if a["to"] == self.actor:
                        raise Problem("self_handoff")
                    doc.update(state="open", to=a["to"])
                else:
                    doc["state"] = a.get("state", "active")
            if check["dependency_status"] == "blocked":
                raise Problem("dependency_blocked", dependencies=check["dependencies"])
            if check["dependency_status"] == "review" or "accept_inputs" in a:
                if (
                    method != "work_claim"
                    or not check["review_token"]
                    or a.get("accept_inputs") != check["review_token"]
                ):
                    raise Problem(
                        "dependency_changed",
                        retry="work_read, review upstream files, then work_claim with accept_inputs",
                    )
                doc.update(pins=check["current"], evidence="", rechecking=True)
            if method != "work_claim" and doc.get("rechecking"):
                if not a.get("evidence"):
                    raise Problem("evidence_required")
                doc.pop("rechecking")
            if (changed or "observed" in a) and a.get("observed") != digest:
                raise Problem(
                    "workspace_changed", changed_files=changed, retry="work_read and review files"
                )
            # A claim changes ownership, not the checkpoint text. Keep any drift visible
            # until a reviewed update, even if this client disconnects and its lease expires.
            if method != "work_claim":
                doc["fingerprints"] = actual
        files = a.get("files", list(doc["fingerprints"]))
        if len({path_key(p) for p in files}) != len(files):
            raise Problem("duplicate_paths")
        if method != "work_create":
            self._check_scope(task, files, now)
        if "files" in a:
            old = doc["fingerprints"]
            if method != "work_create" and set(old) != set(files):
                self._protect_consumers(task, files)
            fresh = snapshot(self.root, files)
            if any(fresh[p] != old[p] for p in old.keys() & fresh.keys()):
                raise Problem("workspace_changed", retry="work_read and review files")
            doc["fingerprints"] = fresh
        if doc.get("pins"):
            upstream_paths = (initial if method == "work_create" else check)["upstream_paths"]
            if any(path_key(p) in upstream_paths for p in files):
                raise Problem("dependency_is_read_only")
        if doc.get("verification") == "required" and not files:
            raise Problem("verification_needs_files")
        for key in ("context", "evidence", "next_step", "publication"):
            if key in a:
                doc[key] = a[key]
        if doc["state"] == "done" and not doc["evidence"]:
            raise Problem("evidence_required")
        if doc["state"] == "done" and None in doc["fingerprints"].values():
            self._protect_consumers(task, [])
        if doc["state"] == "done" and doc.get("publication") == "hold":
            raise Problem("publication_on_hold")
        if (
            doc["state"] == "done"
            and doc.get("verification") == "required"
            and (
                (check["receipt"] or {}).get("status") != "passed" or doc["fingerprints"] != actual
            )
        ):
            raise Problem("verification_required", retry="run pair.py verify on these inputs")
        return self._publish(method, task, version, doc, now, a.get("ttl_seconds", 1800))

    def _publish(self, method, task, version, doc, now, ttl):
        active = doc["state"] == "active"
        seq = self.db.execute(
            "INSERT INTO events(task,version,actor,action,at,body) VALUES (?,?,?,?,?,?)",
            (task, version, self.actor, method, now, json.dumps(doc, ensure_ascii=False)),
        ).lastrowid
        self.db.execute(
            "INSERT OR REPLACE INTO heads VALUES(?,?,?,?)",
            (
                task,
                seq,
                self.session if active else None,
                now + ttl if active else None,
            ),
        )
        if method == "work_release":
            return self._view(self._get(task), now, short=True)
        result = self._view(self._get(task), now)
        if doc.get("pins") and result["dependency_status"] != "ready":
            raise Problem("dependency_changed", retry="work_read")
        if (
            doc["state"] == "done"
            and doc.get("verification") == "required"
            and (result["changed_files"] or (result["receipt"] or {}).get("status") != "passed")
        ):
            raise Problem("verification_required")
        return result

    def call(self, method, args):
        if (
            self.visible_tasks is not None
            and method != "workspace_brief"
            and args.get("task") not in self.visible_tasks
        ):
            raise Problem("task_out_of_scope")
        write = method not in ("workspace_brief", "work_read")
        self.db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            now = int(self.clock())
            if method == "workspace_brief":
                result = self._brief(args, now)
            elif method == "work_release":
                result = self._release(args, now)
            elif method == "work_read":
                row = self._get(args["task"])
                result = self._view(row, now)
                before = min(row["version"], args.get("before", row["version"]))
                history = self.db.execute(
                    "SELECT * FROM events WHERE task=? AND version<? ORDER BY version DESC LIMIT 6",
                    (row["task"], before),
                ).fetchall()
                result["history"] = [
                    {
                        **{k: r[k] for k in ("actor", "version", "action", "at")},
                        **{
                            k: json.loads(r["body"])[k]
                            for k in ("context", "next_step", "evidence")
                        },
                    }
                    for r in history[:5]
                ]
                result["more_before"] = history[4]["version"] if len(history) > 5 else None
            else:
                result = self._change(method, args, now)
            self.db.execute("COMMIT")
            return result
        except BaseException:
            self.db.rollback()
            raise
