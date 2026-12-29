"""Offline, in-memory HTTP requests against a temporary local exchange. No listening socket."""

import argparse
import io
import json
import signal
import stat
from contextlib import closing, nullcontext
from types import SimpleNamespace

import pytest

from local_mcp import exchange
from local_mcp import http_bridge as bridge
from local_mcp.server import invoke
from local_mcp.store import Board, Problem

HOST = "127.0.0.1:49111"
HEADERS = {
    "Host": HOST,
    "Authorization": "Bearer test-only",
    "Content-Type": "application/json; charset=utf-8",
    "Accept": "application/json, text/event-stream",
}


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    root.mkdir(mode=0o700)
    with closing(Board(root, "codex")) as board:
        invoke(
            board,
            "work_create",
            {"task": "example", "goal": "核对", "context": "示例", "next_step": "复核"},
        )
    return root


def server(project, write=False):
    return SimpleNamespace(
        bridge=bridge.Bridge(project, "example", write, exchange),
        authority=HOST,
        bearer=HEADERS["Authorization"].encode(),
    )


def request(srv, msg, *, path="/mcp", method="POST", extra="", **headers):
    data = msg if isinstance(msg, bytes) else json.dumps(msg).encode()
    fields = {**HEADERS, "Content-Length": str(len(data)), **headers}
    wire = "".join(f"{k}: {v}\r\n" for k, v in fields.items() if v is not None)
    stream = io.BytesIO(f"{method} {path} HTTP/1.1\r\n{wire}{extra}\r\n".encode() + data)
    buf = bytearray()
    sock = SimpleNamespace(
        makefile=lambda *_: stream, sendall=buf.extend, settimeout=lambda _: None
    )
    bridge.Handler(sock, ("127.0.0.1", 12345), srv)
    head, _, payload = bytes(buf).partition(b"\r\n\r\n")
    assert b"Cache-Control: no-store" in head
    assert b"test-only" not in buf
    return int(head.split()[1]), json.loads(payload) if payload else None


def rpc(method, **params):
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}


def call(srv, tool, **args):
    code, body = request(srv, rpc("tools/call", name=tool, arguments=args))
    assert code == 200
    return body["result"]


def initialize(srv, version=bridge.VERSIONS[0]):
    msg = rpc(
        "initialize",
        protocolVersion=version,
        capabilities={},
        clientInfo={"name": "fixture", "version": "1"},
    )
    code, body = request(srv, msg)
    assert code == 200 and body["result"]["protocolVersion"] == version
    assert request(srv, rpc("tools/list"))[1]["error"]["code"] == -32002
    note = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert request(srv, note, **{"MCP-Protocol-Version": version}) == (202, None)


@pytest.mark.parametrize("version", bridge.VERSIONS)
def test_read_only_lifecycle(project, version):
    srv = server(project)
    initialize(srv, version)
    assert request(srv, rpc("ping"))[1]["result"] == {}
    listing = request(srv, rpc("tools/list"))[1]["result"]
    assert [t["name"] for t in listing["tools"]] == ["relay_read"]
    result = call(srv, "relay_read")
    packet = json.loads(result["content"][0]["text"])
    assert packet == result["structuredContent"]
    assert set(packet) == {"id", "version", "brief", "status"}
    assert packet["status"] == "open" and "示例" in packet["brief"]
    assert call(srv, "relay_read", task="other")["isError"]
    for name in ("relay_reply", "work_read"):
        assert request(srv, rpc("tools/call", name=name))[1]["error"]["code"] == -32602
    mismatch = next(v for v in bridge.VERSIONS if v != version)
    assert request(srv, rpc("ping"), **{"MCP-Protocol-Version": mismatch})[0] == 400


def test_reply_scope_replay_and_revocation(project):
    srv = server(project, True)
    initialize(srv)
    listing = request(srv, rpc("tools/list"))[1]["result"]
    assert [t["name"] for t in listing["tools"]] == ["relay_read", "relay_reply"]
    xid = call(srv, "relay_read")["structuredContent"]["id"]
    for bad in ("", " ", None, 1, "密钥=示例", "\ud800", "a" * 1801):
        assert call(srv, "relay_reply", id=xid, answer=bad)["isError"]
    assert call(srv, "relay_reply", id="f" * 32, answer="ok")["isError"]
    assert call(srv, "relay_reply", id=xid, answer="ok", task="other")["isError"]
    args = {"id": xid, "answer": "复" * 1800}
    first = call(srv, "relay_reply", **args)["structuredContent"]
    assert set(first) == {"task", "created"} and first["created"]
    assert call(srv, "relay_reply", **args)["structuredContent"] == {**first, "created": False}
    assert call(srv, "relay_reply", id=xid, answer="other")["isError"]
    assert call(srv, "relay_read")["structuredContent"]["status"] == "answered"
    exchange.revoke(project, "example")
    assert call(srv, "relay_read")["isError"]
    assert exchange.issue(project, "example")["id"] != xid
    assert call(srv, "relay_read")["isError"]
    assert call(srv, "relay_reply", **args)["isError"]


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"Host": "localhost"}, 403),
        ({"Origin": "null"}, 403),
        ({"Origin": "https://example.invalid"}, 403),
        ({"extra": f"Host: {HOST}\r\n"}, 403),
        ({"Authorization": None}, 401),
        ({"Authorization": "Bearer wrong"}, 401),
        ({"extra": "Authorization: Bearer second\r\n"}, 401),
        ({"path": "/mcp?token=forbidden"}, 404),
        ({"method": "GET"}, 405),
        ({"Content-Type": "text/plain"}, 415),
        ({"Accept": "application/json"}, 406),
        ({"Content-Length": None}, 400),
        ({"Content-Length": "40000"}, 413),
        ({"extra": "Content-Length: 99\r\n"}, 400),
        ({"Transfer-Encoding": "chunked"}, 400),
        ({"MCP-Protocol-Version": "0"}, 400),
    ],
)
def test_transport_rejections(project, kwargs, expected):
    assert request(server(project), rpc("ping"), **kwargs) == (expected, None)


def test_noncanonical_messages_fail_closed(project):
    srv = server(project)
    for msg in (b"{", b'{"id":1,"id":1}', b"\xff", b'{"id":NaN}'):
        code, body = request(srv, msg)
        assert code == 400 and body["error"]["code"] == -32700
    for msg in ([rpc("ping")], {**rpc("ping"), "id": True}, {"method": "initialize"}):
        assert request(srv, msg)[0] == 400
    assert request(srv, rpc("ping"), Origin="http://" + HOST)[0] == 200


def test_credential_exclusive_and_replacement_safe(project, tmp_path):
    path = tmp_path / "token"
    path.write_text("existing")
    with pytest.raises(FileExistsError), bridge.credential(project, path):
        pytest.fail()
    link = tmp_path / "link"
    link.symlink_to(path)
    with pytest.raises(OSError), bridge.credential(project, link):
        pytest.fail()
    assert path.read_text() == "existing"
    with pytest.raises(Problem), bridge.credential(project, project / "token"):
        pytest.fail()
    public = tmp_path / "public"
    public.mkdir()
    public.chmod(0o755)
    with pytest.raises(Problem), bridge.credential(project, public / "token"):
        pytest.fail()
    private = tmp_path / "private"
    with bridge.credential(project, private):
        private.rename(tmp_path / "moved")
        private.write_text("replacement")
    assert private.read_text() == "replacement" and not (tmp_path / "moved").read_bytes()


def test_launch_and_cleanup(project, tmp_path, monkeypatch, capsys):
    parser = argparse.ArgumentParser()
    bridge.add_parser(parser.add_subparsers())
    path = tmp_path / "token"
    opts = parser.parse_args(["bridge", "--task", "example", "--token-file", str(path)])
    assert not opts.allow_reply
    original = signal.getsignal(signal.SIGTERM)

    def serve():
        token = path.read_text().strip()
        assert len(token) >= 40 and stat.S_IMODE(path.stat().st_mode) == 0o600
        assert fake.bearer == ("Bearer " + token).encode()
        signal.getsignal(signal.SIGTERM)(None, None)

    fake = SimpleNamespace(server_port=49111, serve_forever=serve)

    def create(address, handler):
        assert address == ("127.0.0.1", 0) and handler == bridge.Handler
        return nullcontext(fake)

    monkeypatch.setattr(bridge, "LoopbackServer", create)
    bridge.run(project, opts)
    assert not path.exists() and signal.getsignal(signal.SIGTERM) == original
    assert capsys.readouterr() == ("http://" + HOST + "/mcp\n", "")


def test_busy_window_and_invalidated_inputs(project, monkeypatch):
    srv = server(project)
    initialize(srv)
    srv.bridge.calls = 60
    msg = rpc("tools/call", name="relay_read")
    assert request(srv, msg) == (429, None)
    srv.bridge.window -= 61
    assert call(srv, "relay_read")["structuredContent"]["version"] == 1
    with closing(Board(project, "codex")) as board:
        invoke(board, "work_claim", {"task": "example", "version": 1})

    def must_not_issue(*args):
        pytest.fail("A bridge cannot refresh its own grant")

    monkeypatch.setattr(exchange, "issue", must_not_issue)
    result = call(srv, "relay_read")
    assert result["isError"] and "示例" not in str(result)


def test_failed_bind_cleans_credential(project, tmp_path, monkeypatch):
    path = tmp_path / "token"

    def fail(*args):
        assert path.is_file()
        raise OSError()

    monkeypatch.setattr(bridge, "LoopbackServer", fail)
    with pytest.raises(Problem, match="bridge_bind_or_token_file_failed"):
        bridge.run(project, SimpleNamespace(token_file=path))
    assert not path.exists()
