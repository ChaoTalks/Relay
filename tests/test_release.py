"""Offline release checks. No credentials, native clients or network access required."""

import importlib.util
import json
import os
import re
import runpy
import subprocess
import sys
import tomllib
from pathlib import Path
from zipfile import ZipFile

import pytest

from local_mcp import muse

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("release_relay", ROOT / "scripts/package_relay.py")
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)


def test_standalone_project_metadata():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text())
    project = config["project"]
    assert project["name"] == "relay-agent-workspace"
    repo = project["urls"]["Repository"]
    assert repo == "https://github.com/ChaoTalks/Relay"
    for guide in ("README.md", "README.zh-CN.md", "INSTALL.md", "INSTALL.zh-CN.md"):
        assert f"{repo}.git" in (ROOT / guide).read_text(encoding="utf-8")
    assert project["license"] == "MIT" and project["license-files"] == ["LICENSE"]
    license_text = (ROOT / "LICENSE").read_text()
    assert license_text.startswith("MIT License\n\nCopyright (c) 2026 Relay contributors")
    assert "Permission is hereby granted, free of charge" in license_text
    assert project["requires-python"] == ">=3.11" and not project["dependencies"]
    assert project["scripts"] == {"relay-space": "local_mcp.pair:main"}
    assert config["tool"]["setuptools"]["package-data"]["local_mcp"] == ["desk.html"]


def test_public_guides_have_language_switches_and_packaged_links():
    # SKILL.md is read by the client at runtime, not a user-facing guide.
    guides = {p for p in release.FILES if p.endswith(".md") and not p.startswith("skills/")}
    for path in sorted(guides):
        source = ROOT / path
        chinese = path.endswith(".zh-CN.md")
        other = path.removesuffix(".zh-CN.md") + ".md" if chinese else path[:-3] + ".zh-CN.md"
        assert other in guides
        links = re.findall(
            r'(?:\]\(|(?:href|src)=")([^\s")#]+)', source.read_text(encoding="utf-8")
        )
        assert Path(other).name in links, path
        for target in links:
            if "://" in target:
                continue
            name = (source.parent / target).resolve().relative_to(ROOT).as_posix()
            assert name in release.FILES, (path, target)
            if name in guides and name != other:
                assert name.endswith(".zh-CN.md") == chinese, (path, target)


@pytest.mark.parametrize("suffix", [".md", ".zh-CN.md"])
def test_example_briefs_pass_the_same_disclosure_checks_as_real_handoffs(suffix):
    # Only read the example JSON. Never execute commands copied from a guide.
    for guide in ("README", "local_mcp/README", "docs/folder", "docs/dispatch"):
        content = (ROOT / (guide + suffix)).read_text(encoding="utf-8")
        examples = re.findall(r"create <<'JSON'[^\n]*\n(.*?)\nJSON\n", content, re.DOTALL)
        assert examples, guide
        for example in examples:
            task = {"constraints": "", "evidence": "", "dependencies": [], "files": []}
            task.update(json.loads(example))
            assert muse._brief(task, connector=True)


@pytest.fixture
def tree(tmp_path, monkeypatch):
    root = tmp_path / "Relay checkout"
    for path in release.FILES + release.SOURCE_FILES:
        item = root / path
        item.parent.mkdir(exist_ok=True, parents=True)
        item.write_text("public fixture")
    monkeypatch.setattr(release, "ROOT", root)
    return root


@pytest.mark.parametrize("source", [True, False])
def test_private_data_stays_out_of_zip(tmp_path, tree, source):
    for name in (
        ".agent-space/workspace.sqlite3",
        ".env",
        "Relay-Demo/.agent-space/workspace.sqlite3",
        "Muse-Exchange/task/reply.md",
        "local_mcp/__pycache__/module.pyc",
        "local_mcp/extension.py",
        "examples/worker.env",
        "examples/worker.log",
        "examples/private_worker.py",
        "examples/workspace.sqlite3",
        "examples/model.bin",
        "tests/test_private.py",
        "docs/personal.md",
        ".git/config",
    ):
        path = tree / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text("private")
    (tree.parent / "LICENSE").write_text("different project")
    first = tmp_path / "first.zip"
    release.package(first, source=source)
    expected = release.FILES + (release.SOURCE_FILES if source else ())
    with ZipFile(first) as bundle:
        assert bundle.namelist() == ["Relay/" + item for item in expected]
        assert all(bundle.read(item) == b"public fixture" for item in bundle.namelist())
        for path in (
            "LICENSE",
            "SECURITY.md",
            "README.md",
            "README.zh-CN.md",
            "PRODUCT.md",
            "PRODUCT.zh-CN.md",
            "INSTALL.md",
            "INSTALL.zh-CN.md",
            "assets/relay.svg",
            "local_mcp/desk.html",
        ):
            assert "Relay/" + path in bundle.namelist()
        assert {p for p in bundle.namelist() if p.startswith("Relay/docs/")} == {
            f"Relay/docs/{name}{suffix}"
            for name in ("connector", "coordination", "devices", "dispatch", "folder", "ssh")
            for suffix in (".md", ".zh-CN.md")
        }
        assert [p for p in bundle.namelist() if p.startswith("Relay/examples/")] == [
            "Relay/examples/local_edit.py",
            "Relay/examples/qwen_worker.py",
            "Relay/examples/warm_worker.py",
        ]
        for name in ("remote", "coord", "coord_cases", "coord_view"):
            assert f"Relay/local_mcp/{name}.py" in bundle.namelist()
            assert (f"Relay/tests/test_{name}.py" in bundle.namelist()) is source
        for name in ("启动接力台.command", "local_mcp/pair.py"):
            assert bundle.getinfo("Relay/" + name).external_attr >> 16 == 0o100755
    with pytest.raises(FileExistsError):
        release.package(first, source=source)
    second = tmp_path / "second.zip"
    release.package(second, source=source)
    assert second.read_bytes() == first.read_bytes()
    (tree / "LICENSE").unlink()
    no_license = tmp_path / "unlicensed.zip"
    with pytest.raises(FileNotFoundError):
        release.package(no_license, source=source)
    assert not no_license.exists()


@pytest.mark.parametrize(
    "unsafe",
    [
        "file",
        "directory",
        "license",
        "dangling",
        "hard",
        "missing",
        "home",
        "parent",
        "binary",
        "credential",
    ],
)
def test_unsafe_inputs_fail_without_output(tmp_path, tree, unsafe):
    path = tree / "local_mcp/desk.html"
    target = tmp_path / "other"
    if unsafe == "directory":
        (tree / "local_mcp").rename(target)
        (tree / "local_mcp").symlink_to(target, target_is_directory=True)
    elif unsafe in ("license", "dangling"):
        (tree / "LICENSE").unlink()
        if unsafe == "license":
            target.write_text("private")
        (tree / "LICENSE").symlink_to(target)
    elif unsafe == "file":
        path.rename(target)
        path.symlink_to(target)
    elif unsafe == "hard":
        os.link(path, target)
    elif unsafe == "missing":
        path.unlink()
    elif unsafe == "home":
        path.write_text(str(Path.home() / "personal"))
    elif unsafe == "parent":
        path.write_text(str(tree.parent / "other-project"))
    elif unsafe == "binary":
        path.write_bytes(b"\0")
    elif unsafe == "credential":
        path.write_text("Bearer " + "A" * 40)
    out = tmp_path / "release.zip"
    with pytest.raises((OSError, ValueError)):
        release.package(out, source=True)
    assert not out.exists()


def test_rebuild_from_standalone_source_and_run_offline(tmp_path):
    def run(root, *args, stdin=None):
        return subprocess.run(
            [sys.executable, "-I", "-B", *args],
            cwd=root,
            check=True,
            capture_output=True,
            timeout=25,
            input=stdin,
        )

    source = tmp_path / "source.zip"
    run(ROOT, "scripts/package_relay.py", "--output", source, "--source")
    fresh = tmp_path / "独立 project"
    with ZipFile(source) as bundle:
        assert bundle.read("Relay/LICENSE") == (ROOT / "LICENSE").read_bytes()
        bundle.extractall(fresh)
    checkout = fresh / "Relay"
    rebuilt = tmp_path / "rebuilt.zip"
    run(checkout, "scripts/package_relay.py", "--source", "--output", rebuilt)
    assert source.read_bytes() == rebuilt.read_bytes()
    runtime = tmp_path / "runtime.zip"
    run(checkout, "scripts/package_relay.py", "--output", runtime)
    with ZipFile(runtime) as bundle:
        assert bundle.read("Relay/LICENSE") == (ROOT / "LICENSE").read_bytes()
        bundle.extractall(tmp_path / "runtime")
    demo = tmp_path / "runtime/Relay"
    assert (demo / "local_mcp/desk.html").read_bytes() == (
        ROOT / "local_mcp/desk.html"
    ).read_bytes()
    assert not (demo / "tests").exists()

    def cli(*args, stdin=None):
        return json.loads(run(demo, "local_mcp/pair.py", *args, stdin=stdin).stdout)

    assert cli("coord", "demo", "--output", "preview.html")["exported"] == "demo"
    assert (demo / "preview.html").is_file()
    assert not (demo / ".agent-space/workspace.sqlite3").exists()
    client = run(
        demo, "local_mcp/pair.py", "connect", "--task", "sample", "--agent", "viewer", "--smoke"
    )
    assert json.loads(client.stderr)["ok"] is True
    args = json.loads(client.stdout)["mcpServers"]["local_space"]["args"]
    assert str((demo / "local_mcp/pair.py").resolve()) in args

    task = {"task": "sample", "goal": "review", "context": "One machine", "next_step": "Verify"}
    cli("create", stdin=json.dumps(task).encode())
    init = cli(
        "serve",
        "--agent",
        "reader",
        "--task",
        "sample",
        stdin=b'{"jsonrpc":"2.0","id":1,"method":"initialize"}\n',
    )
    version = tomllib.loads((checkout / "pyproject.toml").read_text())["project"]["version"]
    assert (
        init["result"]["serverInfo"]["version"]
        == runpy.run_path(demo / "install.py")["VERSION"]
        == version
    )
    folder = ("folder", "--folder", tmp_path / "mail")
    assert cli(*folder, "--task", "sample")["status"] == "open"
    offer = cli(*folder, "--pending")["pending"][0]
    assert "One machine" in cli(*folder, "--read", offer)["brief"]
    cli(*folder, "--reply", offer, stdin=b"One local handoff verified.")
    assert cli(*folder, "--task", "sample")["status"] == "answered"
