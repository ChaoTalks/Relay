"""Deliver verified, tracked files to a dedicated Git review branch without switching HEAD."""

import hashlib
import os
import re
import subprocess
import tempfile
from pathlib import Path

from local_mcp.store import MAX_SIZE, Problem, content_id, path_key, snapshot


def _require(test, code):
    if not test:
        raise Problem(code)


def branch(revision):
    _require(
        isinstance(revision, str) and re.fullmatch("[a-f0-9]{64}", revision), "invalid_revision"
    )
    return "codex/relay-" + revision


def _git(root, *args, data=b"", index=None, error="git_failed", inspect_config=False):
    # Never inherit a different repository, custom transport, index, or injected config.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="file:ssh:https",
        GIT_SSH_COMMAND="ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ForwardAgent=no -o ConnectTimeout=8",
        GIT_AUTHOR_NAME="Relay",
        GIT_AUTHOR_EMAIL="relay@localhost",
        GIT_COMMITTER_NAME="Relay",
        GIT_COMMITTER_EMAIL="relay@localhost",
    )
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    cmd = [
        "git",
        "--no-optional-locks",
        "--no-replace-objects",
        "--literal-pathspecs",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "gc.auto=0",
    ]
    if inspect_config:
        # Read the user's effective controls, including policy set by the launcher.
        env.update({k: v for k, v in os.environ.items() if k.startswith("GIT_CONFIG_")})
    else:
        # Never run local code, including a hook installed after the policy check.
        cmd.extend(["-c", "core.hooksPath=/dev/null"])
    cmd.extend(args)
    try:
        return subprocess.run(
            cmd, input=data, cwd=root, env=env, capture_output=True, check=True, timeout=90
        ).stdout
    except (OSError, subprocess.SubprocessError):
        # Git errors can include private URLs, paths and arbitrary server responses.
        raise Problem(error) from None


def _target(root, remote):
    _require(
        isinstance(remote, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", remote),
        "invalid_git_remote",
    )
    top = _git(root, "rev-parse", "--show-toplevel", error="git_checkout_required")
    _require(top.rstrip(b"\n") == os.fsencode(Path(root).resolve()), "git_checkout_required")
    urls = _git(root, "remote", "get-url", "--push", "--all", remote, error="invalid_git_remote")
    url = os.fsdecode(urls.removesuffix(b"\n"))
    _require(
        url.startswith(("/", "ssh://", "https://"))
        or re.fullmatch(r"[\w.][\w.@-]*:(?![:]|//).+", url),
        "invalid_git_remote",
    )
    _require(not any(ord(c) < 32 for c in url), "invalid_git_remote")
    return url


def destination(root, remote):
    """A local pin for retrying the exact target, never a URL in a shared packet."""
    return hashlib.sha256(os.fsencode(_target(root, remote))).hexdigest()


def _scope(files):
    _require(
        0 < len(files) <= 8
        and all(isinstance(f, str) for f in files)
        and len({path_key(f) for f in files}) == len(files),
        "invalid_git_scope",
    )


def _state(root, files, *, clean):
    _scope(files)
    fingerprints = snapshot(root, files)
    _require(all(fingerprints.values()), "git_file_missing")
    base = (
        _git(root, "rev-parse", "--verify", "HEAD", error="git_checkout_required").strip().decode()
    )
    entries = _git(root, "ls-files", "-v", "--stage", "-z", "--", *files)
    modes = {}
    for line in entries.split(b"\0")[:-1]:
        header, _, name = line.partition(b"\t")
        tag, mode, oid, stage = header.split()
        _require(
            tag == b"H" and stage == b"0" and mode in (b"100644", b"100755"),
            "invalid_git_scope",
        )
        modes[os.fsdecode(name)] = (mode, oid)
    _require(modes.keys() == set(files), "git_tracked_files_required")
    status = _git(root, "status", "--porcelain=v1", "-z", "--ignore-submodules=none", "-unormal")
    changed = set()
    for line in status.split(b"\0")[:-1]:
        name = os.fsdecode(line[3:])
        _require(not clean and line[:3] == b" M " and name in modes, "git_checkout_dirty")
        changed.add(name)
    return base, modes, changed, fingerprints


def _publication_policy(root):
    """Leave repositories requiring hooks or signing to their usual delivery process."""
    hooks = _git(root, "rev-parse", "--git-path", "hooks", inspect_config=True)
    directory = Path(root) / os.fsdecode(hooks.removesuffix(b"\n"))
    for name in ("pre-commit", "prepare-commit-msg", "commit-msg", "pre-push"):
        _require(not os.access(directory / name, os.X_OK), "git_hooks_required")
    for key in ("commit.gpgSign", "push.gpgSign"):
        # A non-boolean push policy such as if-asked must also stop automation.
        value = _git(
            root,
            "config",
            "--bool",
            "--default",
            "false",
            "--get",
            key,
            inspect_config=True,
            error="git_signing_required",
        )
        _require(value == b"false\n", "git_signing_required")


def prepare(root, remote, files):
    """Require a clean project root with one locally configured push destination."""
    _target(root, remote)
    _publication_policy(root)
    return _state(root, files, clean=True)[0]


def _tree(root, base, modes, changed, fingerprints):
    # Build from the approved base and the exact bytes checked here. Never stage
    # the working tree, apply clean filters, or consult the user's index for content.
    entries = bytearray()
    for name, (mode, original) in sorted(modes.items()):
        data = snapshot(root, [name], contents=True)[name]
        _require(
            data is not None and hashlib.sha256(data).hexdigest() == fingerprints[name],
            "git_inputs_changed",
        )
        oid = _git(root, "hash-object", "-w", "--stdin", data=data).strip()
        if name not in changed:
            # Git may report a smudged/converted file as clean. Don't silently
            # deliver base bytes different from the ones used in verification.
            _require(oid == original, "git_inputs_changed")
            continue
        entries.extend(mode + b" " + oid + b"\t" + os.fsencode(name) + b"\0")
    return _index_tree(root, base, entries)


def _index_tree(root, base, entries):
    with tempfile.TemporaryDirectory(prefix="relay-index-") as temp:
        index = Path(temp) / "index"
        _git(root, "read-tree", base, index=index)
        _git(root, "update-index", "-z", "--index-info", data=entries, index=index)
        tree = _git(root, "write-tree", index=index).strip()
    _require(tree != _git(root, "rev-parse", base + "^{tree}").strip(), "git_no_changes")
    return tree


def publish(root, remote, base, fingerprints, revision, *, expected_destination=None):
    """Publish once. Retrying a failed push reuses the exact local review commit."""
    name = branch(revision)
    ref = "refs/heads/" + name
    target = _target(root, remote)
    _publication_policy(root)
    if expected_destination is not None:
        _require(
            hashlib.sha256(os.fsencode(target)).hexdigest() == expected_destination,
            "git_remote_changed",
        )
    current, modes, changed, actual = _state(root, list(fingerprints), clean=False)
    _require(current == base, "git_base_changed")
    _require(actual == fingerprints, "git_inputs_changed")
    _require(changed, "git_no_changes")
    tree = _tree(root, base, modes, changed, fingerprints)
    message = f"Relay verified change {revision}\n".encode()
    local = _git(root, "for-each-ref", "--format=%(objectname)", ref).strip()
    if local:
        _require(re.fullmatch(b"[0-9a-f]{40}|[0-9a-f]{64}", local), "git_branch_collision")
        body = _git(root, "cat-file", "commit", local.decode())
        headers, _, text = body.partition(b"\n\n")
        parents = [h[7:] for h in headers.splitlines() if h.startswith(b"parent ")]
        _require(
            headers.startswith(b"tree " + tree + b"\n")
            and parents == [base.encode()]
            and text == message,
            "git_branch_collision",
        )

    # Refuse to upload a private, unpublished parent history to a new destination.
    refs = _git(root, "ls-remote", "--heads", "--", target, error="git_remote_unavailable")
    heads = {key: oid for oid, key in (line.split(b"\t") for line in refs.splitlines())}
    previous = heads.get(ref.encode())
    _require(not previous or previous == local, "git_branch_collision")
    if not previous:
        _require(base.encode() in heads.values(), "git_base_unpublished")
        if not local:
            _publication_policy(root)
            local = _git(root, "commit-tree", tree.decode(), "-p", base, data=message).strip()
            _git(
                root,
                "update-ref",
                "--no-deref",
                ref,
                local.decode(),
                "",
                error="git_branch_collision",
            )
        _require(_target(root, remote) == target, "git_remote_changed")
        _require(
            _state(root, list(fingerprints), clean=False) == (current, modes, changed, actual),
            "git_inputs_changed",
        )
        _publication_policy(root)
        _git(
            root,
            "push",
            "--no-follow-tags",
            "--recurse-submodules=no",
            "--",
            target,
            local.decode() + ":" + ref,
            error="git_push_failed",
        )
    return {"branch": name, "commit": local.decode(), "base": base}


def _blobs(root, commit, files):
    rows = _git(root, "ls-tree", "-z", commit, "--", *files)
    blobs = {}
    for line in rows.split(b"\0")[:-1]:
        header, _, name = line.partition(b"\t")
        mode, kind, oid = header.split()
        _require(mode in (b"100644", b"100755") and kind == b"blob", "invalid_git_scope")
        blobs[os.fsdecode(name)] = mode, oid
    _require(blobs.keys() == set(files), "invalid_git_scope")
    return blobs


def receive(root, remote, base, revision, files, digest):
    """Fetch only the pinned object. Create a review ref after independent verification."""
    name = branch(revision)
    ref = "refs/heads/" + name
    target = _target(root, remote)
    _scope(files)
    snapshot(root, files)  # Enforce the same safe path policy as local verification.
    if base is None:
        base = _git(root, "rev-parse", "--verify", "HEAD").strip().decode()
    _require(re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", base), "invalid_git_base")
    before = _blobs(root, base, files)
    line = _git(root, "ls-remote", "--heads", "--", target, ref, error="git_remote_unavailable")
    tip, _, key = line.rstrip(b"\n").partition(b"\t")
    _require(
        key == ref.encode() and re.fullmatch(b"[0-9a-f]{40}|[0-9a-f]{64}", tip),
        "git_branch_missing",
    )
    commit = tip.decode()
    local = _git(root, "for-each-ref", "--format=%(objectname)", ref).strip()
    _require(not local or local == tip, "git_branch_collision")
    _git(
        root,
        "-c",
        "fetch.fsckObjects=true",
        "fetch",
        "--no-tags",
        "--no-write-fetch-head",
        "--no-recurse-submodules",
        "--no-auto-maintenance",
        "--",
        target,
        commit,
        error="git_fetch_failed",
    )
    _require(
        _git(root, "cat-file", "-t", commit) == b"commit\n"
        and int(_git(root, "cat-file", "-s", commit)) <= 65536,
        "invalid_git_commit",
    )
    headers = _git(root, "cat-file", "commit", commit).partition(b"\n\n")[0].splitlines()
    parents = [line[7:] for line in headers if line.startswith(b"parent ")]
    _require(parents == [base.encode()], "git_base_changed")

    # Reconstruct from the trusted parent + approved paths. A tree mismatch catches
    # unlisted changes, including renames, deletions, executable bits and gitlinks.
    entries = bytearray()
    fingerprints = {}
    for path, (mode, oid) in _blobs(root, commit, files).items():
        _require(mode == before[path][0], "invalid_git_scope")
        _require(int(_git(root, "cat-file", "-s", oid.decode())) <= MAX_SIZE, "invalid_git_scope")
        raw = _git(root, "cat-file", "blob", oid.decode())
        fingerprints[path] = hashlib.sha256(raw).hexdigest()
        entries.extend(mode + b" " + oid + b"\t" + os.fsencode(path) + b"\0")
    tree = _index_tree(root, base, entries)
    _require(headers[0] == b"tree " + tree, "invalid_git_scope")
    _require(content_id([content_id(fingerprints), {}]) == digest, "git_inputs_changed")
    if not local:
        _git(root, "update-ref", "--no-deref", ref, commit, "", error="git_branch_collision")
    return {"branch": name, "commit": commit, "base": base}


def resume(root, remote, files, revision, digest):
    """Only reopen the exact tracked bytes from this checkout's prior Git delivery."""
    _publication_policy(root)
    base, modes, changed, actual = _state(root, files, clean=False)
    ref = "refs/heads/" + branch(revision)
    local = _git(root, "for-each-ref", "--format=%(objectname)", ref).strip()
    _require(local and content_id([content_id(actual), {}]) == digest, "git_inputs_changed")
    prior = receive(root, remote, base, revision, files, digest)
    tree = _tree(root, base, modes, changed, actual)
    _require(
        tree == _git(root, "rev-parse", prior["commit"] + "^{tree}").strip(), "git_inputs_changed"
    )
    return base
