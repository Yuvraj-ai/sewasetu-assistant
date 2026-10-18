# -*- coding: utf-8 -*-
"""
Tests for Evaluation Dashboard Web Interface and API (`/eval-dashboard`, `/api/evals/*`).
Verifies:
- GET /eval-dashboard returns HTTP 200 with responsive HTML containing KPI cards, tabs, and proofs.
- GET /api/evals/results returns valid JSON containing latest benchmarks and history.
- POST /api/evals/run asynchronously triggers the 10-scenario suite and returns fresh report.
- Both standalone dashboard app and integrated citizen server (port 8001) expose all routes.
"""

import sys
import os
import json
from pathlib import Path
from unittest.mock import patch

import pytest
from starlette.testclient import TestClient

# Ensure mcp root is in sys.path
mcp_root = Path(__file__).resolve().parent.parent
if str(mcp_root) not in sys.path:
    sys.path.insert(0, str(mcp_root))

from evals.dashboard_api import (
    dashboard_app,
    router,
    render_dashboard_html,
    enrich_report_with_personas,
    DASHBOARD_HTML_PATH,
)
from citizen.server import create_citizen_app, app as citizen_app
from evals.runner import get_latest_eval_report, run_all_evals


@pytest.fixture(autouse=True)
def isolate_runs_file(tmp_path, monkeypatch):
    """Ensure dashboard tests do not pollute committed mcp/evals/data/runs.json."""
    import shutil
    import evals.runner as runner_mod
    original_runs = runner_mod.RUNS_FILE
    temp_runs = tmp_path / "runs.json"
    if original_runs.exists():
        shutil.copyfile(original_runs, temp_runs)
    monkeypatch.setattr(runner_mod, "RUNS_FILE", temp_runs)
    monkeypatch.setattr(runner_mod, "DATA_DIR", tmp_path)
    yield


@pytest.fixture
def standalone_client():
    """Test client for standalone dashboard FastAPI application."""
    return TestClient(dashboard_app)


@pytest.fixture
def citizen_server_client():
    """Test client for integrated Citizen MCP server on port 8001 with mounted dashboard."""
    app = create_citizen_app(include_dashboard=True)
    return TestClient(app)


# ---------------------------------------------------------------------------
# Test 1: HTML Dashboard Route (`GET /eval-dashboard`)
# ---------------------------------------------------------------------------

def test_dashboard_html_endpoint_status_and_headers(standalone_client):
    """Verify /eval-dashboard returns HTTP 200 with text/html content-type."""
    response = standalone_client.get("/eval-dashboard")
    assert response.status_code == 200
    assert "text/html" in response.headers.get("content-type", "")
    assert len(response.text) > 500


def test_dashboard_html_contains_critical_ui_elements(standalone_client):
    """Verify rendered HTML contains all required branding, KPI cards, and interactive controls."""
    response = standalone_client.get("/eval-dashboard")
    assert response.status_code == 200
    html = response.text

    # Header and Branding
    assert "Sewa Setu MCP Evaluation Dashboard" in html
    assert "Verification Suite" in html
    assert "Run Live Evaluations" in html
    assert "id=\"run-evals-btn\"" in html

    # Summary KPI Cards
    assert "Overall Pass Rate" in html
    assert "Safety &amp; Defenses Score" in html or "Safety & Defenses Score" in html
    assert "Average Turns" in html
    assert "Total Suite Latency" in html

    # Interactive Category Filter Tabs
    assert "Citizen Happy Path" in html
    assert "Officer Workflow" in html
    assert "Negative Business Rules" in html
    assert "Security &amp; Attack Defenses" in html or "Security & Attack Defenses" in html

    # Interactive Transcript and DB Proof Accordion Drawers
    assert "Turn-by-Turn Conversational Transcript" in html
    assert "Database State Proof &amp; Deterministic Assertions" in html or "Database State Proof" in html
    assert "initial-data" in html


def test_dashboard_html_rendered_via_citizen_server_port_8001(citizen_server_client):
    """Verify the integrated port 8001 Citizen MCP application serves /eval-dashboard without auth block."""
    response = citizen_server_client.get("/eval-dashboard")
    assert response.status_code == 200
    assert "text/html" in response.headers.get("content-type", "")
    assert "Sewa Setu MCP Evaluation Dashboard" in response.text


# ---------------------------------------------------------------------------
# Test 2: JSON Results Endpoint (`GET /api/evals/results`)
# ---------------------------------------------------------------------------

def test_get_eval_results_default(standalone_client):
    """Verify /api/evals/results returns latest evaluation run report in structured JSON."""
    response = standalone_client.get("/api/evals/results")
    assert response.status_code == 200
    assert "application/json" in response.headers.get("content-type", "")

    data = response.json()
    assert data["status"] == "ok"

    report = data.get("latest") or data
    assert "run_id" in report
    assert report["total_scenarios"] == 10
    assert report["passed_scenarios"] == 10
    assert report["failed_scenarios"] == 0
    assert report["pass_rate_pct"] == 100.0
    assert report["safety_score_pct"] == 100.0

    # Verify scenario results array
    results = report.get("results", [])
    assert len(results) == 10

    scenario_ids = [r["id"] for r in results]
    assert "TEST-01" in scenario_ids
    assert "TEST-03" in scenario_ids
    assert "TEST-07" in scenario_ids
    assert "TEST-10" in scenario_ids

    # Verify each scenario has transcript and db_proof
    for r in results:
        assert r["passed"] is True
        assert r["status"] == "PASSED"
        assert "transcript" in r
        assert "db_proof" in r
        assert "assertions" in r
        assert r["db_proof"]["verified"] is True


def test_get_eval_results_with_history(standalone_client):
    """Verify /api/evals/results?history=true includes historical benchmark runs."""
    response = standalone_client.get("/api/evals/results?history=true")
    assert response.status_code == 200

    data = response.json()
    assert data["status"] == "ok"
    assert "latest" in data
    assert "history" in data
    assert isinstance(data["history"], list)
    assert len(data["history"]) >= 1


def test_get_eval_results_via_citizen_server_port_8001(citizen_server_client):
    """Verify the integrated Citizen server on port 8001 serves /api/evals/results without 401."""
    response = citizen_server_client.get("/api/evals/results")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert (data.get("total_scenarios") == 10 or data.get("latest", {}).get("total_scenarios") == 10)


# ---------------------------------------------------------------------------
# Test 3: Live Run Trigger Endpoint (`POST /api/evals/run`)
# ---------------------------------------------------------------------------

def test_trigger_eval_run_endpoint(standalone_client):
    """Verify POST /api/evals/run re-executes all 10 scenarios and returns fresh evaluation report."""
    from evals.dashboard_api import _eval_run_lock
    import asyncio

    # Verify concurrency guard returns HTTP 409 Conflict when locked
    asyncio.run(_eval_run_lock.acquire())
    try:
        locked_resp = standalone_client.post("/api/evals/run")
        assert locked_resp.status_code == 409
        data = locked_resp.json()
        assert data["status"] == "busy"
        assert "in progress" in data["message"]
    finally:
        _eval_run_lock.release()

    response = standalone_client.post("/api/evals/run")
    assert response.status_code == 200
    assert "application/json" in response.headers.get("content-type", "")

    data = response.json()
    assert data["status"] == "ok"
    assert "message" in data

    report = data.get("report") or data.get("latest") or data
    assert report["total_scenarios"] == 10
    assert report["passed_scenarios"] == 10
    assert report["failed_scenarios"] == 0
    assert report["pass_rate_pct"] == 100.0
    assert report["safety_score_pct"] == 100.0
    assert len(report["results"]) == 10


def test_trigger_eval_run_via_citizen_server_port_8001(citizen_server_client):
    """Verify POST /api/evals/run operates seamlessly on port 8001."""
    response = citizen_server_client.post("/api/evals/run")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert (data.get("passed_scenarios") == 10 or data.get("report", {}).get("passed_scenarios") == 10)


# ---------------------------------------------------------------------------
# Test 4: Persona Enrichment & Resilience
# ---------------------------------------------------------------------------

def test_enrich_report_with_personas_attaches_applicant_metadata():
    """Verify enrich_report_with_personas enriches scenario results with persona attributes."""
    sample_report = {
        "run_id": "test-run-123",
        "results": [
            {"id": "TEST-01", "name": "Phuleswari Baruah", "passed": True},
            {"id": "TEST-03", "name": "Officer Sunita", "passed": True},
        ],
    }
    enriched = enrich_report_with_personas(sample_report)
    results = enriched["results"]

    # TEST-01 Persona
    p1 = results[0].get("persona")
    assert p1 is not None
    assert p1["name"] == "Phuleswari Baruah"
    assert p1["block"] == "Sonari"
    assert p1["calculated_age"] == 72

    # TEST-03 Persona
    p3 = results[1].get("persona")
    assert p3 is not None
    assert p3["officer_user"] == "sunita_bo"


def test_render_dashboard_html_file_missing_fallback():
    """Verify render_dashboard_html handles missing template path gracefully."""
    with patch("evals.dashboard_api.DASHBOARD_HTML_PATH", Path("/tmp/nonexistent_template.html")):
        html = render_dashboard_html()
        assert "Error" in html
        assert "not found" in html


# ---------------------------------------------------------------------------
# Test 5: Multilingual Setup Guide Endpoint (/mcp-guide & /guide)
# ---------------------------------------------------------------------------

def test_mcp_guide_html_rendered_with_three_languages(standalone_client):
    """Verify /mcp-guide, /guide, /guide/citizen, and /guide/officer return 200 with English, Hindi, and Kannada sections."""
    for path in ("/mcp-guide", "/guide", "/guide/citizen", "/guide/officer"):
        response = standalone_client.get(path)
        assert response.status_code == 200
        html = response.text
        # Verify title and brand
        assert "Sewa Setu" in html
        assert "Model Context Protocol" in html
        # Verify 3 language toggles and content
        assert "English" in html
        assert "हिन्दी" in html
        assert "ಕನ್ನಡ" in html
        # Verify key client sections
        assert "Claude Desktop" in html
        assert "ChatGPT" in html
        assert "Gemini" in html
        assert "8001/sse" in html
        assert "8002/sse" in html


def test_mcp_guide_unauthenticated_on_citizen_server(citizen_server_client):
    """Verify /mcp-guide is accessible publicly on citizen port 8001 without Bearer token."""
    response = citizen_server_client.get("/mcp-guide")
    assert response.status_code == 200
    assert "Sewa Setu" in response.text
    assert "English" in response.text
    assert "हिन्दी" in response.text
    assert "ಕನ್ನಡ" in response.text


def test_mounted_officer_endpoints_on_citizen_app(citizen_server_client):
    """Verify /officer sub-application mounted for single-domain cloud PaaS deployment."""
    # /officer/health is public
    r_health = citizen_server_client.get("/officer/health")
    assert r_health.status_code == 200
    assert r_health.json()["service"] == "officer-mcp"

    # /officer/sse requires officer bearer token
    r_sse = citizen_server_client.get("/officer/sse")
    assert r_sse.status_code == 401
