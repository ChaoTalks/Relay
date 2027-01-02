"""Install Relay in one project. Offline unless you explicitly request pairing."""

import argparse
import hashlib
import json
import os
import secrets
import shlex
import sqlite3
import stat
import subprocess
import sys
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path

VERSION = "0.8.0"
PROGRAM = ".agent-space/relay"
SKILLS = {"codex": ".agents/skills/relay", "claude": ".claude/skills/relay"}
CLIENTS = {"codex": ("codex",), "claude": ("claude",), "both": tuple(SKILLS), "generic": ()}
MODULES = (
    "__init__",
    "automatic_handoff",
    "completion",
    "connect",
    "continuity",
    "coord",
    "coord_cases",
    "coord_view",
    "desk",
    "devices",
    "discovery",
    "dispatch",
    "exchange",
    "folder",
    "http_bridge",
    "memory",
    "memory_folder",
    "memory_git",
    "memory_pair",
    "memory_recall",
    "memory_service",
    "memory_ssh",
    "memory_sync",
    "muse",
    "pair",
    "peer",
    "planner",
    "remote",
    "server",
    "store",
    "team",
    "team_agree",
    "team_cases",
    "team_compare",
    "team_contract",
    "team_decide",
    "team_discover",
    "team_git",
    "team_graph",
    "team_integrate",
    "team_listen",
    "team_mcp",
    "team_merge",
    "team_packet",
    "team_source",
    "team_wake",
    "usage",
    "verification",
)
# Earlier 0.7.0 manifests can predate the product guide or the translations.
ADDED_DOCS = (
    "skills/relay/advanced.md",
    "PRODUCT.md",
    "README.zh-CN.md",
    "PRODUCT.zh-CN.md",
    "INSTALL.zh-CN.md",
    "assets/relay.svg",
    "SECURITY.zh-CN.md",
    "CHANGELOG.zh-CN.md",
    "CONTRIBUTING.zh-CN.md",
    "local_mcp/README.zh-CN.md",
    "docs/connector.zh-CN.md",
    "docs/coordination.md",
    "docs/coordination.zh-CN.md",
    "docs/devices.zh-CN.md",
    "docs/dispatch.zh-CN.md",
    "docs/folder.zh-CN.md",
    "docs/ssh.zh-CN.md",
)
RUNTIME = (
    "install.py",
    "LICENSE",
    "INSTALL.md",
    "README.md",
    *ADDED_DOCS,
    "SECURITY.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "docs/ssh.md",
    "docs/connector.md",
    "docs/folder.md",
    "docs/devices.md",
    "docs/dispatch.md",
    "local_mcp/README.md",
    "local_mcp/desk.html",
    "skills/relay/SKILL.md",
    "skills/relay/agents/openai.yaml",
    "examples/qwen_worker.py",
    "examples/warm_worker.py",
    *(f"local_mcp/{name}.py" for name in MODULES),
)
MANIFEST = "manifest.json"


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def file_bytes(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 2_000_000:
        raise ValueError(f"Expected a regular, unlinked file: {path.name}")
    return path.read_bytes()


def directory(root, relative, create=False):
    path = root
    for part in Path(relative).parts:
        path = path / part
        if create:
            path.mkdir(mode=0o700, exist_ok=True)
        info = path.lstat()
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"Expected an ordinary directory: {part}")
        if part == ".agent-space" and (info.st_mode & 0o077 or info.st_uid != os.getuid()):
            raise ValueError("Expected private .agent-space (0700)")
    return path


def sources(names=RUNTIME):
    archive = getattr(globals().get("__loader__"), "archive", None)
    if archive:
        with zipfile.ZipFile(archive) as z:
            return {p: z.read(p) for p in names}
    base = Path(__file__).resolve().parent
    return {p: file_bytes(directory(base, Path(p).parent) / Path(p).name) for p in names}


def layout(client, installed=None):
    # Older manifests predate memory, discovery or some guides. Check every listed file.
    additions = (
        *ADDED_DOCS,
        "local_mcp/automatic_handoff.py",
        "local_mcp/completion.py",
        "local_mcp/continuity.py",
        "local_mcp/coord.py",
        "local_mcp/coord_cases.py",
        "local_mcp/coord_view.py",
        "local_mcp/discovery.py",
        "local_mcp/memory.py",
        "local_mcp/memory_folder.py",
        "local_mcp/memory_git.py",
        "local_mcp/memory_pair.py",
        "local_mcp/memory_recall.py",
        "local_mcp/memory_service.py",
        "local_mcp/memory_ssh.py",
        "local_mcp/memory_sync.py",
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
    )
    runtime = (
        name
        for name in RUNTIME
        if installed is None or name not in additions or f"{PROGRAM}/{name}" in installed
    )
    return {
        PROGRAM: (*runtime, "relay"),
        **{
            SKILLS[c]: ("SKILL.md", "agents/openai.yaml") if c == "codex" else ("SKILL.md",)
            for c in CLIENTS[client]
        },
    }


def payload(client):
    src = sources()
    launcher = (
        "#!/bin/sh\nset -eu\n"
        'app=$(CDPATH="" cd -P "$(dirname "$0")" && pwd -P)\n'
        f'exec {shlex.quote(sys.executable)} -IB "$app/local_mcp/pair.py" --project "$app/../.." "$@"\n'
    )
    src["relay"] = launcher.encode()
    return {
        f"{part}/{name}": src[name if part == PROGRAM else "skills/relay/" + name]
        for part, files in layout(client).items()
        for name in files
    }


def inventory(root, client, installed=None):
    seen = {}
    for part, names in layout(client, installed).items():
        base = directory(root, part)
        allowed = {*names}
        if part == PROGRAM:
            allowed.add(MANIFEST)
        parents = {str(p) for n in allowed for p in Path(n).parents}
        for path in base.rglob("*"):
            rel = str(path.relative_to(base))
            if path.is_symlink() or (rel not in (parents if path.is_dir() else allowed)):
                raise ValueError(f"Unmanaged entry in {part}: {rel}")
        for name in names:
            seen[f"{part}/{name}"] = digest(file_bytes(base / name))
    return seen


def inspect(root):
    base = directory(root, PROGRAM)
    record = json.loads(file_bytes(base / MANIFEST))
    if (
        not isinstance(record, dict)
        or record.get("version") not in ("0.7.0", VERSION)
        or record.get("client") not in CLIENTS
        or not isinstance(record.get("files"), dict)
    ):
        raise ValueError("Unrecognized installation. Preserve existing files.")
    # Only earlier releases can omit files added to the current distribution.
    legacy = record["files"] if record["version"] != VERSION else None
    if record["files"] != inventory(root, record["client"], legacy) or not os.access(
        base / "relay", os.X_OK
    ):
        raise ValueError("Relay files were modified. No files removed.")
    return record


def smoke(app):
    """Two independent processes and an actual round trip, outside the target project."""
    with tempfile.TemporaryDirectory(prefix="relay check ") as tmp:
        # The launcher pins the install-time interpreter. A different Python
        # running doctor can still import pair.py after that interpreter is gone.
        try:
            subprocess.run(
                [str(app / "relay"), "--help"],
                cwd=tmp,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=15,
                check=True,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError(
                "Relay launcher failed. Check the Python environment used for installation."
            ) from exc
        project = Path(tmp).resolve() / "project"
        project.mkdir()
        mailbox = str(project.parent / "mail")

        def call(*args, wire=""):
            r = subprocess.run(
                [
                    sys.executable,
                    "-IB",
                    str(app / "local_mcp/pair.py"),
                    "--project",
                    str(project),
                    *args,
                ],
                cwd=tmp,
                capture_output=True,
                input=wire,
                text=True,
                timeout=15,
                check=True,
            )
            return r.stdout

        nonce = secrets.token_hex(12)
        task = {
            "task": "local-test",
            "goal": "Verify delivery",
            "context": nonce,
            "next_step": "Check text",
        }
        call("create", wire=json.dumps(task))
        messages = [
            ("initialize", {}),
            ("tools/list", {}),
            ("tools/call", {"name": "work_read", "arguments": {"task": "local-test"}}),
        ]
        wire = "".join(
            json.dumps({"jsonrpc": "2.0", "id": i, "method": m, "params": p}) + "\n"
            for i, (m, p) in enumerate(messages, 1)
        )
        frames = call(
            "serve", "--agent", "reader", "--access", "reader", "--task", "local-test", wire=wire
        )
        init, tools, read = [json.loads(line)["result"] for line in frames.splitlines()]
        if (
            init["serverInfo"]["name"] != "local_space"
            or {t["name"] for t in tools["tools"]} != {"work_read", "workspace_brief"}
            or read["isError"]
            or json.loads(read["content"][0]["text"])["context"] != nonce
        ):
            raise ValueError("Scoped MCP check failed")
        channel = ("folder", "--folder", mailbox)
        offered = json.loads(call(*channel, "--task", "local-test"))
        call(*channel, "--reply", offered["id"], wire="Confirmed " + nonce)
        review = json.loads(call(*channel, "--task", "local-test"))
        if (
            review["status"] != "answered"
            or not review["created"]
            or not json.loads(call("read", review["task"]))["context"].endswith(
                "Confirmed " + nonce
            )
        ):
            raise ValueError("Local return trip failed")
    return {"mcp_read": True, "local_reply": True}


def remove_known(files, dirs):
    for path in reversed(files):
        path.unlink()
    for path in sorted(dirs, key=lambda p: len(p.parts), reverse=True):
        path.rmdir()


def install(root, client):
    data = payload(client)
    record = {
        "version": VERSION,
        "client": client,
        "files": {p: digest(b) for p, b in data.items()},
    }
    space = directory(root, ".agent-space", True)
    ignore = space / ".gitignore"
    if not os.path.lexists(ignore):
        with ignore.open("xb") as f:
            f.write(b"*\n")
    if file_bytes(ignore) != b"*\n":
        raise ValueError("Existing .agent-space ignore rules do not match. Preserved.")
    pending = layout(client)
    extending = os.path.lexists(root / PROGRAM)
    if extending:
        existing = inspect(root)
        if existing == record:
            return False, smoke(root / PROGRAM)
        if (
            existing["version"] != VERSION
            or existing["client"] != "generic"
            or any(record["files"].get(k) != v for k, v in existing["files"].items())
        ):
            raise ValueError(
                "Different installation present. Inspect and uninstall before switching."
            )
        del pending[PROGRAM]
    for part in pending:
        directory(root, Path(part).parent, True)
        if os.path.lexists(root / part):
            raise ValueError(f"Already exists: {part}")
    files = []
    dirs = set()
    try:
        for part, names in pending.items():
            base = root / part
            base.mkdir(mode=0o700)
            dirs.add(base)
            for name in names:
                path = base / name
                for parent in reversed(path.relative_to(base).parents):
                    here = base / parent
                    if here not in dirs:
                        here.mkdir(mode=0o700)
                        dirs.add(here)
                with path.open("xb") as stream:
                    files.append(path)
                    stream.write(data[f"{part}/{name}"])
                if name == "relay":
                    path.chmod(0o700)
        manifest = root / PROGRAM / MANIFEST
        if record["files"] != inventory(root, client):
            raise ValueError("Unexpected contents after installation")
        checks = smoke(root / PROGRAM)
        target = manifest.with_name(".new-" + secrets.token_hex(8)) if extending else manifest
        with target.open("x") as f:
            files.append(target)
            json.dump(record, f, sort_keys=True, indent=2)
        if extending:
            os.replace(target, manifest)
    except BaseException:
        remove_known(files, dirs)
        raise
    return True, checks


def install_client(root, client):
    try:
        changed, checks = install(root, client)
        return client, changed, checks
    except PermissionError as error:
        # A sandbox can protect project skill directories. Never write instructions
        # to a different discovery path or modify global settings as a workaround.
        if not error.filename or not any(
            Path(error.filename).is_relative_to(root / Path(SKILLS[c]).parts[0])
            for c in CLIENTS[client]
        ):
            raise
        changed, checks = install(root, "generic")
        return "generic", changed, checks


def uninstall(root, record):
    # The local database survives uninstall. A future install must not inherit auto grants.
    workspace = root / ".agent-space/workspace.sqlite3"
    if workspace.exists() and f"{PROGRAM}/local_mcp/automatic_handoff.py" in record["files"]:
        if workspace.is_symlink() or not workspace.is_file():
            raise ValueError("Invalid workspace database path")
        with closing(sqlite3.connect(workspace.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='automatic_handoffs'"
            ).fetchone():
                for client in SKILLS:
                    if db.execute(
                        "SELECT 1 FROM automatic_handoffs WHERE client=?", (client,)
                    ).fetchone():
                        raise ValueError(
                            f"Before uninstall, run {PROGRAM}/relay auto off --client {client}"
                        )
    files = [root / PROGRAM / MANIFEST] + [root / k for k in record["files"]]
    files.sort(key=lambda path: int(not path.is_relative_to(root / PROGRAM)))
    dirs = set()
    for part, names in layout(record["client"], record["files"]).items():
        for name in names:
            dirs.update(root / part / parent for parent in Path(name).parents)
    remove_known(files, dirs)


def worker(opts):
    """Install a private on-demand adapter without starting a server or fetching a model."""
    if opts.model is None or not opts.model.is_absolute() or not opts.python.is_absolute():
        raise ValueError("Supply absolute --model and --python paths")
    model = opts.model.resolve(strict=True)
    if not model.is_dir() or not (model / "config.json").is_file():
        raise ValueError("Expected local model weights and config.json")
    if opts.qwen4 and not (model / "tokenizer-compat").is_dir():
        raise ValueError("Qwen4 requires tokenizer-compat in the model directory")
    if not 1 <= opts.idle_seconds <= 600:
        raise ValueError("Choose an idle timeout of 1 to 600 seconds")
    python = str(opts.python)
    probe = subprocess.run(
        [
            python,
            "-IB",
            "-c",
            "import sys, importlib.metadata as m; sys.exit(1) if sys.version_info < (3,11) else print(m.version('vllm'))",
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if probe.returncode or not probe.stdout.strip():
        raise ValueError("Provide a trusted Python 3.11+ environment with vLLM already installed")
    target = Path.home() / (".relay-worker-json" if opts.regression_json else ".relay-worker")
    if opts.qwen4:
        target = Path.home() / ".relay-worker-qwen4"
    src = sources(("examples/warm_worker.py", "examples/qwen_worker.py"))
    data = {Path(name).name: value for name, value in src.items()}
    cmd = shlex.join(
        [
            python,
            "-IB",
            str(target / "warm_worker.py"),
            "--state-dir",
            str(target),
            "--model",
            str(model),
            "--idle-seconds",
            str(opts.idle_seconds),
            *(["--regression-json"] if opts.regression_json else []),
            *(["--qwen4"] if opts.qwen4 else []),
            *(["--cache-usage"] if opts.cache_usage else []),
        ]
    )
    data["worker"] = ("#!/bin/sh\nset -eu\numask 077\nexec " + cmd + "\n").encode()
    created = False
    if os.path.lexists(target):
        info = target.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Expected an owner-only worker directory")
        for name, content in data.items():
            if file_bytes(target / name) != content or (target / name).stat().st_mode & 0o077:
                raise ValueError("Worker location already in use. Preserved.")
        if not os.access(target / "worker", os.X_OK):
            raise ValueError("Worker launcher is not executable")
    else:
        target.mkdir(mode=0o700)
        written = []
        try:
            for name, content in data.items():
                with (target / name).open("xb") as f:
                    written.append(target / name)
                    f.write(content)
            (target / "worker").chmod(0o700)
            created = True
        except BaseException:
            remove_known(written, {target})
            raise
    return {
        "ok": True,
        "action": "worker",
        "version": VERSION,
        "changed": created,
        "vllm": probe.stdout.strip(),
        "idle_seconds": opts.idle_seconds,
        "model_started": False,
        "network": False,
        "entry": f"~/{target.name}/worker",
    }


def pairing_runtime(parser, opts):
    """Use the trusted checkout or zipapp's validators before touching the target."""
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        from local_mcp import devices, memory_git
    finally:
        sys.path.pop(0)
        sys.dont_write_bytecode = previous
    try:
        if opts.git_context is not None:
            if not opts.git_context.startswith("https://"):
                parser.error("--git-context requires an HTTPS clone URL")
            memory_git.destination(argparse.Namespace(git=opts.git_context))
        else:
            devices.check_destination(opts.pair, opts.host or opts.pair)
    except devices.Problem as exc:
        parser.error(str(exc))
    return devices


def pair_worker(root, opts, result, devices):
    """Use the installed CLI so source and zipapp installs apply the same SSH checks."""
    cmd = [str(root / PROGRAM / "relay"), "device", "add"]
    if opts.setup_qwen4:
        try:
            result["network"] = True
            path, changed = devices.setup_qwen4(
                root,
                opts.pair,
                opts.host or opts.pair,
                str(opts.model),
                str(opts.python),
                opts.idle_seconds,
                sources(("install.py", "examples/warm_worker.py", "examples/qwen_worker.py")),
            )
        except devices.Problem as exc:
            result.update(ok=False, error=str(exc))
            return
        result["worker"] = {"profile": "qwen4", "changed": changed}
        cmd.append("--worker=" + path)
    if opts.host is not None:
        cmd.append("--host=" + opts.host)
    if opts.test_handoff:
        cmd.append("--test-handoff")
    cmd.extend(["--", opts.pair])
    run_pairing(root, cmd, opts.test_handoff, result)


def pair_context(root, opts, result):
    """Pin a destination. Never grant sharing, start a watcher or send existing notes."""
    cmd = [
        str(root / PROGRAM / "relay"),
        "memory",
        "pair",
        "relay-current",
        "--git",
        opts.git_context,
    ]
    if opts.init_context:
        cmd.append("--init")
    run_pairing(root, cmd, False, result)
    if result["ok"]:
        result["next_step"] = "Compare channel IDs before approving shared handoffs and sync."
    else:
        result["next_step"] = {
            "git_https_auth_required": "Sign in to Git over HTTPS on this device, then retry.",
            "git_sync_not_initialized": "Initialize the empty repository on the first device.",
            "git_sync_unavailable": "Check connectivity and Git read and write access, then retry.",
        }.get(result["error"], "Check the destination and existing pairing before retrying.")


def run_pairing(root, cmd, test_handoff, result):
    result["network"] = True
    try:
        proc = subprocess.run(
            cmd, cwd=root, stdin=subprocess.DEVNULL, capture_output=True, check=False
        )
        if proc.returncode:
            error = json.loads(proc.stderr)["error"]
            result.update(ok=False, error=error)
            return
        pairing = json.loads(proc.stdout)
        handoff = pairing.pop("handoff", None)
        result["pairing"] = pairing
        if test_handoff:
            result["handoff"] = handoff
            if not handoff or handoff["status"] not in ("checked", "review"):
                result.update(ok=False, error="handoff_incomplete")
    except (OSError, ValueError, KeyError, TypeError):
        result.update(ok=False, error="inspect_local_queue_before_retry")


def main():
    parser = argparse.ArgumentParser(
        description=__doc__,
        allow_abbrev=False,
        epilog="Example with a trusted SSH alias and an installed worker: "
        "install --client codex --pair spark --test-handoff. "
        "Allow writes to project skills and SSH in your client. Never resend on timeout.",
    )
    parser.add_argument("action", choices=["install", "doctor", "uninstall", "worker"])
    parser.add_argument("--project", type=Path, default=Path.cwd())
    pairing = parser.add_mutually_exclusive_group()
    pairing.add_argument(
        "--git-context",
        metavar="HTTPS_URL",
        help="Pair relay-current with a dedicated private Git repo. No sync or sharing.",
    )
    parser.add_argument(
        "--init-context",
        action="store_true",
        help="With --git-context, initialize an empty repo once",
    )
    pairing.add_argument(
        "--pair", metavar="NAME", help="After install, pin a pre-trusted SSH worker"
    )
    parser.add_argument("--host", help="Existing SSH destination for --pair (default: NAME)")
    parser.add_argument(
        "--test-handoff",
        action="store_true",
        help="With --pair, send the fixed 9 + 8 sample once. No project content.",
    )
    parser.add_argument(
        "--client", choices=CLIENTS, default="claude" if os.environ.get("CLAUDECODE") else "codex"
    )
    parser.add_argument("--model", type=Path)
    parser.add_argument("--python", type=Path)
    parser.add_argument("--idle-seconds", type=int, default=90)
    parser.add_argument(
        "--cache-usage", action="store_true", help="Report cached input tokens to upgraded senders"
    )
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument(
        "--setup-qwen4",
        action="store_true",
        help="With --pair, install the dedicated Spark worker using remote --model and --python paths",
    )
    profile.add_argument("--qwen4", action="store_true", help="Install a local Qwen4 worker")
    profile.add_argument(
        "--regression-json", action="store_true", help="Install a separate JSON test-data worker"
    )
    opts = parser.parse_args()
    if opts.init_context and not opts.git_context:
        parser.error("--init-context requires --git-context")
    if opts.git_context is not None and opts.action != "install":
        parser.error("--git-context requires install")
    if opts.pair is not None and (opts.action != "install" or not opts.pair):
        parser.error("--pair requires install and a nonempty device name")
    if (opts.host is not None or opts.test_handoff) and opts.pair is None:
        parser.error("--host and --test-handoff require --pair")
    if opts.host == "":
        parser.error("--host requires a nonempty SSH destination")
    if (opts.regression_json or opts.qwen4) and opts.action != "worker":
        parser.error("--regression-json and --qwen4 require the worker action")
    if opts.cache_usage and opts.action != "worker":
        parser.error("--cache-usage requires the worker action")
    if opts.setup_qwen4:
        if not opts.pair or not all(p and p.is_absolute() for p in (opts.model, opts.python)):
            parser.error(
                "--setup-qwen4 requires --pair and absolute remote --model and --python paths"
            )
        if not 1 <= opts.idle_seconds <= 600:
            parser.error("--idle-seconds must be between 1 and 600")
    elif opts.action == "worker":
        opts.python = opts.python or Path(sys.executable)
    elif opts.model or opts.python:
        parser.error("--model and --python require worker or --setup-qwen4")
    os.umask(0o077)
    try:
        if sys.platform not in ("darwin", "linux") or sys.version_info < (3, 11):
            raise ValueError("Use Python 3.11+ on macOS or Linux")
        if opts.action == "worker":
            print(json.dumps(worker(opts)))
            return
        if opts.pair is not None or opts.git_context is not None:
            devices = pairing_runtime(parser, opts)
        root = opts.project.resolve(strict=True)
        if not root.is_dir():
            raise ValueError("Select an existing project")
        if opts.action == "install":
            client, changed, checks = install_client(root, opts.client)
            version = VERSION
        else:
            record = inspect(root)
            version = record["version"]
            client = record["client"]
            changed = opts.action == "uninstall"
            if changed:
                uninstall(root, record)
                checks = {"preserved_workspace": True}
            else:
                checks = smoke(root / PROGRAM)
        result = {
            "ok": True,
            "version": version,
            "action": opts.action,
            "client": client,
            "changed": changed,
            "checks": checks,
            "skills": list(CLIENTS[client]) if opts.action != "uninstall" else [],
            "skill_permission_required": opts.action == "install" and client != opts.client,
            "network": False,
            "entry": None if opts.action == "uninstall" else PROGRAM + "/relay",
        }
        if opts.action != "uninstall":
            result["local_evidence"] = (
                "Temporary workspace: a separate MCP reader and a local folder reply both matched a random value."
            )
        if (opts.pair or opts.git_context) and result["skill_permission_required"]:
            result.update(ok=False, error="skill_permission_required")
        elif opts.pair is not None:
            pair_worker(root, opts, result, devices)
        elif opts.git_context is not None:
            pair_context(root, opts, result)
        print(json.dumps(result))
        if not result["ok"]:
            raise SystemExit(2)
    except (
        ValueError,
        OSError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
        zipfile.BadZipFile,
        sqlite3.Error,
    ) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
