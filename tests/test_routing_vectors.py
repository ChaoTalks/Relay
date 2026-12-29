"""Additional data cases retained from the paired Relay test-authoring trial."""

import pytest

from local_mcp import planner


@pytest.mark.parametrize(
    "sent,replayed,reused,expected",
    [
        (False, None, None, "local"),
        (True, False, 0, "unknown"),
        (True, 0, True, "unknown"),
        (True, 2, 1, "unknown"),
    ],
)
def test_sparse_and_mistyped_receipt_flags(sent, replayed, reused, expected):
    assert planner.receipt_kind(sent, replayed, reused) == expected


@pytest.mark.parametrize(
    "total,load,generate,expected",
    [
        (0, 0, 0, 0),
        (100, 100, 0, 0),
        (100, 0, 100, 0),
        (100, 0, 0, 100),
        (None, None, None, None),
        (50, 60, 10, None),
    ],
)
def test_zero_cost_stages_and_inconsistent_telemetry(total, load, generate, expected):
    value = planner.residual_ms(total, load, generate)
    assert type(value) is type(expected) and value == expected


def test_review_order_starts_with_first_eligible_occurrence():
    items = [
        {"status": "pending", "route": "codex", "review": "A"},
        {"status": "review", "route": "other", "review": "A"},
        {"status": "review", "route": "codex", "review": "B"},
        {"status": "review", "route": "codex", "review": "A"},
        {"status": "review", "route": "codex", "review": "B"},
    ]
    assert planner.pending_reviews(items) == ["B", "A"]


@pytest.mark.parametrize(
    "items",
    [
        [],
        [{"status": "review", "route": "codex", "review": " \t\n"}],
        [
            {"status": None, "route": "codex", "review": "A"},
            {"status": "review", "route": None, "review": "B"},
        ],
        [
            {"status": "Review", "route": "codex", "review": "A"},
            {"status": "review", "route": "Codex", "review": "B"},
        ],
    ],
)
def test_empty_or_mislabelled_reviews(items):
    assert planner.pending_reviews(items) == []
