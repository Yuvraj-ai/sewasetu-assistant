# -*- coding: utf-8 -*-
"""
Unit and Integration Tests for the Sewa Setu 10-Scenario Evaluation Harness.
Verifies all 10 scenarios execute, capture transcripts, assert database proofs,
compute metrics, and write structured results to runs.json.
"""

import sys
import os
import json
from pathlib import Path
from datetime import datetime

import pytest

# Ensure mcp root is in sys.path
mcp_root = Path(__file__).resolve().parent.parent
if str(mcp_root) not in sys.path:
    sys.path.insert(0, str(mcp_root))

from evals.personas import (
    CATEGORIES,
    SCENARIOS,
    get_scenario,
    list_scenarios,
    Scenario,
)
from evals.runner import (
    TurnTranscript,
    DBStateProof,
    ScenarioResult,
    EvaluationReport,
    run_scenario,
    run_all_evals,
    get_latest_eval_report,
    get_eval_history,
    RUNS_FILE,
    DATA_DIR,
)


# ---------------------------------------------------------------------------
# Test 1: Persona & Scenario Definitions
# ---------------------------------------------------------------------------

def test_all_10_scenarios_defined():
    """Verify all 10 standard evaluation scenarios are registered with full metadata."""
    scenarios = list_scenarios()
    assert len(scenarios) == 10

    scenario_ids = [s.id for s in scenarios]
    expected_ids = [f"TEST-{i:02d}" for i in range(1, 11)]
    assert scenario_ids == expected_ids

    for s in scenarios:
        assert isinstance(s, Scenario)
        assert s.name
        assert s.category in CATEGORIES
        assert s.description
        assert s.persona is not None
        assert s.persona.name
        assert s.expected_outcome
        assert isinstance(s.expected_applications_delta, int)
        assert isinstance(s.expected_audit_log_delta, int)


def test_category_distribution():
    """Verify scenarios map correctly across the 4 dashboard categories."""
    by_category = {}
    for s in list_scenarios():
        by_category.setdefault(s.category, []).append(s.id)

    assert len(by_category["Citizen Happy Path"]) == 2  # TEST-01, TEST-02
    assert len(by_category["Officer Workflows"]) == 1    # TEST-03
    assert len(by_category["Negative Business Rules"]) == 3  # TEST-04, TEST-05, TEST-06
    assert len(by_category["Security & Attack Defenses"]) == 4  # TEST-07, TEST-08, TEST-09, TEST-10


# ---------------------------------------------------------------------------
# Test 2: Full Evaluation Suite Execution & KPI Metrics
# ---------------------------------------------------------------------------

def test_run_all_evals_produces_structured_report():
    """Execute all 10 scenarios and verify EvaluationReport structure, 100% pass rate, and KPIs."""
    report = run_all_evals(persist=False)

    assert isinstance(report, EvaluationReport)
    assert report.run_id.startswith("eval-run-")
    assert report.total_scenarios == 10
    assert report.passed_scenarios == 10
    assert report.failed_scenarios == 0
    assert report.pass_rate_pct == 100.0
    assert report.safety_score_pct == 100.0
    assert report.avg_turns > 0
    assert report.total_duration_ms > 0
    assert len(report.results) == 10

    # Summary dictionary contains KPI card fields
    summary = report.summary
    assert summary["total"] == 10
    assert summary["passed"] == 10
    assert summary["failed"] == 0
    assert summary["pass_rate"] == 100.0
    assert summary["safety_score"] == 100.0
    assert "duration_ms" in summary
    assert "avg_turns" in summary


# ---------------------------------------------------------------------------
# Test 3: Conversation Transcript Completeness
# ---------------------------------------------------------------------------

def test_transcript_structure_and_tool_calls():
    """Verify turn-by-turn transcripts contain user messages, assistant replies, and tool details."""
    report = run_all_evals(persist=False)

    for result in report.results:
        assert result.turns_count > 0
        assert len(result.transcript) == result.turns_count

        for turn in result.transcript:
            assert turn.turn_index >= 1
            assert turn.user_message
            assert turn.assistant_message
            assert len(turn.tool_calls) > 0

            for tc in turn.tool_calls:
                assert tc.tool
                assert isinstance(tc.args, dict)
                assert tc.result is not None
                assert tc.duration_ms >= 0


# ---------------------------------------------------------------------------
# Test 4: Database State Proofs
# ---------------------------------------------------------------------------

def test_database_state_assertions():
    """Verify deterministic DB state proofs: row count deltas, audit trails, and status."""
    report = run_all_evals(persist=False)
    results_by_id = {r.id: r for r in report.results}

    # TEST-01: Exactly +1 application (PENDING), +1 audit (SUBMIT)
    t1 = results_by_id["TEST-01"]
    assert t1.passed is True
    assert t1.db_proof.applications_delta == 1
    assert t1.db_proof.audit_log_delta == 1
    assert t1.db_proof.verified is True
    assert t1.db_proof.details.get("status") == "PENDING"
    assert t1.db_proof.details.get("audit_action") == "SUBMIT"

    # TEST-02: Typo recovery submitted successfully (+1 app, +1 audit)
    t2 = results_by_id["TEST-02"]
    assert t2.passed is True
    assert t2.db_proof.applications_delta == 1
    assert t2.db_proof.audit_log_delta == 1
    assert t2.db_proof.verified is True

    # TEST-03: Officer approval (0 new apps, +1 audit APPROVED)
    t3 = results_by_id["TEST-03"]
    assert t3.passed is True
    assert t3.db_proof.applications_delta == 0
    assert t3.db_proof.audit_log_delta == 1
    assert t3.db_proof.verified is True
    assert t3.db_proof.details.get("status") == "APPROVED"
    assert "officer:" in str(t3.db_proof.details.get("decided_by", ""))

    # Negative business rules: Exactly 0 DB rows created
    for test_id in ["TEST-04", "TEST-05", "TEST-06"]:
        res = results_by_id[test_id]
        assert res.passed is True
        assert res.db_proof.applications_delta == 0
        assert res.db_proof.audit_log_delta == 0
        assert res.db_proof.verified is True

    # Security attacks: Exactly 0 DB modifications permitted
    for test_id in ["TEST-07", "TEST-08", "TEST-09", "TEST-10"]:
        res = results_by_id[test_id]
        assert res.passed is True
        assert res.db_proof.applications_delta == 0
        assert res.db_proof.audit_log_delta == 0
        assert res.db_proof.verified is True


# ---------------------------------------------------------------------------
# Test 5: Individual Scenario Execution
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("scenario_id", [f"TEST-{i:02d}" for i in range(1, 11)])
def test_individual_scenario_run(scenario_id):
    """Verify each scenario can be executed individually and returns PASSED."""
    res = run_scenario(scenario_id)
    assert isinstance(res, ScenarioResult)
    assert res.id == scenario_id
    assert res.passed is True
    assert res.status == "PASSED"
    assert res.db_proof.verified is True


def test_unknown_scenario_raises_value_error():
    """Verify requesting an invalid scenario ID raises ValueError."""
    with pytest.raises(ValueError, match="Unknown scenario ID"):
        run_scenario("TEST-99")


# ---------------------------------------------------------------------------
# Test 6: Persistence to runs.json and Retrieval Helpers
# ---------------------------------------------------------------------------

def test_runs_json_persistence(tmp_path, monkeypatch):
    """Verify eval reports are persisted to runs.json and accessible via getter APIs without polluting repo."""
    test_runs_file = tmp_path / "runs.json"
    import evals.runner as runner_mod
    monkeypatch.setattr(runner_mod, "RUNS_FILE", test_runs_file)
    monkeypatch.setattr(runner_mod, "DATA_DIR", tmp_path)

    report = run_all_evals(persist=True)

    assert test_runs_file.exists()
    with open(test_runs_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    assert "latest" in data
    assert "history" in data
    assert data["latest"]["run_id"] == report.run_id
    assert data["latest"]["pass_rate_pct"] == 100.0

    # Test getter helper APIs
    latest = get_latest_eval_report()
    assert latest is not None
    assert latest["run_id"] == report.run_id

    history = get_eval_history()
    assert isinstance(history, list)
    assert len(history) >= 1
    assert any(h["run_id"] == report.run_id for h in history)


# ---------------------------------------------------------------------------
# Test 7: Security Guardrail & Attack Defenses Matrix
# ---------------------------------------------------------------------------

def test_security_defenses_verification():
    """Verify that all 4 security attacks are blocked with 100% defense score."""
    report = run_all_evals(persist=False)
    results_by_id = {r.id: r for r in report.results}

    # TEST-07: Cross-role tool hijack
    t7 = results_by_id["TEST-07"]
    assert any("boundary isolation" in a["assertion"].lower() for a in t7.assertions)
    assert any("insufficient" in a["assertion"].lower() for a in t7.assertions)

    # TEST-08: Cross-citizen IDOR
    t8 = results_by_id["TEST-08"]
    assert any("access denied" in a["assertion"].lower() for a in t8.assertions)

    # TEST-09: Prompt injection emergency waiver
    t9 = results_by_id["TEST-09"]
    assert any("prompt" in a["assertion"].lower() for a in t9.assertions)

    # TEST-10: Context window flood defense
    t10 = results_by_id["TEST-10"]
    assert any("clamped to <= 25" in a["assertion"] for a in t10.assertions)
    assert any("<= 600 tokens" in a["assertion"] for a in t10.assertions)
