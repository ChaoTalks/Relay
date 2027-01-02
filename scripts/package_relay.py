"""Build a reproducible, offline Relay ZIP from an explicit set of public files."""

import argparse
import os
import re
import stat
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
SENSITIVE = re.compile(
    rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----"
    rb"|\b(?:github_pat_|gh[pousr]_|sk-|Bearer )[a-zA-Z0-9_-]{30,}"
)
FILES = (
    "README.md",
    "README.zh-CN.md",
    "PRODUCT.md",
    "PRODUCT.zh-CN.md",
    "INSTALL.md",
    "INSTALL.zh-CN.md",
    "assets/relay.svg",
    "install.py",
    "skills/relay/SKILL.md",
    "skills/relay/advanced.md",
    "skills/relay/agents/openai.yaml",
    "docs/devices.md",
    "docs/devices.zh-CN.md",
    "docs/dispatch.md",
    "docs/dispatch.zh-CN.md",
    "local_mcp/automatic_handoff.py",
    "local_mcp/completion.py",
    "local_mcp/continuity.py",
    "local_mcp/devices.py",
    "local_mcp/discovery.py",
    "local_mcp/dispatch.py",
    "LICENSE",
    "SECURITY.md",
    "SECURITY.zh-CN.md",
    "CHANGELOG.md",
    "CHANGELOG.zh-CN.md",
    "CONTRIBUTING.md",
    "CONTRIBUTING.zh-CN.md",
    "docs/connector.md",
    "docs/connector.zh-CN.md",
    "docs/folder.md",
    "docs/folder.zh-CN.md",
    "docs/ssh.md",
    "docs/ssh.zh-CN.md",
    "examples/local_edit.py",
    "examples/qwen_worker.py",
    "examples/warm_worker.py",
    "启动接力台.command",
    "local_mcp/README.md",
    "local_mcp/README.zh-CN.md",
    "local_mcp/__init__.py",
    "local_mcp/pair.py",
    "local_mcp/connect.py",
    "local_mcp/desk.html",
    "local_mcp/desk.py",
    "local_mcp/exchange.py",
    "local_mcp/folder.py",
    "local_mcp/http_bridge.py",
    "local_mcp/memory.py",
    "local_mcp/memory_folder.py",
    "local_mcp/memory_git.py",
    "local_mcp/memory_pair.py",
    "local_mcp/memory_recall.py",
    "local_mcp/memory_service.py",
    "local_mcp/memory_ssh.py",
    "local_mcp/memory_sync.py",
    "local_mcp/muse.py",
    "local_mcp/peer.py",
    "local_mcp/planner.py",
    "local_mcp/remote.py",
    "local_mcp/server.py",
    "local_mcp/store.py",
    "local_mcp/team.py",
    "local_mcp/team_agree.py",
    "local_mcp/team_cases.py",
    "local_mcp/team_compare.py",
    "local_mcp/team_contract.py",
    "local_mcp/team_decide.py",
    "local_mcp/team_discover.py",
    "local_mcp/team_git.py",
    "local_mcp/team_graph.py",
    "local_mcp/team_integrate.py",
    "local_mcp/team_listen.py",
    "local_mcp/team_mcp.py",
    "local_mcp/team_merge.py",
    "local_mcp/team_packet.py",
    "local_mcp/team_source.py",
    "local_mcp/team_wake.py",
    "local_mcp/usage.py",
    "local_mcp/verification.py",
)

SOURCE_FILES = (
    ".github/workflows/test.yml",
    ".gitignore",
    "pyproject.toml",
    "examples/__init__.py",
    "scripts/__init__.py",
    "formal/__init__.py",
    "formal/README.md",
    "formal/README.zh-CN.md",
    "formal/Business.tla",
    "formal/orders.json",
    "formal/policy.py",
    "formal/Council.tla",
    "formal/Council.cfg",
    "formal/Dispatch.tla",
    "formal/Dispatch.cfg",
    "formal/Sync.tla",
    "formal/Sync.cfg",
    "formal/replay.py",
    "formal/results.json",
    "scripts/check_council.py",
    "scripts/check_tla.py",
    "scripts/package_relay.py",
    "tests/test_council_policy.py",
    "tests/test_formal.py",
    "tests/test_local_mcp.py",
    "tests/test_local_verification.py",
    "tests/test_conclusion.py",
    "tests/test_memory.py",
    "tests/test_handoff_transitions.py",
    "tests/test_memory_boundaries.py",
    "tests/test_memory_folder.py",
    "tests/test_memory_git.py",
    "tests/test_memory_pair.py",
    "tests/test_memory_recall.py",
    "tests/test_memory_service.py",
    "tests/test_memory_ssh.py",
    "tests/test_memory_sync.py",
    "tests/test_contract_advice.py",
    "tests/test_contract_compact.py",
    "tests/test_contract_independent.py",
    "tests/test_contract_targets.py",
    "tests/test_team.py",
    "tests/test_team_behavior.py",
    "tests/test_team_cases.py",
    "tests/test_team_compare.py",
    "tests/test_team_contract.py",
    "tests/test_team_cross_repo.py",
    "tests/test_team_decide.py",
    "tests/test_team_discover.py",
    "tests/test_team_graph.py",
    "tests/test_team_integrate.py",
    "tests/test_team_listen.py",
    "tests/test_team_merge.py",
    "tests/test_team_packet.py",
    "tests/test_team_source.py",
    "tests/test_team_git.py",
    "tests/test_team_wake.py",
    "tests/test_local_edit.py",
    "tests/test_wire_bytes.py",
    "tests/test_wire_consumers.py",
    "tests/test_wire_hash.py",
    "tests/test_wire_roundtrip.py",
    "tests/test_reply_lines.py",
    "tests/test_review_label.py",
    "tests/test_repeat_handoff.py",
    "tests/test_muse_exchange.py",
    "tests/test_relay_desk.py",
    "tests/test_workspace_connect.py",
    "tests/test_workspace_inputs.py",
    "tests/test_exchange.py",
    "tests/test_folder.py",
    "tests/test_http_bridge.py",
    "tests/test_peer.py",
    "tests/test_remote.py",
    "tests/test_warm_worker.py",
    "tests/test_json_worker.py",
    "tests/test_accounting_vectors.py",
    "tests/test_batch_window.py",
    "tests/test_boundary_vectors.py",
    "tests/test_release.py",
    "tests/test_install.py",
    "tests/test_devices.py",
    "tests/test_discovery.py",
    "tests/test_dispatch.py",
    "tests/test_planner.py",
    "tests/test_queue_economics.py",
    "tests/test_usage.py",
    "tests/test_routing_vectors.py",
)


def public_file(filename):
    """Open every path component without following links."""
    parts = Path(filename).parts
    if not parts or Path(filename).is_absolute() or ".." in parts:
        raise ValueError(f"Outside Relay: {filename}")
    with ExitStack() as stack:
        flags = os.O_RDONLY | os.O_NOFOLLOW
        directory = os.open(ROOT, flags | os.O_DIRECTORY)
        stack.callback(os.close, directory)
        for parent in parts[:-1]:
            directory = os.open(parent, flags | os.O_DIRECTORY, dir_fd=directory)
            stack.callback(os.close, directory)
        fd = os.open(parts[-1], flags | os.O_NONBLOCK, dir_fd=directory)
        stack.callback(os.close, fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"Expected a regular, unlinked file: {filename}")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read()
    local_paths = [Path.home()]
    if len(ROOT.parent.parts) > 2:
        local_paths.append(ROOT.parent)
    if (
        b"\0" in data
        or SENSITIVE.search(data)
        or any(len(path.parts) > 1 and (os.fsencode(path) + b"/") in data for path in local_paths)
    ):
        raise ValueError(f"Unexpected binary data, credential pattern or local path in {filename}")
    return data


def package(destination, *, source=False, installer=False):
    """Build in memory first so missing or unsafe inputs leave no partial archive."""
    if installer and source:
        raise ValueError("Choose either --source or --installer")
    files = FILES + (SOURCE_FILES if source else ())
    if installer:
        files += ("__main__.py",)
    result = BytesIO()
    with ZipFile(result, "w") as bundle:
        for filename in files:
            entry = ZipInfo(filename if installer else "Relay/" + filename)
            entry.create_system = 3
            executable = filename.endswith((".command", "/pair.py"))
            entry.external_attr = (0o100755 if executable else 0o100644) << 16
            payload = public_file("install.py" if filename == "__main__.py" else filename)
            bundle.writestr(entry, payload, compress_type=ZIP_DEFLATED)
    with Path(destination).open("xb") as output:
        output.write(result.getbuffer())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source", action="store_true", help="Include tests, docs and build files")
    parser.add_argument(
        "--installer", action="store_true", help="Build a single offline Python zipapp"
    )
    opts = parser.parse_args()
    try:
        package(opts.output, source=opts.source, installer=opts.installer)
    except (OSError, ValueError) as error:
        parser.error(str(error))
