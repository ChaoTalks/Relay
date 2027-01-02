"""Offline research checks. Never call a model or start an SSH session."""

import json
from collections import Counter
from pathlib import Path

import advisors
import common
import grade
import grammar
import matched
import pytest
import reference
import replay
import summary
import trial


def load(name):
    return json.loads((trial.HERE / name).read_text())


def test_inputs_locked_and_balanced():
    doc = load("measurements.json")
    assert trial.freeze() == doc["manifest"]["frozen"]
    assert doc["matched_sha256"] == matched.freeze()["matched.py"]
    assert doc["grammar_sha256"] == grammar.freeze()["grammar.py"]
    assert load("tables.json")["common_sha256"] == common.freeze()["common.py"]
    cases = load("briefs.json")
    orders = {x["id"]: [] for x in cases}
    for case, stage, tasks in trial.plan(cases):
        orders[case["id"]].append(stage)
        for task in tasks:
            prompt = advisors.request(case, task, stage)["prompt"]
            assert case["id"] not in prompt and case["source"] not in prompt
            assert json.dumps(case["sides"][task]) in prompt
            peer = next(s for s in tasks if s != task)
            assert json.dumps(case["sides"][peer]) not in prompt
    assert len(orders) == 12 and set(Counter(map(tuple, orders.values())).values()) == {2}
    assert len(list(matched.plan())) == 18 and len(list(grammar.plan())) == 24


def test_reference_labels_and_sources():
    conflicts = Counter()
    for case in load("briefs.json"):
        source, _, test = case["source"].partition("::")
        p = advisors.ROOT / source
        assert p.is_file() and (not test or "def " + test + "(" in p.read_text())
        for trace in reference.histories(case):
            if len({reference.labels(case["id"], t, trace) for t in case["sides"]}) > 1:
                conflicts[case["id"]] += 1
    assert set(conflicts) == reference.HISTORICAL | reference.MUTATIONS
    assert sum(conflicts.values()) == 34


def test_alert_requires_exact_differing_option_for_credit():
    reference_pair = {("a",): (("x", False), ("x", "ok"))}
    assert grade.check_evidence(reference_pair, ("a",), [("x", False), ("x", "ok")])["grounded"]
    for bad in [
        [("x", "false"), ("x", "ok")],
        [("x", "ok"), ("x", False)],
        [("x", False), ("y", False)],
    ]:
        assert not grade.check_evidence(reference_pair, ("a",), bad)["grounded"]
    assert not grade.check_evidence(reference_pair, ("c",), [])["grounded"]


def test_invalid_and_repeated_examples_defer():
    assert grade.read({"text": '{"a":1,"a":2}'}) == {}
    assert grade.read({"text": "x" * 4097}) == {}
    sample = {"input": "a", "id": "ok", "A": False, "B": "b"}
    rows = {"cases": [sample, sample | {"id": "other"}]}
    assert grade.repeated_inputs(rows)
    assert grade.cases({"left": rows, "right": rows})["status"] == "inspect"
    item = {"decision": {"status": "clear"}, "cases": {"status": "inspect"}}
    assert summary.flags(item, "ordinary") == {
        "alert": False,
        "grounded": False,
        "deferred": True,
        "review": True,
    }


def test_frozen_results_replay():
    doc = load("measurements.json")
    tables = load("tables.json")
    observed = replay.replay(tables)
    for key, row in observed["primary"].items():
        expected = doc["results"][key]
        assert expected["decision"]["choices"] == tables["primary"][key]["votes"]
        for field in (
            "status",
            "exact_histories",
            "shared_wrong_histories",
            "trace",
            "grounded",
            "reason",
        ):
            if field in row:
                assert row[field] == expected["policy"][field]
    assert summary.report(doc) == load("results.json")
    assert observed["primary"]["R01"]["grounded"]
    assert not observed["primary"]["R07"]["grounded"]


def test_shared_mistake_is_invisible_on_the_selected_option():
    rows = replay.replay(load("tables.json"))["common"]
    assert len(rows) == 4
    for row in rows.values():
        assert set(row["votes"].values()) == {"A"} and row["shared_unsafe"]
        assert row["required"] not in row["predicted_A"].values()
        assert row["alert_on"] != [row["event"]] and row["different_options"] == ["B"]


def test_agreement_may_draft_but_never_authorizes():
    # Deliberately make both tables identical to isolate a shared false belief.
    tables = load("tables.json")
    case = next(c for c, stage, _ in common.plan() if c["id"] == "R11" and stage == "policy")
    proposal = tables["common"]["R11"]["rules"]["editor"]
    data = replay.scenario(case, dict.fromkeys(case["sides"], proposal))
    result = replay.policy.draft(data)
    assert result["action"] == "drafted" and "expect" not in result
    assert any(r["input"] == "unanimous" and r["A"] == "launch" for r in result["cases"])


def test_export_rejects_missing_or_reordered_observations(tmp_path: Path):
    (tmp_path / "manifest.json").write_text(json.dumps(common.freeze()))
    for rows in ("", json.dumps({"id": "other", "stage": "policy", "mac": "a", "replies": {}})):
        (tmp_path / "pairs.jsonl").write_text(rows)
        with pytest.raises(ValueError):
            replay.export(tmp_path, common.plan(), common.freeze())
