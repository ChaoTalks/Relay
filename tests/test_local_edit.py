"""Exercise the loopback editing example with no network, API key or model."""

import io
import json
import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from examples import local_edit as agent


def patch(*edits):
    return json.dumps({"edits": [{"file": f, "old": a, "new": b} for f, a, b in edits]})


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "src/lib.py").write_bytes(b"x = 1\r\n")
    (tmp_path / "src/lib.py").chmod(0o750)
    (tmp_path / "api.json").write_text('{"x":"integer"}')
    args = SimpleNamespace(port=8080, model="local", file=["src/lib.py", "api.json"], key_file=None)
    return args


@pytest.fixture
def transport(monkeypatch):
    connection = Mock()
    monkeypatch.setattr(agent, "HTTPConnection", connection)
    return connection


def response(raw):
    choice = {"finish_reason": "stop", "message": {"content": raw}}
    result = Mock(status=200)
    result.read.return_value = json.dumps({"choices": [choice]}).encode()
    return result


def test_loopback_protocol_and_retry(project, tmp_path, transport, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://invalid.example")
    key = tmp_path / "token"
    key.write_text("private-test-value\n")
    key.chmod(0o600)
    project.key_file = key
    client = transport.return_value
    client.getresponse.side_effect = [
        response(patch(("src/lib.py", "missing", "y"))),
        response(patch(("src/lib.py", "x = 1", "x = 2"), ("api.json", "integer", "number"))),
    ]
    assert agent.edit(project, "继续".encode()) == {"edited": 2, "attempts": 2}
    assert transport.call_count == 2 and client.close.call_count == 2
    assert all(
        c.args == ("127.0.0.1", 8080) and 0 < c.kwargs["timeout"] <= 120
        for c in transport.call_args_list
    )
    method, route, raw, headers = client.request.call_args.args
    assert method == "POST" and route == "/v1/chat/completions"
    assert headers["Authorization"] == "Bearer private-test-value"
    assert b"private-test-value" not in raw
    body = json.loads(raw)
    assert "继续" in body["messages"][0]["content"] and "Retry" in body["messages"][0]["content"]
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["temperature"] == 0 and body["model"] == "local"
    assert body["structured_outputs"]["json"]["additionalProperties"] is False
    assert (tmp_path / "src/lib.py").read_bytes() == b"x = 2\r\n"
    assert (tmp_path / "src/lib.py").stat().st_mode & 0o777 == 0o750
    assert json.loads((tmp_path / "api.json").read_bytes()) == {"x": "number"}


@pytest.mark.parametrize(
    "bad",
    [
        ("other.py", "x", "y"),
        ("src/lib.py", "x", "def"),
        ("src/lib.py", "x =", "z ="),
        ("src/lib.py", " ", "xxx"),
        ("api.json", "integer", 'x"'),
        ("api.json", "integer", "\0"),
    ],
)
def test_all_edits_checked_before_any_write(project, bad, tmp_path, transport):
    transport.return_value.getresponse.return_value = response(patch(("src/lib.py", "x", "y"), bad))
    with pytest.raises(agent.Refused, match="invalid_edits"):
        agent.edit(project, b"continue")
    assert (tmp_path / "src/lib.py").read_bytes() == b"x = 1\r\n"
    assert (tmp_path / "api.json").read_text() == '{"x":"integer"}'


@pytest.mark.parametrize(
    "name",
    [
        "../x",
        "./api.json",
        "/etc/hosts",
        ".git/config",
        "src/../api.json",
        "token.key",
        "src/lib.py",
        "src/alias.json",
        "shared.json",
        "linked/lib.py",
        "bad.txt",
    ],
)
def test_no_request_with_unsafe_input(project, name, tmp_path, transport):
    (tmp_path / "linked").symlink_to("src", target_is_directory=True)
    (tmp_path / "src/alias.json").symlink_to("../api.json")
    os.link(tmp_path / "api.json", tmp_path / "shared.json")
    (tmp_path / "bad.txt").write_bytes(b"binary\0")
    project.file = ["src/lib.py", name]
    with pytest.raises((agent.Refused, OSError)):
        agent.edit(project, b"continue")
    transport.assert_not_called()


def test_drift_blocks_all_writes(project, tmp_path, transport):
    def change():
        (tmp_path / "api.json").write_text("{}")
        return response(patch(("src/lib.py", "x", "y")))

    transport.return_value.getresponse.side_effect = change
    with pytest.raises(agent.Refused, match="source_changed"):
        agent.edit(project, b"continue")
    assert (tmp_path / "src/lib.py").read_bytes() == b"x = 1\r\n"
    assert (tmp_path / "api.json").read_text() == "{}"


def test_private_key_cannot_be_input(project, tmp_path, transport):
    project.key_file = tmp_path / "api.json"
    project.key_file.chmod(0o644)
    with pytest.raises(agent.Refused, match="private_key_required"):
        agent.edit(project, b"continue")
    project.key_file.chmod(0o600)
    with pytest.raises(agent.Refused, match="invalid_key"):
        agent.edit(project, b"continue")
    transport.assert_not_called()


def test_no_redirect_or_server_text_on_stderr(project, monkeypatch, transport, capsys):
    transport.return_value.getresponse.return_value = Mock(status=307, reason="private")
    monkeypatch.setattr(agent.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(b"private")))
    monkeypatch.setattr(
        agent.sys,
        "argv",
        ["local_edit.py", "--file", "api.json", "--model", "local", "--port", "8080"],
    )
    with pytest.raises(SystemExit) as exc:
        agent.main()
    assert str(exc.value) == "request_rejected" and transport.call_count == 1
    assert capsys.readouterr() == ("", "")


def test_timeout_cannot_apply_an_overdue_result(project, transport, monkeypatch, tmp_path):
    clock = iter([0, 1, 121])
    monkeypatch.setattr(agent, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    transport.return_value.getresponse.return_value = response(patch(("src/lib.py", "x", "y")))
    with pytest.raises(agent.Refused, match="timeout"):
        agent.edit(project, b"continue")
    assert (tmp_path / "src/lib.py").read_bytes() == b"x = 1\r\n"


def test_disjoint_edits_apply_to_original_positions():
    result = agent.replacements(patch(("f", "one", "two"), ("f", "two", "three")), {"f": "one two"})
    assert result == {"f": "two three"}


@pytest.mark.parametrize(
    "bad",
    [
        '{"edits":[],"edits":[{"file":"f","old":"x","new":"y"}]}',
        '{"edits":[{"file":"f","old":"x","new":"y","extra":1}]}',
        '{"edits":[{"file":"f","old":"x","new":true}]}',
    ],
)
def test_invalid_edit_schema(bad):
    with pytest.raises(ValueError):
        agent.replacements(bad, {"f": "x"})


@pytest.mark.parametrize(
    ("stage", "result"),
    [
        ("propose", {"assumption": "Stable", "owner": "peer", "plan": "Keep original input"}),
        ("review", {"assumption": "Unclear", "accept": False}),
        ("decision", {"assumption": "Preserve text", "choice": "B"}),
        (
            "cases",
            {
                "cases": [
                    {"id": "keep", "input": "line", "A": "line", "B": "line"},
                    {"id": "blank", "input": " ", "A": "", "B": False},
                ]
            },
        ),
    ],
)
def test_consult_is_one_read_only_call(project, stage, result, transport, monkeypatch, capsys):
    task = {"task": "client", "peer": "peer", "stage": stage}
    prompt = b"Compare.\n" + json.dumps(task).encode() + b"\n"
    argv = ["local_edit.py", "--port", "8080", "--model", "local", "--consult"]
    if stage == "review":
        argv += ["--file", "api.json"]
    monkeypatch.setattr(agent.sys, "argv", argv)
    monkeypatch.setattr(agent.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(prompt)))
    monkeypatch.setattr(agent, "save", lambda *_: pytest.fail("unexpected write"))
    client = transport.return_value
    client.getresponse.return_value = response(json.dumps(result))
    agent.main()
    assert json.loads(capsys.readouterr().out) == result
    client.request.assert_called_once()
    body = json.loads(client.request.call_args.args[2])
    schema = body["structured_outputs"]["json"]
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == result.keys() == schema["properties"].keys()
    text = body["messages"][0]["content"]
    assert text.startswith(prompt.decode()) and agent.GUIDE not in text
    assert ('{"x":"integer"}' in text) == (stage == "review")
    if stage == "propose":
        assert schema["properties"]["owner"]["enum"] == ["client", "peer", "inspect"]


def test_consult_rejects_edits_without_retry(project, transport, tmp_path):
    project.consult = True
    transport.return_value.getresponse.return_value = response(patch(("src/lib.py", "x", "y")))
    with pytest.raises(agent.Refused, match="invalid_opinion"):
        agent.edit(project, b'{"stage":"review","task":"mac","peer":"spark"}')
    assert transport.call_count == 1
    assert (tmp_path / "src/lib.py").read_bytes() == b"x = 1\r\n"


def test_consult_requires_local_opt_in(project, transport):
    project.file = []
    with pytest.raises(agent.Refused, match="invalid_input"):
        agent.edit(project, b'{"stage":"review","task":"mac","peer":"spark"}')
    transport.assert_not_called()


POLICY = {
    "stage": "policy",
    "task": "client",
    "peer": "peer",
    "events": ["pay", "expire"],
    "depth": 3,
}
OPINION = {
    "choice": "B",
    "assumption": "Payment can arrive after expiry",
    "A": [{"result": "pending", "next": [1, 0]}, {"result": "paid", "next": [1, 1]}],
    "B": [{"result": False, "next": [0, 0]}],
}


def test_policy_is_read_only_and_uses_event_width(project, transport, monkeypatch):
    project.consult = True
    monkeypatch.setattr(agent, "save", lambda *_: pytest.fail("unexpected write"))
    client = transport.return_value
    client.getresponse.return_value = response(json.dumps(OPINION))
    assert agent.edit(project, json.dumps(POLICY).encode()) == OPINION
    client.request.assert_called_once()
    schema = json.loads(client.request.call_args.args[2])["structured_outputs"]["json"]
    assert set(schema["required"]) == OPINION.keys()
    assert schema["properties"]["choice"]["enum"] == ["A", "B", "inspect"]
    for key in ("A", "B"):
        table = schema["properties"][key]
        assert (table["minItems"], table["maxItems"]) == (1, 6)
        state = table["items"]
        assert state["additionalProperties"] is False
        targets = state["properties"]["next"]
        assert targets["minItems"] == targets["maxItems"] == len(POLICY["events"])


@pytest.mark.parametrize(
    "bad",
    [
        {"depth": True},
        {"depth": 0},
        {"depth": 6},
        {"events": []},
        {"events": ["a", "a"]},
        {"events": ["a", "b", "c", "d", "e"]},
        {"events": ["bad label"]},
        {"events": [1]},
    ],
)
def test_policy_invalid_bounds_never_request(project, transport, bad):
    project.consult = True
    with pytest.raises(agent.Refused, match="invalid_input"):
        agent.edit(project, json.dumps(POLICY | bad).encode())
    transport.assert_not_called()


@pytest.mark.parametrize(
    "bad",
    [
        [],
        OPINION["B"] * 7,
        [{"result": "paid", "next": [0]}],
        [{"result": "paid", "next": [0, 1]}],
        [{"result": "paid", "next": [0, False]}],
        [{"result": "paid", "next": [0, -1]}],
        [{"result": "paid", "next": [0, 0], "edits": []}],
        [{"result": True, "next": [0, 0]}],
        [{"result": "unsafe path", "next": [0, 0]}],
        [{"result": "x" * 33, "next": [0, 0]}],
    ],
)
def test_policy_invalid_reply_rejected_without_retry(project, transport, bad):
    project.consult = True
    transport.return_value.getresponse.return_value = response(json.dumps(OPINION | {"B": bad}))
    with pytest.raises(agent.Refused, match="invalid_opinion"):
        agent.edit(project, json.dumps(POLICY).encode())
    assert transport.call_count == 1
