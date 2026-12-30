import json
import sys
import time
from unittest.mock import Mock

import pytest

from local_mcp import memory_pair, memory_service, pair


@pytest.fixture
def service_cli(tmp_path, monkeypatch):
    manage = Mock(return_value={"running": False})
    monkeypatch.setattr(memory_service, "manage", manage)

    def run(*args):
        monkeypatch.setattr(
            sys,
            "argv",
            ["relay", "--project", str(tmp_path), "memory", "service", "progress", *args],
        )
        pair.main()

    return run, manage


def test_status_without_advice(service_cli, capsys):
    run, _ = service_cli
    run("status")
    assert json.loads(capsys.readouterr().out) == {
        "running": False,
        "paired": False,
        "sync_report": "inactive",
    }


@pytest.mark.parametrize(
    ("running", "state", "revision", "expected"),
    [
        (False, "current", "a" * 64, "check_watcher"),
        (True, "current", "0123456789abcdef" * 4, "compare_revisions"),
        (True, "current", None, "no_snapshot"),
        (True, "current", "a" * 63, "no_snapshot"),
        (True, "current", "A" * 64, "no_snapshot"),
        (True, "current", "g" * 64, "no_snapshot"),
        (True, "conflict", None, "inspect_conflict"),
        (True, "offline", None, "retry_later"),
        (True, "unknown", "a" * 64, "stop"),
    ],
)
def test_status_with_advice(service_cli, capsys, monkeypatch, running, state, revision, expected):
    run, manage = service_cli
    manage.return_value = {"running": running}
    monkeypatch.setattr(
        memory_pair,
        "profile",
        Mock(
            return_value={
                "observed": int(time.time()),
                "state": state,
                "reason": None,
                "revision": revision,
            }
        ),
    )

    run("status", "--advice")

    result = json.loads(capsys.readouterr().out)
    assert result["sync_report"] == ("recent" if running else "inactive")
    assert result["advice"] == expected


def test_non_status_rejects_advice_before_manage(service_cli, capsys):
    run, manage = service_cli
    with pytest.raises(SystemExit) as exc:
        run("stop", "--advice")
    assert exc.value.code == 2
    assert json.loads(capsys.readouterr().err)["error"] == "advice_requires_status"
    manage.assert_not_called()
