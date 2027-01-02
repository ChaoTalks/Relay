"""The normal Relay test suite can exercise the replay adapters without Java."""

import json
from itertools import product

import pytest

from formal import replay
from scripts import check_tla, package_relay


def test_source_only_and_current_models():
    sources = set(package_relay.SOURCE_FILES)
    runtime = set(package_relay.FILES)
    assert {"scripts/check_tla.py", "formal/results.json", "formal/replay.py"} <= sources
    assert not any(p.startswith("formal/") or p == "scripts/check_tla.py" for p in runtime)
    report = json.loads((check_tla.ROOT / "formal/results.json").read_text())
    assert report.keys() == check_tla.CONTROLS.keys() == replay.CHECKS.keys()
    for name, controls in check_tla.CONTROLS.items():
        assert {f"formal/{name}.{ext}" for ext in ("cfg", "tla")} <= sources
        result = report[name]
        assert result["model_sha256"] == check_tla.model_digest(name), "Rerun scripts/check_tla.py"
        assert result["generated"] >= result["distinct"] > 1
        assert result["controls"].keys() == controls.keys()
        for fault, expected in controls.items():
            assert result["controls"][fault]["invariant"] == expected
            assert result["controls"][fault]["steps"]


def test_wrong_jar_rejected_before_java(tmp_path, monkeypatch):
    path = tmp_path / "other.jar"
    path.write_bytes(b"untrusted")
    monkeypatch.setattr(check_tla, "check", lambda *args: pytest.fail("started TLC"))
    with pytest.raises(ValueError, match="v1.8.0"):
        check_tla.run(path)


def test_temporal_revisit_does_not_hide_incomplete_dump():
    dump = "State 1:\n/\\ x = 1\n\nState 2:\n/\\ x = 1\n"
    assert check_tla.states(dump, 1) == [{"x": "1"}]
    for bad in ("", dump, "State 1:\ntruncated"):
        with pytest.raises(ValueError):
            check_tla.states(bad, 2)


def test_mutant_requires_expected_invariant_and_real_trace():
    log = "Error: Invariant BothDelivered is violated.\nState 2: <Collect line 1, col 3>"
    assert check_tla.counterexample(12, log, "BothDelivered")["steps"] == ["Collect"]
    for code, text in [(0, log), (12, log.splitlines()[0]), (12, log.replace("Both", "One"))]:
        with pytest.raises(ValueError):
            check_tla.counterexample(code, text, "BothDelivered")


def test_dispatch_receipt_replay():
    replay.dispatch_check(
        [
            {"phase": '"uncertain"', "reply": "1", "view": '"checked"'},
            {"phase": '"uncertain"', "reply": "2", "view": '"review"'},
        ]
    )


def test_sync_replay_detects_lost_branch():
    rows = [
        {
            "sent": "{1, 2, 3}",
            "copies": "<<1, 0, 0, 0, 0, 0>>",
            "tips": "<<{2}, {1, 3}>>",
            "current": "<<2, 3>>",
        },
        {
            "sent": "{1, 2, 3, 5}",
            "copies": "<<2, 2, 2, 0, 2, 0>>",
            "tips": "<<{5}, {5}>>",
            "current": "<<5, 5>>",
        },
        {
            "sent": "{1, 2, 3, 4, 6}",
            "copies": "<<2, 2, 2, 2, 0, 2>>",
            "tips": "<<{6}, {6}>>",
            "current": "<<6, 6>>",
        },
    ]
    replay.sync_check(rows)
    rows[0]["tips"] = "<<{2}, {1}>>"
    with pytest.raises(ValueError, match="mismatch"):
        replay.sync_check(rows)


def test_council_replay_detects_partial_success():
    rows = [
        {
            "replies": f'<<"{a}", "{b}">>',
            "delivery": '"delivered"' if a == b == "ok" else '"inspect"',
            "joint": '"idle"',
        }
        for a, b in product(replay.KINDS, repeat=2)
    ]
    rows.extend([dict(rows[0], joint=json.dumps(x)) for x in ["passed", "failed", "superseded"]])
    assert replay.council_check(rows) == {"receipt_pairs": 36, "delivered": 1}
    rows[1]["delivery"] = '"delivered"'
    with pytest.raises(ValueError, match="mismatch"):
        replay.council_check(rows)
