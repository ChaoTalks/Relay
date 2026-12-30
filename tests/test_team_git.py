"""Review branch delivery uses disposable local repositories only."""

import shutil
import subprocess

import pytest

from local_mcp import team_git
from local_mcp.store import Problem, snapshot

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="Git CLI required")
REV = "a" * 64
FILE = "src/client code.py"


def git(root, *args):
    return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=root)


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    root, peer = tmp_path / "client", tmp_path / "review.git"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / "src").mkdir()
    (root / FILE).write_text("original")
    (root / "contract").write_text("old")
    (root / "other").write_text("unrelated")
    git(root, "add", "--", "src", "contract", "other")
    git(root, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "base")
    git(root, "clone", "--bare", "-q", ".", str(peer))
    git(root, "remote", "add", "team", str(peer))
    (root / ".agent-space").mkdir()
    (root / ".agent-space/.gitignore").write_text("*\n")
    (root / ".agent-space/private").write_text("never send")
    return root, peer


def test_review_only_contains_verified_paths_and_retry_keeps_identity(checkout, monkeypatch):
    root, peer = checkout
    files = [FILE, "contract"]
    pin = team_git.destination(root, "team")
    base = team_git.prepare(root, "team", files)
    (root / FILE).write_bytes(b"new\n")
    (root / "contract").write_text("changed")
    fingerprints = snapshot(root, files)
    before = (root / ".git/index").read_bytes()
    monkeypatch.setenv("GIT_INDEX_FILE", str(root / "other"))
    for attempt in range(2):
        result = team_git.publish(root, "team", base, fingerprints, REV, expected_destination=pin)
        if attempt == 0:
            first = result
        assert first == result
    monkeypatch.delenv("GIT_INDEX_FILE")
    name = team_git.branch(REV)
    sha = git(peer, "rev-parse", name).decode().strip()
    assert result == {"branch": "codex/relay-" + REV, "commit": sha, "base": base}
    assert (root / ".git/index").read_bytes() == before
    assert git(root, "branch", "--show-current") == b"main\n"
    assert git(root, "rev-parse", "HEAD") == git(peer, "rev-parse", "main")
    assert git(peer, "rev-parse", sha + "^").decode().strip() == base
    assert git(peer, "show", sha + ":" + FILE) == b"new\n"
    assert git(peer, "diff", "--name-only", base, name).decode().splitlines() == ["contract", FILE]
    assert (root / FILE).read_bytes() == b"new\n"


@pytest.mark.parametrize("change", ["untracked", "tracked", "staged", "missing"])
def test_refuse_dirty_start_and_unrelated_edits(checkout, change):
    root, peer = checkout
    base = team_git.prepare(root, "team", [FILE])
    if change == "untracked":
        (root / "new").write_text("unknown")
    elif change == "missing":
        (root / "other").unlink()
    else:
        (root / "other").write_text("user change")
        if change == "staged":
            git(root, "add", "other")
    with pytest.raises(Problem, match="git_checkout_dirty"):
        team_git.prepare(root, "team", [FILE])
    (root / FILE).write_text("verified")
    with pytest.raises(Problem, match="git_checkout_dirty"):
        team_git.publish(root, "team", base, snapshot(root, [FILE]), REV)
    assert b"codex/" not in git(peer, "show-ref")


def test_guard_remote_project_and_registered_paths(checkout):
    root, peer = checkout
    with pytest.raises(Problem, match="git_checkout_required"):
        team_git.prepare(root / "src", "team", ["client code.py"])
    for remote in ("--force", str(peer), "origin", "a;b", "foo/bar"):
        with pytest.raises(Problem, match="invalid_git_remote"):
            team_git.prepare(root, remote, [FILE])
    for scope in ([], ["../source"], [FILE, FILE], [".git/config"], ["unknown"]):
        with pytest.raises(Problem):
            team_git.prepare(root, "team", scope)
    (root / "alias").symlink_to(root / FILE)
    with pytest.raises(Problem, match="unsafe_reference"):
        team_git.prepare(root, "team", ["alias"])
    git(root, "remote", "set-url", "--add", "--push", "team", str(peer))
    git(root, "remote", "set-url", "--add", "--push", "team", str(peer) + ".second")
    with pytest.raises(Problem, match="invalid_git_remote"):
        team_git.destination(root, "team")


def test_recheck_receipt_remote_and_parent(checkout):
    root, peer = checkout
    pin = team_git.destination(root, "team")
    base = team_git.prepare(root, "team", [FILE])
    with pytest.raises(Problem, match="git_no_changes"):
        team_git.publish(root, "team", base, snapshot(root, [FILE]), REV)
    (root / FILE).write_text("checked")
    approved = snapshot(root, [FILE])
    (root / FILE).write_text("later")
    with pytest.raises(Problem, match="git_inputs_changed"):
        team_git.publish(root, "team", base, approved, REV)
    (root / FILE).write_text("checked")
    with pytest.raises(Problem, match="git_base_changed"):
        team_git.publish(root, "team", "0" * len(base), approved, REV)
    git(root, "remote", "set-url", "team", str(peer) + ".other")
    with pytest.raises(Problem, match="git_remote_changed"):
        team_git.publish(root, "team", base, approved, REV, expected_destination=pin)
    assert b"codex/" not in git(peer, "show-ref")


@pytest.mark.parametrize("side", ["local", "remote"])
def test_never_advance_an_occupied_branch_even_if_fast_forwardable(checkout, side):
    root, peer = checkout
    base = team_git.prepare(root, "team", [FILE])
    (root / FILE).write_text("verified")
    name = team_git.branch(REV)
    git(root if side == "local" else peer, "branch", name)
    with pytest.raises(Problem, match="git_branch_collision"):
        team_git.publish(root, "team", base, snapshot(root, [FILE]), REV)
    assert git(root if side == "local" else peer, "rev-parse", name).decode().strip() == base


def test_never_publish_private_base_history(checkout):
    root, peer = checkout
    git(
        root,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.org",
        "commit",
        "-qm",
        "private",
        "--allow-empty",
    )
    base = team_git.prepare(root, "team", [FILE])
    (root / FILE).write_text("verified")
    with pytest.raises(Problem, match="git_base_unpublished"):
        team_git.publish(root, "team", base, snapshot(root, [FILE]), REV)
    assert b"codex/" not in git(peer, "show-ref")


def test_temporary_push_failure_reuses_review_without_rewriting_changes(checkout, monkeypatch):
    root, peer = checkout
    base = team_git.prepare(root, "team", [FILE, "contract"])
    (root / FILE).write_text("verified")
    files = snapshot(root, [FILE, "contract"])
    original = team_git._git

    def unavailable(project, verb, *args, **kwargs):
        if verb == "push":
            raise Problem("git_push_failed")
        return original(project, verb, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(team_git, "_git", unavailable)
        with pytest.raises(Problem, match="git_push_failed"):
            team_git.publish(root, "team", base, files, REV)
    name = team_git.branch(REV)
    commit = git(root, "rev-parse", name).decode().strip()
    assert b"codex/" not in git(peer, "show-ref")
    assert team_git.publish(root, "team", base, files, REV)["commit"] == commit
    assert git(peer, "rev-parse", name).decode().strip() == commit
    (root / FILE).write_text("different")
    with pytest.raises(Problem, match="git_branch_collision"):
        team_git.publish(root, "team", base, snapshot(root, [FILE, "contract"]), REV)
    assert git(peer, "rev-parse", name).decode().strip() == commit


def test_decline_converted_unchanged_input_different_from_verified_bytes(checkout):
    root, peer = checkout
    (root / "contract").write_bytes(b"old\n")
    git(root, "add", "--", "contract")
    git(
        root,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.org",
        "commit",
        "-qm",
        "line ending fixture",
    )
    git(root, "push", "-q", "team", "main")
    (root / ".git/info/attributes").write_text("contract text eol=crlf\n")
    (root / "contract").write_bytes(b"old\r\n")
    git(root, "add", "--", "contract")
    base = team_git.prepare(root, "team", [FILE, "contract"])
    (root / FILE).write_text("verified")
    with pytest.raises(Problem, match="git_inputs_changed"):
        team_git.publish(root, "team", base, snapshot(root, [FILE, "contract"]), REV)
    assert b"codex/" not in git(peer, "show-ref")


def incoming(checkout):
    root, peer = checkout
    client = peer.parent / "reviewer"
    git(root, "clone", "-q", str(peer), str(client))
    base = team_git.prepare(root, "team", [FILE, "contract"])
    (root / FILE).write_text("checked")
    (root / "contract").write_text("compatible")
    files = [FILE, "contract"]
    fingerprints = snapshot(root, files)
    result = team_git.publish(root, "team", base, fingerprints, REV)
    digest = team_git.content_id([team_git.content_id(fingerprints), {}])
    return client, result, files, digest


def test_receive_verified_commit_without_checkout_or_fetch_head(checkout):
    root, result, files, digest = incoming(checkout)
    before = (root / ".git/index").read_bytes()
    (root / "other").write_text("unsaved changes")
    for _ in range(2):
        assert team_git.receive(root, "origin", result["base"], REV, files, digest) == result
    assert git(root, "rev-parse", "HEAD").decode().strip() == result["base"]
    assert git(root, "show", result["commit"] + ":" + FILE) == b"checked"
    assert (root / FILE).read_text() == "original"
    assert (root / "other").read_text() == "unsaved changes"
    assert not (root / ".git/FETCH_HEAD").exists()
    assert before == (root / ".git/index").read_bytes()


@pytest.mark.parametrize(
    "error", ["git_inputs_changed", "invalid_git_scope", "git_branch_collision"]
)
def test_receive_refuses_mismatched_scope_digest_or_local_branch(checkout, error):
    root, result, files, digest = incoming(checkout)
    if error == "git_inputs_changed":
        digest = "0" * 64
    elif error == "invalid_git_scope":
        files = ["contract"]
    else:
        git(root, "branch", result["branch"])
    with pytest.raises(Problem, match=error):
        team_git.receive(root, "origin", None, REV, files, digest)
    assert result["commit"].encode() not in git(root, "show-ref")


@pytest.mark.parametrize("change", ["delete", "executable", "symlink", "extra", "parent", "merge"])
def test_receive_rejects_untrusted_commit_before_creating_a_ref(checkout, change):
    root, peer = checkout
    client = peer.parent / "reviewer"
    git(root, "clone", "-q", str(peer), str(client))
    name = team_git.branch(REV)
    base = git(root, "rev-parse", "HEAD").decode().strip()
    args = ["-c", "user.name=Test", "-c", "user.email=test@example.org", "commit-tree"]
    (root / FILE).write_text("checked")
    if change == "delete":
        (root / "contract").unlink()
    if change == "symlink":
        (root / "contract").unlink()
        (root / "contract").symlink_to("other")
    if change == "extra":
        (root / "other").write_text("outside scope")
    git(root, "add", "--", "src", "contract", "other")
    if change == "executable":
        git(root, "update-index", "--chmod=+x", "contract")
    tree = git(root, "write-tree").decode().strip()
    parents = ["-p", base]
    if change in ("parent", "merge"):
        other = git(root, *args, tree, "-m", "extra parent").decode().strip()
        parents = (parents if change == "merge" else []) + ["-p", other]
    sha = git(root, *args, tree, *parents, "-m", "candidate").decode().strip()
    git(root, "push", "-q", "team", sha + ":refs/heads/" + name)
    reason = "git_base_changed" if change in ("parent", "merge") else "invalid_git_scope"
    with pytest.raises(Problem, match=reason):
        team_git.receive(client, "origin", base, REV, [FILE, "contract"], "0" * 64)
    assert name.encode() not in git(client, "show-ref", "--heads")


@pytest.mark.parametrize("hook", ["pre-push", "pre-commit", "prepare-commit-msg", "commit-msg"])
@pytest.mark.parametrize("custom", [False, True])
def test_handoff_declines_executable_hooks_without_running_them(checkout, hook, custom):
    root, peer = checkout
    base = team_git.prepare(root, "team", [FILE])
    folder = root / ".git/hooks"
    if custom:
        folder = root / ".agent-space/custom hooks"
        folder.mkdir()
        git(root, "config", "core.hooksPath", ".agent-space/custom hooks")
    script = folder / hook
    script.write_text("#!/bin/sh\ntouch hook-ran\n")
    script.chmod(0o700)
    with pytest.raises(Problem, match="git_hooks_required"):
        team_git.prepare(root, "team", [FILE])
    (root / FILE).write_text("changed")
    with pytest.raises(Problem, match="git_hooks_required"):
        team_git.publish(root, "team", base, snapshot(root, [FILE]), REV)
    assert not (root / "hook-ran").exists()
    assert b"codex/" not in git(root, "show-ref") + git(peer, "show-ref")


@pytest.mark.parametrize(
    "key,setting",
    [
        ("commit.gpgSign", "true"),
        ("push.gpgSign", "yes"),
        ("push.gpgSign", "if-asked"),
    ],
)
def test_signed_publication_stays_with_local_owner(checkout, key, setting):
    root, peer = checkout
    base = team_git.prepare(root, "team", [FILE])
    git(root, "config", key, setting)
    with pytest.raises(Problem, match="git_signing_required"):
        team_git.prepare(root, "team", [FILE])
    (root / FILE).write_text("changed")
    with pytest.raises(Problem, match="git_signing_required"):
        team_git.publish(root, "team", base, snapshot(root, [FILE]), REV)
    assert b"codex/" not in git(root, "show-ref") + git(peer, "show-ref")


def test_inactive_hook_and_explicit_false_do_not_block_but_launcher_policy_does(
    checkout, monkeypatch
):
    root, _ = checkout
    hook = root / ".git/hooks/pre-push"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o600)
    git(root, "config", "commit.gpgSign", "false")
    git(root, "config", "push.gpgSign", "false")
    assert team_git.prepare(root, "team", [FILE])
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "commit.gpgSign")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "true")
    with pytest.raises(Problem, match="git_signing_required"):
        team_git.prepare(root, "team", [FILE])
