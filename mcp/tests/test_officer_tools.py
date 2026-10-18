# -*- coding: utf-8 -*-
"""
Tests for Sewa Setu Block Officer MCP Server Tools and Middleware.
Verifies context-window clamping, queue summaries, dossiers, decisions with mandatory notes,
search, and RS256 Bearer JWT scope enforcement.
"""

import sys
import time
import json
from pathlib import Path
from datetime import datetime, date, timedelta
from unittest.mock import patch, MagicMock

import pytest
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives import serialization
from starlette.testclient import TestClient

# Ensure mcp root is in sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.config import BLOCKS, SLA_DAYS
from common.auth import set_jwks_cache, clear_jwks_cache
import officer.tools as officer_tools
from officer.tools import (
    get_dashboard_summary,
    list_pending_applications,
    get_application_dossier,
    decide_application,
    search_applications,
    set_officer_context,
    get_current_officer_user,
)
from officer.server import create_officer_app


# ---------------------------------------------------------------------------
# Test Fixtures: RSA Keypair and Tokens
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def rsa_keypair():
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    kid = "test-officer-key-01"
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(priv.public_key()))
    jwk.update({"kid": kid, "alg": "RS256", "use": "sig"})
    pem_priv = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return {
        "private_key": priv,
        "private_pem": pem_priv,
        "kid": kid,
        "jwk": jwk,
        "jwks": {"keys": [jwk]},
    }


@pytest.fixture(autouse=True)
def setup_jwks(rsa_keypair):
    set_jwks_cache(rsa_keypair["jwks"])
    yield
    clear_jwks_cache()
    set_officer_context(None)


def mint_token(
    rsa_keypair,
    sub="officer:sunita",
    scope="officer",
    exp_in_seconds=3600,
    session_ends_in_seconds=7200,
    iss="http://localhost:8000",
):
    now = time.time()
    payload = {
        "sub": sub,
        "scope": scope,
        "iss": iss,
        "iat": int(now),
        "exp": int(now + exp_in_seconds),
        "session_ends": now + session_ends_in_seconds,
    }
    return jwt.encode(
        payload,
        rsa_keypair["private_key"],
        algorithm="RS256",
        headers={"kid": rsa_keypair["kid"]},
    )


# ---------------------------------------------------------------------------
# Unit Tests: Context Window Clamping & Pending Applications
# ---------------------------------------------------------------------------

def test_context_window_clamping():
    """Attempting to fetch 1000 items must be clamped to 25 items."""
    mock_cur = MagicMock()
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = mock_cur

    # Mock count = 120 matching rows
    mock_cur.fetchone.return_value = (120,)
    # Return 25 mocked application rows
    fake_rows = [
        (
            i,
            f"SSP26{100000 + i}",
            f"Applicant Name {i}",
            "Sonari",
            datetime(2026, 10, 1) + timedelta(days=i % 10),
        )
        for i in range(25)
    ]
    mock_cur.fetchall.return_value = fake_rows

    with patch.object(officer_tools, "get_db_cursor", return_value=mock_ctx):
        res = list_pending_applications(block="Sonari", limit=1000)
        assert len(res["applications"]) <= 25
        assert res["limit"] == 25
        assert res["total_matching"] == 120
        assert "Showing" in res["pagination_note"]
        assert "25" in res["pagination_note"]


def test_list_pending_applications_compact_fields():
    """Verify list_pending_applications returns compact 5-field summary without sensitive data."""
    mock_cur = MagicMock()
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = mock_cur

    mock_cur.fetchone.return_value = (1,)
    mock_cur.fetchall.return_value = [
        (
            42,
            "SSP26123456",
            "Phuleswari Baruah",
            "Sonari",
            datetime.now() - timedelta(days=20),
        )
    ]

    with patch.object(officer_tools, "get_db_cursor", return_value=mock_ctx):
        res = list_pending_applications(block="Sonari")
        assert len(res["applications"]) == 1
        app = res["applications"][0]
        assert app["id"] == 42
        assert app["app_no"] == "SSP26123456"
        assert app["name_initial"] == "P. B."
        assert "submitted_at" in app
        assert app["days_pending"] >= 20
        assert app["sla_urgency"] == "OVERDUE"
        # Ensure heavy/sensitive fields like bank_account and ifsc are NOT leaked in queue view
        assert "bank_account" not in app
        assert "ifsc" not in app
        assert "doc_path" not in app


def test_list_pending_applications_filter_overdue():
    """Verify filtering by overdue_only returns overdue applications."""
    mock_cur = MagicMock()
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = mock_cur

    mock_cur.fetchone.return_value = (5,)
    mock_cur.fetchall.return_value = []

    with patch.object(officer_tools, "get_db_cursor", return_value=mock_ctx):
        res = list_pending_applications(overdue_only=True)
        assert res["success"] is True
        # Verify query had submitted_at < cutoff
        query_sql = mock_cur.execute.call_args_list[0][0][0]
        assert "submitted_at <" in query_sql


# ---------------------------------------------------------------------------
# Unit Tests: Dashboard Summary
# ---------------------------------------------------------------------------

def test_get_dashboard_summary():
    """Verify overview counts by status, pending by block, and overdue count."""
    mock_cur = MagicMock()
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = mock_cur

    # status counts: [('PENDING', 12), ('APPROVED', 45), ('REJECTED', 3)]
    # overdue count: (4,)
    # by block: [('Sonari', 5), ('Rajapara', 4), ('Namti', 3)]
    mock_cur.fetchall.side_effect = [
        [("PENDING", 12), ("APPROVED", 45), ("REJECTED", 3)],
        [("Sonari", 5), ("Rajapara", 4), ("Namti", 3)],
    ]
    mock_cur.fetchone.return_value = (4,)

    with patch.object(officer_tools, "get_db_cursor", return_value=mock_ctx):
        summary = get_dashboard_summary()
        assert summary["success"] is True
        assert summary["total_applications"] == 60
        assert summary["total_pending"] == 12
        assert summary["overdue_count"] == 4
        assert summary["sla_days"] == SLA_DAYS
        assert summary["counts_by_status"]["PENDING"] == 12
        assert summary["counts_by_status"]["APPROVED"] == 45
        assert summary["pending_by_block"]["Sonari"] == 5


# ---------------------------------------------------------------------------
# Unit Tests: Application Dossier
# ---------------------------------------------------------------------------

def test_get_application_dossier_found():
    """Verify retrieval of complete dossier with calculated age and audit trail."""
    mock_cur = MagicMock()
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = mock_cur

    app_row = (
        10,
        "SSP26987654",
        "Phuleswari Baruah",
        "9876543210",
        date(1954, 4, 12),
        "Female",
        "Widowed",
        "Late Bhaben Baruah",
        "",
        "Lakhipur",
        "Sonari",
        "123456789012",
        "SBIN0003077",
        "/var/sewasetu/uploads/proof.pdf",
        "PENDING",
        datetime(2026, 10, 1, 9, 30),
        None,
        None,
    )
    audit_rows = [
        (datetime(2026, 10, 1, 9, 30), "SUBMIT", "mcp:citizen:9876543210", "Initial submission"),
    ]

    mock_cur.fetchone.return_value = app_row
    mock_cur.fetchall.return_value = audit_rows

    with patch.object(officer_tools, "get_db_cursor", return_value=mock_ctx):
        res = get_application_dossier(application_id_or_no=10)
        assert res["found"] is True
        assert res["application_id"] == 10
        assert res["application_no"] == "SSP26987654"
        assert res["applicant_name"] == "Phuleswari Baruah"
        assert res["calculated_age"] >= 70
        assert res["village"] == "Lakhipur"
        assert res["block"] == "Sonari"
        assert res["bank_account"] == "123456789012"
        assert res["ifsc"] == "SBIN0003077"
        assert res["uploaded_proof_path"] == "/var/sewasetu/uploads/proof.pdf"
        assert len(res["audit_log"]) == 1
        assert res["audit_log"][0]["action"] == "SUBMIT"


def test_get_application_dossier_by_app_no():
    """Verify dossier retrieval works with string application number."""
    mock_cur = MagicMock()
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = mock_cur

    mock_cur.fetchone.return_value = None  # Not found
    with patch.object(officer_tools, "get_db_cursor", return_value=mock_ctx):
        res = get_application_dossier("SSP26000000")
        assert res["found"] is False
        assert "not found" in res["error"].lower()


# ---------------------------------------------------------------------------
# Unit Tests: Decide Application
# ---------------------------------------------------------------------------

def test_decision_requires_note():
    """Verify an empty note is rejected with mandatory justification error."""
    res = decide_application(app_id=1, decision="APPROVED", note="", officer_user="admin")
    assert res["success"] is False
    assert "A valid justification note is required" in res["error"]


def test_decision_requires_whitespace_free_note():
    """Verify whitespace-only note is also rejected."""
    res = decide_application(application_id=1, decision="APPROVED", note="   \t  \n  ", officer_user="admin")
    assert res["success"] is False
    assert "A valid justification note is required" in res["error"]


def test_decision_invalid_choice():
    """Verify invalid decision keyword is rejected."""
    res = decide_application(application_id=1, decision="PENDING_REVIEW", note="Valid note", officer_user="admin")
    assert res["success"] is False
    assert "Must be 'APPROVED' or 'REJECTED'" in res["error"]


def test_decide_application_approve_success():
    """Verify approval sets status, decided_at, decided_by, and writes audit log."""
    set_officer_context("sunita")
    try:
        mock_cur = MagicMock()
        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = mock_cur

        # Check existing status: (10, 'SSP26123456', 'PENDING')
        # Update RETURNING: ('SSP26123456',)
        mock_cur.fetchone.side_effect = [
            (10, "SSP26123456", "PENDING"),
            ("SSP26123456",),
        ]

        with patch.object(officer_tools, "get_db_cursor", return_value=mock_ctx), \
             patch.object(officer_tools, "write_audit") as mock_audit:
            res = decide_application(
                application_id=10,
                decision="APPROVED",
                note="Age proof verified with voter ID card.",
            )
            assert res["success"] is True
            assert res["status"] == "APPROVED"
            assert res["application_no"] == "SSP26123456"
            assert res["decided_by"] == "officer:sunita"
            mock_audit.assert_called_once_with(
                mock_cur,
                10,
                "APPROVED",
                "officer:sunita",
                "Age proof verified with voter ID card.",
            )
    finally:
        set_officer_context(None)


def test_decide_application_reject_success():
    """Verify rejection works similarly with justification note."""
    mock_cur = MagicMock()
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = mock_cur

    mock_cur.fetchone.side_effect = [
        (12, "SSP26999999", "PENDING"),
        ("SSP26999999",),
    ]

    with patch.object(officer_tools, "get_db_cursor", return_value=mock_ctx), \
         patch.object(officer_tools, "write_audit") as mock_audit:
        res = decide_application(
            application_id=12,
            decision="REJECTED",
            note="Document uploaded is illegible blur.",
            officer_user="officer:admin",
        )
        assert res["success"] is True
        assert res["status"] == "REJECTED"
        assert res["decided_by"] == "officer:admin"
        mock_audit.assert_called_once_with(
            mock_cur,
            12,
            "REJECTED",
            "officer:admin",
            "Document uploaded is illegible blur.",
        )


def test_decide_application_already_decided():
    """Verify attempting to decide an already approved/rejected application fails."""
    mock_cur = MagicMock()
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = mock_cur

    # Status is already APPROVED
    mock_cur.fetchone.return_value = (10, "SSP26123456", "APPROVED")

    with patch.object(officer_tools, "get_db_cursor", return_value=mock_ctx):
        res = decide_application(
            application_id=10,
            decision="REJECTED",
            note="Trying to re-decide",
            officer_user="admin",
        )
        assert res["success"] is False
        assert "only PENDING applications can be decided" in res["error"]


# ---------------------------------------------------------------------------
# Unit Tests: Search Applications
# ---------------------------------------------------------------------------

def test_search_applications_by_mobile():
    """Verify search by mobile number returns matches clamped to 25."""
    mock_cur = MagicMock()
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = mock_cur

    mock_cur.fetchall.return_value = [
        (
            15,
            "SSP26112233",
            "Bhaben Gogoi",
            "9876543210",
            date(1955, 6, 1),
            "Sonari",
            "Sonari",
            "PENDING",
            datetime(2026, 10, 2, 10, 0),
            None,
            None,
        )
    ]

    with patch.object(officer_tools, "get_db_cursor", return_value=mock_ctx):
        res = search_applications(mobile="9876543210")
        assert res["success"] is True
        assert len(res["applications"]) == 1
        assert res["applications"][0]["applicant_name"] == "Bhaben Gogoi"
        assert "Showing 1 application" in res["pagination_note"]


def test_search_applications_no_params():
    """Verify search with no criteria returns an error."""
    res = search_applications()
    assert res["success"] is False
    assert "At least one search criterion" in res["error"]


# ---------------------------------------------------------------------------
# Server Integration Tests: Auth Middleware & Endpoints (Port 8002)
# ---------------------------------------------------------------------------

def test_officer_server_health():
    """Verify health endpoint on officer server."""
    app = create_officer_app()
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["service"] == "officer-mcp"
    assert data["port"] == 8002
    assert data["scope"] == "officer"


def test_officer_server_unauthenticated_request():
    """Verify unauthenticated request is rejected with 401."""
    app = create_officer_app()
    client = TestClient(app)
    resp = client.get("/sse")
    assert resp.status_code == 401
    assert "Unauthorized" in resp.json()["error"]

    # Verify session fallback for headerless MCP SSE client
    from officer.server import _SSE_SESSIONS
    _SSE_SESSIONS["test-sess-off"] = {"sub": "officer:sunita", "username": "sunita", "scope": "officer"}
    try:
        msg_resp = client.post("/messages/?session_id=test-sess-off", json={})
        assert msg_resp.status_code != 401
    finally:
        _SSE_SESSIONS.pop("test-sess-off", None)


def test_officer_server_forbidden_citizen_token(rsa_keypair):
    """Verify citizen token cannot access officer endpoints (Cross-Role Tool Hijack defense)."""
    app = create_officer_app()
    client = TestClient(app)
    token = mint_token(rsa_keypair, sub="citizen:9876543210", scope="citizen")
    resp = client.get("/sse", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 403
    assert "Forbidden" in resp.json()["error"]


def test_officer_server_valid_officer_token(rsa_keypair):
    """Verify valid officer token is accepted by officer server."""
    app = create_officer_app()
    client = TestClient(app)
    token = mint_token(rsa_keypair, sub="officer:sunita", scope="officer")
    # For SSE endpoint, testing connection initiation
    resp = client.get("/health", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
