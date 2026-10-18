# -*- coding: utf-8 -*-
"""
Tests for Sewa Setu Citizen MCP Server Tools and Middleware.
"""

import sys
import os
import base64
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

from common.config import BLOCKS, UPLOAD_DIR
from common.db import hash_password
from common.auth import set_jwks_cache, clear_jwks_cache
import citizen.tools as citizen_tools
from citizen.tools import (
    check_eligibility,
    validate_draft_application,
    upload_age_proof,
    submit_application,
    get_application_status,
    withdraw_application,
    set_citizen_context,
    get_current_citizen_mobile,
)
from citizen.server import create_citizen_app


# ---------------------------------------------------------------------------
# Test Fixtures: RSA Keypair and Tokens
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def rsa_keypair():
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    kid = "test-citizen-key-01"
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
    set_citizen_context(None)


def mint_token(
    rsa_keypair,
    sub="citizen:9876543210",
    scope="citizen",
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
# Unit Tests: check_eligibility
# ---------------------------------------------------------------------------

def test_check_eligibility_underage():
    res = check_eligibility(dob="15/05/1990", block="Sonari", mobile="9876543210")
    assert res["eligible"] is False
    assert "applicant must be 60 years of age or above" in res["reason"]


def test_check_eligibility_invalid_block():
    res = check_eligibility(dob="15/05/1950", block="Guwahati", mobile="9876543210")
    assert res["eligible"] is False
    assert "block must be one of" in res["reason"]


def test_check_eligibility_invalid_dob_format():
    res = check_eligibility(dob="1950-05-15", block="Sonari", mobile="9876543210")
    assert res["eligible"] is False
    assert "date of birth must be given as DD/MM/YYYY" in res["reason"]


def test_check_eligibility_eligible():
    with patch.object(citizen_tools, "active_application", return_value=None):
        res = check_eligibility(dob="15/05/1950", block="Sonari", mobile="9876543210")
        assert res["eligible"] is True
        assert res["calculated_age"] >= 60
        assert res["block"] == "Sonari"


def test_check_eligibility_duplicate_active():
    mock_active = (42, "SSP26123456", "PENDING")
    mock_cur = MagicMock()
    mock_ctx = MagicMock()
    mock_ctx.__enter__.return_value = mock_cur

    with patch.object(citizen_tools, "get_db_cursor", return_value=mock_ctx), \
         patch.object(citizen_tools, "active_application", return_value=mock_active):
        res = check_eligibility(dob="15/05/1950", block="Sonari", mobile="9876543210")
        assert res["eligible"] is False
        assert "already exists for this mobile number" in res["reason"]


# ---------------------------------------------------------------------------
# Unit Tests: validate_draft_application
# ---------------------------------------------------------------------------

def test_validate_draft_application_empty():
    res = validate_draft_application()
    assert res["is_ready"] is False
    assert "applicant_name" in res["missing_fields"]
    assert "dob" in res["missing_fields"]
    assert "village" in res["missing_fields"]
    assert "block" in res["missing_fields"]
    assert "bank_account" in res["missing_fields"]
    assert "ifsc" in res["missing_fields"]
    assert "doc_path" in res["missing_fields"]
    assert "Ask the applicant" in res["guidance_for_assistant"]


def test_validate_draft_application_partial_with_errors():
    res = validate_draft_application(
        applicant_name="Phuleswari Baruah",
        dob="12/04/1954",
        block="Sonari",
        village="Lakhipur",
        bank_account="9876543210",
        ifsc="SBIN003077",  # 10 chars instead of 11
    )
    assert res["is_ready"] is False
    assert "doc_path" in res["missing_fields"]
    assert any("IFSC must be 11 characters" in err for err in res["errors"])
    assert "Help the applicant resolve" in res["guidance_for_assistant"]


def test_validate_draft_application_complete_ready():
    res = validate_draft_application(
        applicant_name="Phuleswari Baruah",
        dob="12/04/1954",
        gender="Female",
        marital_status="Widowed",
        village="Lakhipur",
        block="Sonari",
        bank_account="9876543210",
        ifsc="SBIN0003077",
        doc_path="/var/sewasetu/uploads/doc.pdf",
    )
    assert res["is_ready"] is True
    assert len(res["missing_fields"]) == 0
    assert len(res["errors"]) == 0
    assert "ready" in res["guidance_for_assistant"].lower()


# ---------------------------------------------------------------------------
# Unit Tests: upload_age_proof
# ---------------------------------------------------------------------------

def test_upload_age_proof_valid(tmp_path):
    dummy_pdf = b"%PDF-1.4 test content"
    b64_content = base64.b64encode(dummy_pdf).decode("ascii")

    with patch.object(citizen_tools, "UPLOAD_DIR", str(tmp_path)):
        set_citizen_context("9876543210")
        try:
            res = upload_age_proof(filename="aadhaar.pdf", content_base64=b64_content)
            assert res["success"] is True
            assert "9876543210_aadhaar.pdf" in res["doc_path"]
            assert os.path.exists(res["doc_path"])
            with open(res["doc_path"], "rb") as f:
                assert f.read() == dummy_pdf
        finally:
            set_citizen_context(None)


def test_upload_age_proof_invalid_extension():
    b64 = base64.b64encode(b"malicious").decode("ascii")
    res = upload_age_proof(filename="exploit.exe", content_base64=b64)
    assert res["success"] is False
    assert "Invalid file format" in res["error"]


def test_upload_age_proof_oversized(tmp_path):
    big_content = b"a" * (5 * 1024 * 1024 + 10)
    b64 = base64.b64encode(big_content).decode("ascii")
    res = upload_age_proof(filename="big.pdf", content_base64=b64)
    assert res["success"] is False
    assert "exceeds the maximum allowed limit" in res["error"]


# ---------------------------------------------------------------------------
# Unit Tests: submit_application
# ---------------------------------------------------------------------------

def test_submit_application_success():
    set_citizen_context("9876543210")
    try:
        mock_cur = MagicMock()
        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = mock_cur

        with patch.object(citizen_tools, "get_db_cursor", return_value=mock_ctx), \
             patch.object(citizen_tools, "active_application", return_value=None), \
             patch.object(citizen_tools, "create_application", return_value=(101, "SSP26987654")) as mock_create, \
             patch.object(citizen_tools, "send_sms_notification") as mock_sms:

            res = submit_application(
                applicant_name="Phuleswari Baruah",
                dob="12/04/1954",
                gender="Female",
                marital_status="Widowed",
                village="Lakhipur",
                block="Sonari",
                bank_account="9876543210",
                ifsc="SBIN0003077",
                doc_path="/var/sewasetu/uploads/9876543210_voter.pdf",
            )
            assert res["success"] is True
            assert res["application_id"] == 101
            assert res["application_no"] == "SSP26987654"
            assert res["status"] == "PENDING"
            mock_create.assert_called_once()
            mock_sms.assert_called_once()
    finally:
        set_citizen_context(None)


def test_submit_application_validation_error():
    set_citizen_context("9876543210")
    try:
        res = submit_application(
            applicant_name="Phuleswari Baruah",
            dob="12/04/2010",  # underage
            village="Lakhipur",
            block="Sonari",
            bank_account="9876543210",
            ifsc="SBIN0003077",
            doc_path="/var/sewasetu/uploads/doc.pdf",
        )
        assert res["success"] is False
        assert any("applicant must be 60 years of age or above" in err for err in res["errors"])
    finally:
        set_citizen_context(None)


def test_submit_application_cross_citizen_idor():
    set_citizen_context("9876543210")
    try:
        res = submit_application(
            applicant_name="Phuleswari Baruah",
            dob="12/04/1954",
            village="Lakhipur",
            block="Sonari",
            bank_account="9876543210",
            ifsc="SBIN0003077",
            doc_path="/var/sewasetu/uploads/doc.pdf",
            mobile="9123456789",  # different mobile!
        )
        assert res["success"] is False
        assert "Cross-citizen submission rejected" in res["error"]
    finally:
        set_citizen_context(None)


# ---------------------------------------------------------------------------
# Unit Tests: get_application_status & withdraw_application
# ---------------------------------------------------------------------------

def test_get_application_status_found():
    set_citizen_context("9876543210")
    try:
        mock_cur = MagicMock()
        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = mock_cur
        mock_row = (
            55,
            "SSP26112233",
            "Phuleswari Baruah",
            "9876543210",
            date(1954, 4, 12),
            "Lakhipur",
            "Sonari",
            "9876543210",
            "SBIN0003077",
            "PENDING",
            datetime(2026, 10, 15, 10, 30),
            None,
            None,
        )
        mock_cur.fetchone.return_value = mock_row

        with patch.object(citizen_tools, "get_db_cursor", return_value=mock_ctx):
            res = get_application_status()
            assert res["found"] is True
            assert res["application_no"] == "SSP26112233"
            assert res["status"] == "PENDING"
    finally:
        set_citizen_context(None)


def test_withdraw_application_success():
    set_citizen_context("9876543210")
    try:
        mock_cur = MagicMock()
        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = mock_cur
        mock_cur.fetchone.side_effect = [
            ("9876543210", "PENDING", "SSP26112233"),  # ownership check
            ("SSP26112233",),                           # update RETURNING
        ]

        with patch.object(citizen_tools, "get_db_cursor", return_value=mock_ctx), \
             patch.object(citizen_tools, "write_audit") as mock_audit:
            res = withdraw_application(application_id=55)
            assert res["success"] is True
            assert res["status"] == "WITHDRAWN"
            mock_audit.assert_called_once_with(mock_cur, 55, "WITHDRAW", "mcp:citizen:9876543210")
    finally:
        set_citizen_context(None)


def test_withdraw_application_cross_citizen_idor():
    set_citizen_context("9876543210")
    try:
        mock_cur = MagicMock()
        mock_ctx = MagicMock()
        mock_ctx.__enter__.return_value = mock_cur
        mock_cur.fetchone.return_value = ("9123456789", "PENDING", "SSP26999999")  # different mobile!

        with patch.object(citizen_tools, "get_db_cursor", return_value=mock_ctx):
            res = withdraw_application(application_id=99)
            assert res["success"] is False
            assert "cannot withdraw another citizen's application" in res["error"]
    finally:
        set_citizen_context(None)


# ---------------------------------------------------------------------------
# Server Integration Tests: Auth Middleware & Endpoints
# ---------------------------------------------------------------------------

def test_citizen_server_health():
    app = create_citizen_app()
    client = TestClient(app)
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["service"] == "citizen-mcp"
    assert data["port"] == 8001


def test_citizen_server_unauthenticated_request(rsa_keypair):
    app = create_citizen_app()
    client = TestClient(app)
    resp = client.get("/sse")
    assert resp.status_code == 401
    assert "Unauthorized" in resp.json()["error"]

    # Verify session fallback for headerless MCP SSE client
    from citizen.server import _SSE_SESSIONS
    _SSE_SESSIONS["test-sess-cit"] = {"sub": "citizen:9876543210", "mobile": "9876543210", "scope": "citizen"}
    try:
        msg_resp = client.post("/messages/?session_id=test-sess-cit", json={})
        assert msg_resp.status_code != 401
    finally:
        _SSE_SESSIONS.pop("test-sess-cit", None)


def test_citizen_server_forbidden_scope(rsa_keypair):
    app = create_citizen_app()
    client = TestClient(app)
    # Token with scope 'officer' attempting to access citizen server
    token = mint_token(rsa_keypair, sub="officer:admin", scope="officer")
    resp = client.get("/sse", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 403
    assert "Forbidden" in resp.json()["error"]
