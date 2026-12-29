"""Offline checks for bounded waiting between dependent Relay deliveries."""

import json
import subprocess
import sys
from itertools import product
from pathlib import Path

import pytest

from local_mcp import planner
from local_mcp.store import SPACE

BASE = {
    "slack_ms": 30,
    "serial_ms": 25,
    "merged_ms": 10,
    "age_ms": 0,
    "window_ms": 8,
    "ready": 1,
    "limit": 4,
}


def test_new_arrivals_do_not_restart_the_oldest_wait():
    for age, ready, expected in ((0, 1, 8), (3, 2, 5), (7, 3, 1), (8, 3, 0), (12, 3, 0)):
        result = planner.batch_window(**{**BASE, "age_ms": age, "ready": ready})
        assert result["delay_ms"] == expected
        assert result["deadline_cap_ms"] == 20
        assert result["saving_cap_ms"] == 14


def test_empty_full_and_overfull_batches_do_not_wait():
    for ready in (0, 4, 5):
        result = planner.batch_window(**{**BASE, "ready": ready})
        assert result["delay_ms"] == 0
        assert result["deadline_cap_ms"] == 20 and result["saving_cap_ms"] == 14


def test_caps_and_delay_match_feasible_integer_start_times():
    # Deadline ties are valid. A tie with serial delivery does not save time.
    for slack, serial, merged, age, window in product(range(4), repeat=5):
        result = planner.batch_window(
            slack_ms=slack,
            serial_ms=serial,
            merged_ms=merged,
            age_ms=age,
            window_ms=window,
            ready=1,
            limit=2,
        )
        deadline = {t for t in range(slack + 1) if merged + t <= slack}
        saving = {t for t in range(serial + 1) if merged + t < serial}
        starts = deadline & saving & set(range(age, window + 1))
        for field, expected in (
            ("deadline_cap_ms", max(deadline, default=None)),
            ("saving_cap_ms", max(saving, default=None)),
            ("delay_ms", max(starts, default=age) - age),
        ):
            assert type(result[field]) is type(expected) and result[field] == expected


def test_one_millisecond_margin_survives_large_integer_inputs():
    t = 2**60
    result = planner.batch_window(**{**BASE, "slack_ms": t + 1, "serial_ms": t + 2, "merged_ms": t})
    assert result["deadline_cap_ms"] == result["saving_cap_ms"] == result["delay_ms"] == 1


def test_invalid_measurements_are_not_free():
    for field in BASE:
        with pytest.raises(TypeError):
            planner.batch_window(**{k: v for k, v in BASE.items() if k != field})
    with pytest.raises(TypeError):
        planner.batch_window(*BASE.values())
    for field, invalid in product(BASE, (False, True, -1, 1.0, None, "2")):
        with pytest.raises(ValueError):
            planner.batch_window(**{**BASE, field: invalid})
    with pytest.raises(ValueError):
        planner.batch_window(**{**BASE, "limit": 0})


@pytest.mark.parametrize("age,limit", [(3, 4), (-1, 4), (3, 0)])
def test_window_cli_is_read_only_even_on_invalid_input(tmp_path, age, limit):
    entry = Path(planner.__file__).with_name("pair.py")
    fields = {**BASE, "age_ms": age, "limit": limit}
    flags = [f"--{k.replace('_', '-')}={v}" for k, v in fields.items()]
    result = subprocess.run(
        [sys.executable, "-IB", str(entry), "queue", "window", *flags],
        cwd=tmp_path,
        env={"PATH": str(tmp_path)},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
        timeout=5,
    )
    assert not (tmp_path / SPACE).exists()
    if age < 0 or limit == 0:
        assert result.returncode == 2 and not result.stdout
        assert json.loads(result.stderr)["error"] == "invalid_window_limits"
    else:
        assert result.returncode == 0 and not result.stderr
        report = json.loads(result.stdout)
        assert report["deadline_cap_ms"] == 20
        assert report["saving_cap_ms"] == 14
        assert report["delay_ms"] == 5
