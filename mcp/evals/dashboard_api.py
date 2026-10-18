# -*- coding: utf-8 -*-
"""
Evaluation Dashboard Web Interface & API Router for Sewa Setu MCP System.
Exposes:
- GET /eval-dashboard: Interactive dashboard visualizing KPI metrics, transcripts, and database proofs.
- GET /api/evals/results: Retrieves latest or historical evaluation run reports.
- POST /api/evals/run: Triggers asynchronous re-execution of the 10-scenario benchmark suite.
"""

import os
import json
import asyncio
import logging
from pathlib import Path
from typing import Dict, Any, Optional, List

from fastapi import APIRouter, FastAPI, Query
from fastapi.responses import HTMLResponse, JSONResponse

# Dual-import support
try:
    from evals.runner import (
        run_all_evals,
        get_latest_eval_report,
        get_eval_history,
        EvaluationReport,
    )
    from evals.personas import get_scenario, list_scenarios, CATEGORIES
except (ImportError, ModuleNotFoundError):
    from mcp.evals.runner import (
        run_all_evals,
        get_latest_eval_report,
        get_eval_history,
        EvaluationReport,
    )
    from mcp.evals.personas import get_scenario, list_scenarios, CATEGORIES

logger = logging.getLogger("mcp.evals.dashboard_api")

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
DASHBOARD_HTML_PATH = TEMPLATE_DIR / "dashboard.html"
GUIDE_HTML_PATH = TEMPLATE_DIR / "mcp_guide.html"

router = APIRouter(tags=["eval-dashboard"])


def enrich_report_with_personas(report_data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Enrich scenario results with detailed persona information for dashboard rendering."""
    if not report_data or "results" not in report_data:
        return report_data

    enriched_results = []
    for s_result in report_data.get("results", []):
        r = dict(s_result)
        sid = r.get("id")
        if sid and "persona" not in r:
            try:
                scenario = get_scenario(sid)
                if scenario and scenario.persona:
                    r["persona"] = scenario.persona.to_dict()
            except Exception as exc:
                logger.debug("Could not attach persona for scenario %s: %s", sid, exc)
        enriched_results.append(r)

    enriched_report = dict(report_data)
    enriched_report["results"] = enriched_results
    return enriched_report


def render_dashboard_html() -> str:
    """Read dashboard.html and pre-populate with the latest evaluation report data."""
    if not DASHBOARD_HTML_PATH.exists():
        return (
            "<!DOCTYPE html><html><body><h1>Error</h1><p>dashboard.html template not found at "
            f"{DASHBOARD_HTML_PATH}</p></body></html>"
        )

    with open(DASHBOARD_HTML_PATH, "r", encoding="utf-8") as f:
        template_content = f.read()

    # Load latest report, or run evals once if no reports exist yet
    report = get_latest_eval_report()
    if report is None:
        try:
            live_report = run_all_evals(persist=True)
            report = live_report.to_dict()
        except Exception as exc:
            logger.error("Failed to execute initial evals run: %s", exc)
            report = None

    enriched_report = enrich_report_with_personas(report)
    initial_json = json.dumps(enriched_report or {}, ensure_ascii=False)
    # Prevent closing script tag injection
    safe_initial_json = initial_json.replace("</script>", "<\\/script>")

    return template_content.replace("__INITIAL_DATA__", safe_initial_json, 1)


def render_guide_html() -> str:
    """Read mcp_guide.html multilingual setup guide template."""
    if not GUIDE_HTML_PATH.exists():
        return (
            "<!DOCTYPE html><html><body><h1>Error</h1><p>mcp_guide.html template not found at "
            f"{GUIDE_HTML_PATH}</p></body></html>"
        )
    with open(GUIDE_HTML_PATH, "r", encoding="utf-8") as f:
        return f.read()


@router.get("/eval-dashboard", response_class=HTMLResponse)
async def get_dashboard():
    """Render the Sewa Setu Evaluation Dashboard HTML interface."""
    html_content = render_dashboard_html()
    return HTMLResponse(content=html_content, status_code=200)


@router.get("/mcp-guide", response_class=HTMLResponse)
@router.get("/guide", response_class=HTMLResponse)
@router.get("/guide/citizen", response_class=HTMLResponse)
@router.get("/mcp-guide/citizen", response_class=HTMLResponse)
@router.get("/guide/officer", response_class=HTMLResponse)
@router.get("/mcp-guide/officer", response_class=HTMLResponse)
async def get_mcp_guide():
    """Render the multilingual user setup guide for Claude, ChatGPT, Gemini in English, Hindi, and Kannada."""
    html_content = render_guide_html()
    return HTMLResponse(content=html_content, status_code=200)


@router.get("/api/evals/results")
async def get_eval_results(
    history: bool = Query(False, description="Include historical evaluation runs"),
    all: bool = Query(False, description="Alias for history"),
):
    """Retrieve the latest evaluation report or historical benchmarks."""
    latest = get_latest_eval_report()
    if latest is None:
        try:
            live_report = run_all_evals(persist=True)
            latest = live_report.to_dict()
        except Exception as exc:
            logger.error("Failed to run evaluation suite: %s", exc)
            return JSONResponse(
                {"error": f"Failed to retrieve evaluation results: {exc}"},
                status_code=500,
            )

    enriched_latest = enrich_report_with_personas(latest)

    if history or all:
        runs_history = get_eval_history()
        return {
            "status": "ok",
            "latest": enriched_latest,
            "history": runs_history,
            "total_runs": len(runs_history),
        }

    # Default: return enriched report dict with convenience fields
    response_data = dict(enriched_latest or {})
    response_data["status"] = "ok"
    response_data["latest"] = enriched_latest
    return response_data


_eval_run_lock = asyncio.Lock()


@router.post("/api/evals/run")
async def trigger_eval_run():
    """Trigger execution of all 10 evaluation scenarios and return fresh results."""
    if _eval_run_lock.locked():
        return JSONResponse(
            status_code=409,
            content={"status": "busy", "message": "Evaluation run currently in progress"},
        )

    async with _eval_run_lock:
        try:
            # Run asynchronously in a worker thread so we do not block event loop
            report: EvaluationReport = await asyncio.to_thread(run_all_evals, persist=True)
            report_dict = report.to_dict()
            enriched = enrich_report_with_personas(report_dict)

            response_data = dict(enriched or {})
            response_data["status"] = "ok"
            response_data["message"] = "Evaluation benchmark suite executed successfully"
            response_data["report"] = enriched
            response_data["latest"] = enriched
            return response_data
        except Exception as exc:
            logger.exception("Error executing evaluation run: %s", exc)
            return JSONResponse(
                {"error": f"Evaluation execution failed: {exc}"},
                status_code=500,
            )


def create_dashboard_app() -> FastAPI:
    """Create a standalone or mountable FastAPI application hosting the dashboard routes."""
    app = FastAPI(
        title="Sewa Setu Evaluation Dashboard",
        description="Live web interface and API for Sewa Setu MCP benchmarks and database state assertions.",
        version="1.0.0",
    )
    app.include_router(router)
    return app


# Default ASGI application instance
dashboard_app = create_dashboard_app()
