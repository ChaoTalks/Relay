"""Dedicated context repository. No working tree, project remote, or code delivery."""

import os
import re
import secrets
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from local_mcp import memory, memory_folder, team, team_packet
from local_mcp.store import Problem

BRANCH = "refs/heads/relay-memory"
MARKER = "relay-git-v1"
UNAVAILABLE = "git_sync_unavailable"
INVALID = "invalid_git_room"


def destination(opts):
    if any(getattr(opts, k, None) is not None for k in ("folder", "ssh", "via", "remote_cli")):
        raise Problem("invalid_git_options")
    url = opts.git
    if not isinstance(url, str) or any(ord(c) < 32 or ord(c) == 127 for c in url):
        raise Problem("invalid_git_destination")
    # Only GitHub's canonical SSH clone form. No custom user, port or command.
    if re.fullmatch(
        r"git@github\.com:[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_-][A-Za-z0-9_.-]*\.git", url
    ):
        return url
    # No inline authentication, remote helpers or query tokens.
    if re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]+)?/[\w./~-]+", url):
        if {"", ".", ".."} & set(url.split("/")[3:]):
            raise Problem("invalid_git_destination")
    else:
        path = Path(url)
        if not path.is_absolute() or {".git", ".agent-space", ".."} & set(path.parts):
            raise Problem("invalid_git_destination")
    return url


def _git(directory, *args, data=b"", error=UNAVAILABLE, protocol="file"):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_ALLOW_PROTOCOL=protocol,
        GIT_SSH_COMMAND=(
            "ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ForwardAgent=no "
            "-o ClearAllForwardings=yes -o ConnectTimeout=8"
        ),
        GIT_TERMINAL_PROMPT="0",
        GIT_ASKPASS="/usr/bin/false",
        GCM_INTERACTIVE="never",
        GIT_AUTHOR_NAME="Relay",
        GIT_AUTHOR_EMAIL="relay@localhost",
        GIT_COMMITTER_NAME="Relay",
        GIT_COMMITTER_EMAIL="relay@localhost",
    )
    command = [
        "git",
        "--no-replace-objects",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "http.followRedirects=false",
        "-c",
        "gc.auto=0",
        "-c",
        "push.followTags=false",
        "-c",
        "fetch.fsckObjects=true",
    ]
    try:
        return subprocess.run(
            [*command, *args],
            cwd=directory,
            input=data,
            env=env,
            capture_output=True,
            timeout=30,
            check=True,
        ).stdout
    except FileNotFoundError:
        raise Problem("git_required") from None
    except subprocess.CalledProcessError as exc:
        # Translate only known non-interactive credential failures. Never echo stderr.
        if protocol == "https" and re.search(
            rb"^fatal: (?:could not read (?:username|password) for |authentication failed for )",
            exc.stderr or b"",
            re.IGNORECASE | re.MULTILINE,
        ):
            raise Problem("git_https_auth_required") from None
        raise Problem(error) from None
    except (OSError, subprocess.SubprocessError):
        raise Problem(error) from None


class _Room:
    def __init__(self, root, opts, directory):
        self.root = Path(root).resolve()
        self.name = opts.name
        self.url = destination(opts)
        self.protocol = "file" if self.url.startswith("/") else self.url.split(":", 1)[0]
        if self.protocol == "git@github.com":
            self.protocol = "ssh"
        self.directory = directory
        self.tip = ""
        self.entries = {}
        self.verified = set()
        self.git("init", "--quiet", "--bare", "--template=", "--object-format=sha1")
        self.git("remote", "add", "room", self.url)

    def git(self, *args, **kwargs):
        return _git(self.directory, *args, protocol=self.protocol, **kwargs)

    def _check_destination(self):
        # Reject implicit fetch/push URL rewrites and additional push destinations.
        for flags in ([], ["--push"]):
            urls = self.git("remote", "get-url", *flags, "--all", "room")
            if urls != os.fsencode(self.url) + b"\n":
                raise Problem("invalid_git_destination")
        if self.url.startswith("/"):
            path = Path(self.url).resolve()
            if not path.is_dir():
                raise Problem(UNAVAILABLE)
            if (
                path.is_relative_to(self.root)
                or {".agent-space", ".git"} & set(path.parts)
                or not (path / "HEAD").is_file()
                or _git(path, "rev-parse", "--is-bare-repository", error=INVALID) != b"true\n"
            ):
                raise Problem(INVALID)

    def refresh(self, init):
        self._check_destination()
        refs = self.git("ls-remote", "--refs", "room")
        if not refs:
            if self.tip or not init:
                raise Problem("git_sync_not_initialized")
            self.channel = secrets.token_hex(16)
            self._append(MARKER, self._marker())
            return self
        match = re.fullmatch(rb"([0-9a-f]{40})\t" + BRANCH.encode() + rb"\n", refs)
        if not match:
            raise Problem(INVALID)
        tip = match[1].decode()
        if tip == self.tip:
            return self
        self.git(
            "fetch", "--quiet", "--depth=1", "--no-tags", "--no-recurse-submodules", "room", BRANCH
        )
        if self.git("rev-parse", "FETCH_HEAD").strip() != match[1]:
            raise Problem("memory_sync_retry")
        entries = {}
        for line in self.git("ls-tree", "-zl", tip).split(b"\0")[:-1]:
            entry = re.fullmatch(rb"100644 blob ([0-9a-f]{40}) +([0-9]+)\t([a-z0-9.-]+)", line)
            if not entry or int(entry[2]) > memory.LIMIT:
                raise Problem(INVALID)
            filename = entry[3].decode()
            if filename in entries or len(entries) >= memory_folder.MAX_FILES:
                raise Problem(INVALID)
            entries[filename] = entry[1].decode()
        if MARKER not in entries:
            raise Problem(INVALID)
        marker = self.git("cat-file", "blob", entries[MARKER])
        if not re.fullmatch(rb"[0-9a-f]{32} [0-9a-f]{64}\n", marker):
            raise Problem(INVALID)
        channel = marker[:32].decode()
        if self.tip and self.channel != channel:
            raise Problem("memory_channel_changed")
        self.channel = channel
        if marker != self._marker():
            raise Problem("git_pair_name_mismatch")
        keys = {memory_folder._name_hash(n) for n in (self.name, team.stream(self.name, channel))}
        for filename in entries.keys() - {MARKER}:
            packet = memory_folder.PACKET.fullmatch(filename)
            if not packet or packet[1] not in keys:
                raise Problem(INVALID)
        if not self.entries.items() <= entries.items():
            raise Problem(INVALID)
        self.entries, self.tip = entries, tip
        return self

    def _marker(self):
        return f"{self.channel} {memory_folder._name_hash(self.name)}\n".encode()

    def _append(self, filename, data):
        if len(self.entries) >= memory_folder.MAX_FILES:
            raise Problem("folder_full")
        if len(data) > memory.LIMIT:
            raise Problem("memory_too_large")
        blob = self.git("hash-object", "-w", "--stdin", data=data).strip().decode()
        entries = self.entries | {filename: blob}
        tree = (
            self.git(
                "mktree",
                data="".join(
                    f"100644 blob {oid}\t{path}\n" for path, oid in entries.items()
                ).encode(),
            )
            .strip()
            .decode()
        )
        parent = ["-p", self.tip] if self.tip else []
        commit = self.git("commit-tree", tree, *parent, "-m", "Relay context").strip().decode()
        # Only append a child of the observed tip. A lease also guards against
        # an intervening deletion and a second client creating the first commit.
        self._check_destination()
        self.git(
            "push",
            "--quiet",
            f"--force-with-lease={BRANCH}:{self.tip}",
            "room",
            f"{commit}:{BRANCH}",
        )
        self.entries, self.tip = entries, commit

    def revisions(self, name):
        prefix = memory_folder._name_hash(name) + "."
        ids = set()
        for path, oid in self.entries.items():
            if not path.startswith(prefix):
                continue
            revision = memory_folder.PACKET.fullmatch(path)[2]
            if path not in self.verified:
                raw = self.git("cat-file", "blob", oid)
                if name == self.name:
                    packet = memory._read(name, raw)
                else:
                    packet = team_packet.validate(name, memory._decode(raw))
                if packet["revision"] != revision:
                    raise Problem("memory_checksum_mismatch")
                self.verified.add(path)
            ids.add(revision)
        return ids

    def read(self, name, revision):
        path = memory_folder._filename(name, revision)
        return self.git("cat-file", "blob", self.entries[path])

    def put(self, name, revision, data):
        path = memory_folder._filename(name, revision)
        if path in self.entries:
            if self.read(name, revision) != data:
                raise Problem(INVALID)
            return False
        self._append(path, data)
        return True


@contextmanager
def session(root, opts):
    # Reuse fetched objects during a watch. No context clone in the project.
    try:
        temporary = tempfile.TemporaryDirectory(prefix="relay-context-")
    except OSError:
        raise Problem("git_sync_storage_unavailable") from None
    with temporary as directory:
        yield _Room(root, opts, directory)


@contextmanager
def open_git(root, opts, *, init=False):
    with session(root, opts) as room:
        yield room.refresh(init)
