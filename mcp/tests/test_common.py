# -*- coding: utf-8 -*-
"""
Tests for shared primitives: config, database access, business rules, and JWT auth.
"""

import sys
import time
import json
from pathlib import Path
from datetime import datetime, date, timedelta
from unittest.mock import MagicMock, patch

import pytest
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives import serialization

# Ensure mcp root is in sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.config import (
    SCHEME_DEADLINE,
    MIN_AGE,
    BLOCKS,
    ACTIVE_STATUSES,
    ALLOWED_EXTENSIONS,
    MAX_UPLOAD_SIZE,
    now_ist,
)
from common.db import (
    sanitize,
    parse_dob,
    age_on,
    validate_portal_rules,
    active_application,
    hash_password,
    new_application_no,
    get_db_connection,
    release_db_connection,
    close_db_pool,
)
from common.auth import (
    verify_jwt_token,
    extract_subject_identity,
    set_jwks_cache,
    clear_jwks_cache,
    AuthError,
    TokenExpiredError,
    InvalidTokenError,
    InsufficientScopeError,
)


# Helper: generate test RSA keypair
@pytest.fixture(scope="module")
def rsa_keypair():
    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    kid = "test-key-id-1234"
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(priv.public_key()))
    jwk.update({"kid": kid, "alg": "RS256", "use": "sig"})
    jwks = {"keys": [jwk]}
    return {"priv": priv, "kid": kid, "jwks": jwks}


@pytest.fixture(autouse=True)
def setup_jwks(rsa_keypair):
    set_jwks_cache(rsa_keypair["jwks"])
    yield
    clear_jwks_cache()


# ---------------------------------------------------------------------------
# Business Rules & Validation Tests (Task Brief parity)
# ---------------------------------------------------------------------------

def test_underage_validation():
    """Task brief Step 1: verify underage applicant is rejected."""
    data = {
        "applicant_name": "Datta Dabba",
        "dob": "23/03/1989",
        "block": "Sonari",
        "village": "Daraa",
        "bank_account": "9876543210",
        "ifsc": "SBIN0003077",
    }
    errors, cleaned = validate_portal_rules(data, doc_path="doc.pdf")
    assert "applicant must be 60 years of age or above" in errors


def test_valid_application_validation():
    """Verify fully valid application returns zero errors and cleaned fields."""
    data = {
        "applicant_name": "  Datta Dabba  ",
        "dob": "12/04/1954",
        "gender": "Male",
        "marital_status": "Married",
        "village": "Daraa",
        "block": "Sonari",
        "bank_account": "9876 5432 10",
        "ifsc": "sbin0003077",
    }
    errors, cleaned = validate_portal_rules(data, doc_path="doc.pdf")
    assert errors == []
    assert cleaned["applicant_name"] == "Datta Dabba"
    assert cleaned["block"] == "Sonari"
    assert cleaned["bank_account"] == "9876543210"
    assert cleaned["ifsc"] == "SBIN0003077"
    assert cleaned["dob"] == date(1954, 4, 12)
    assert cleaned["doc_path"] == "doc.pdf"


def test_missing_required_fields():
    """Verify missing mandatory fields raise exact portal error messages."""
    data = {}
    errors, cleaned = validate_portal_rules(data, doc_path="")
    assert "full name is required" in errors
    assert "village is required" in errors
    assert "block is required" in errors
    assert "bank account is required" in errors
    assert "date of birth must be given as DD/MM/YYYY" in errors
    assert "age proof document is required" in errors


def test_invalid_block():
    """Verify invalid block raises exact portal error message."""
    data = {
        "applicant_name": "Datta Dabba",
        "dob": "12/04/1954",
        "block": "Guwahati",
        "village": "Daraa",
        "bank_account": "9876543210",
        "ifsc": "SBIN0003077",
    }
    errors, cleaned = validate_portal_rules(data, doc_path="doc.pdf")
    expected_error = "block must be one of: " + ", ".join(BLOCKS)
    assert expected_error in errors


def test_invalid_bank_account():
    """Verify bank account with fewer than 9 or more than 18 digits or letters fails."""
    data = {
        "applicant_name": "Datta Dabba",
        "dob": "12/04/1954",
        "block": "Sonari",
        "village": "Daraa",
        "bank_account": "12345",
        "ifsc": "SBIN0003077",
    }
    errors, cleaned = validate_portal_rules(data, doc_path="doc.pdf")
    assert "bank account number must be 9 to 18 digits" in errors

    data["bank_account"] = "12345678901234567890"  # 20 digits
    errors, cleaned = validate_portal_rules(data, doc_path="doc.pdf")
    assert "bank account number must be 9 to 18 digits" in errors


def test_invalid_ifsc():
    """Verify invalid IFSC format fails."""
    data = {
        "applicant_name": "Datta Dabba",
        "dob": "12/04/1954",
        "block": "Sonari",
        "village": "Daraa",
        "bank_account": "9876543210",
        "ifsc": "INVALID123",
    }
    errors, cleaned = validate_portal_rules(data, doc_path="doc.pdf")
    assert "IFSC must be 11 characters, e.g. SBIN0003077" in errors


def test_scheme_deadline_closed():
    """Verify validation when current time is past SCHEME_DEADLINE."""
    past_deadline = SCHEME_DEADLINE + timedelta(days=1)
    with patch("common.db.now_ist", return_value=past_deadline):
        data = {
            "applicant_name": "Datta Dabba",
            "dob": "12/04/1954",
            "block": "Sonari",
            "village": "Daraa",
            "bank_account": "9876543210",
            "ifsc": "SBIN0003077",
        }
        errors, cleaned = validate_portal_rules(data, doc_path="doc.pdf")
        assert "the application window has closed" in errors


def test_active_application_query():
    """Verify active_application executes query with status filter."""
    mock_cursor = MagicMock()
    mock_cursor.fetchone.return_value = (42, "SSP26123456", "PENDING")

    result = active_application(mock_cursor, "9876543210")
    assert result == (42, "SSP26123456", "PENDING")
    mock_cursor.execute.assert_called_once()
    sql, params = mock_cursor.execute.call_args[0]
    assert "FROM applications" in sql
    assert params[0] == "9876543210"
    assert params[1] == ACTIVE_STATUSES


def test_helpers_parity():
    """Verify sanitize, parse_dob, age_on, hash_password, and new_application_no."""
    assert sanitize("  hello world  ") == "hello world"
    assert sanitize(None) == ""
    assert parse_dob("15/08/1947") == date(1947, 8, 15)
    assert parse_dob("invalid") is None

    assert age_on(date(1960, 1, 1), date(2020, 1, 1)) == 60
    assert age_on(date(1960, 5, 10), date(2020, 5, 9)) == 59
    assert age_on(date(1960, 5, 10), date(2020, 5, 10)) == 60

    h = hash_password("15081947")
    assert len(h) == 64

    app_no = new_application_no()
    assert app_no.startswith("SSP")
    assert len(app_no) == 11


# ---------------------------------------------------------------------------
# Cryptographic JWT Auth Tests
# ---------------------------------------------------------------------------

def mint_test_jwt(rsa_keypair, subject, scope, exp_offset=3600, session_offset=7200, iss="http://localhost:8000"):
    now = int(time.time())
    claims = {
        "iss": iss,
        "sub": subject,
        "scope": scope,
        "iat": now,
        "exp": now + exp_offset,
        "jti": "mock-jti-123456",
    }
    if session_offset is not None:
        claims["session_ends"] = now + session_offset
    token = jwt.encode(
        claims,
        rsa_keypair["priv"],
        algorithm="RS256",
        headers={"kid": rsa_keypair["kid"]},
    )
    return token, claims


def test_verify_valid_citizen_jwt(rsa_keypair):
    """Verify citizen token decoding and claim assertions."""
    token, _ = mint_test_jwt(rsa_keypair, subject="citizen:9876543210", scope="citizen")
    claims = verify_jwt_token(token, required_scope="citizen")
    assert claims["sub"] == "citizen:9876543210"
    assert claims["scope"] == "citizen"
    assert claims["identity"] == "9876543210"
    assert extract_subject_identity(claims) == "9876543210"


def test_verify_valid_officer_jwt(rsa_keypair):
    """Verify officer token decoding and claim assertions."""
    token, _ = mint_test_jwt(rsa_keypair, subject="officer:sonari_bo", scope="officer")
    claims = verify_jwt_token(f"Bearer {token}", required_scope="officer")
    assert claims["sub"] == "officer:sonari_bo"
    assert claims["scope"] == "officer"
    assert claims["identity"] == "sonari_bo"
    assert extract_subject_identity(claims) == "sonari_bo"


def test_verify_expired_jwt(rsa_keypair):
    """Verify expired token raises TokenExpiredError."""
    token, _ = mint_test_jwt(rsa_keypair, subject="citizen:9876543210", scope="citizen", exp_offset=-60)
    with pytest.raises((TokenExpiredError, jwt.ExpiredSignatureError)):
        verify_jwt_token(token, required_scope="citizen")


def test_verify_expired_session(rsa_keypair):
    """Verify hard session limit expiration raises TokenExpiredError."""
    token, _ = mint_test_jwt(rsa_keypair, subject="citizen:9876543210", scope="citizen", exp_offset=600, session_offset=-10)
    with pytest.raises((TokenExpiredError, jwt.ExpiredSignatureError)):
        verify_jwt_token(token, required_scope="citizen")


def test_verify_insufficient_scope(rsa_keypair):
    """Verify scope mismatch raises InsufficientScopeError."""
    token, _ = mint_test_jwt(rsa_keypair, subject="citizen:9876543210", scope="citizen")
    with pytest.raises(InsufficientScopeError):
        verify_jwt_token(token, required_scope="officer")


def test_verify_tampered_signature(rsa_keypair):
    """Verify token signed with an unknown or forged key is rejected."""
    other_priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    token = jwt.encode(
        {"sub": "citizen:9876543210", "scope": "citizen", "exp": int(time.time()) + 3600},
        other_priv,
        algorithm="RS256",
        headers={"kid": rsa_keypair["kid"]},
    )
    with pytest.raises(InvalidTokenError):
        verify_jwt_token(token, required_scope="citizen")


def test_verify_unknown_kid(rsa_keypair):
    """Verify token with an unrecognized kid raises InvalidTokenError."""
    token = jwt.encode(
        {"sub": "citizen:9876543210", "scope": "citizen", "exp": int(time.time()) + 3600},
        rsa_keypair["priv"],
        algorithm="RS256",
        headers={"kid": "unknown-nonexistent-kid"},
    )
    with pytest.raises(InvalidTokenError):
        verify_jwt_token(token, required_scope="citizen")


def test_verify_invalid_subject_format(rsa_keypair):
    """Verify malformed subject fails validation."""
    token, _ = mint_test_jwt(rsa_keypair, subject="invalid_format_sub", scope="citizen")
    with pytest.raises(InvalidTokenError):
        verify_jwt_token(token, required_scope="citizen")


def test_verify_jwt_audience(rsa_keypair):
    """Verify audience enforcement when specified."""
    now = int(time.time())
    claims = {
        "iss": "http://localhost:8000",
        "sub": "citizen:9876543210",
        "scope": "citizen",
        "aud": "http://localhost:8001/mcp",
        "iat": now,
        "exp": now + 3600,
    }
    token = jwt.encode(claims, rsa_keypair["priv"], algorithm="RS256", headers={"kid": rsa_keypair["kid"]})

    # Correct audience
    decoded = verify_jwt_token(token, required_scope="citizen", audience="http://localhost:8001/mcp")
    assert decoded["aud"] == "http://localhost:8001/mcp"

    # Mismatched audience
    with pytest.raises(InvalidTokenError):
        verify_jwt_token(token, required_scope="citizen", audience="http://localhost:8002/mcp")


def test_verify_jwt_invalid_issuer(rsa_keypair):
    """Verify token from untrusted issuer is rejected."""
    token, _ = mint_test_jwt(rsa_keypair, subject="citizen:9876543210", scope="citizen", iss="http://evil-server.org")
    with pytest.raises(InvalidTokenError):
        verify_jwt_token(token, required_scope="citizen")


def test_db_pool_management():
    """Verify database connection pool acquire, release, contextmanager, and close."""
    from common.db import set_db_pool, get_db_cursor

    mock_pool = MagicMock()
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_pool.getconn.return_value = mock_conn
    mock_conn.cursor.return_value = mock_cur
    mock_pool.closed = False

    set_db_pool(mock_pool)
    try:
        conn = get_db_connection()
        assert conn == mock_conn
        release_db_connection(conn)
        mock_pool.putconn.assert_called_with(mock_conn)

        # Context manager test with commit
        with get_db_cursor(commit=True) as cur:
            assert cur == mock_cur
        mock_conn.commit.assert_called_once()
        mock_cur.close.assert_called_once()

        # Context manager with rollback on error
        with pytest.raises(RuntimeError):
            with get_db_cursor(commit=True) as cur:
                raise RuntimeError("DB failure simulation")
        mock_conn.rollback.assert_called_once()

        close_db_pool()
        mock_pool.closeall.assert_called_once()
    finally:
        set_db_pool(None)


def test_create_application_logic():
    """Verify create_application creates record, portal user, and audit log."""
    from common.db import create_application

    mock_cur = MagicMock()
    mock_cur.fetchone.side_effect = [
        (101,),  # RETURNING id
        (0,),    # SELECT count(*) FROM portal_users -> 0 (user needs creation)
    ]

    cleaned = {
        "applicant_name": "Datta Dabba",
        "dob": date(1954, 4, 12),
        "gender": "Male",
        "marital_status": "Married",
        "husband_name": "",
        "husband_employer": "",
        "village": "Daraa",
        "block": "Sonari",
        "bank_account": "9876543210",
        "ifsc": "SBIN0003077",
        "doc_path": "uploads/doc.pdf",
    }

    new_id, app_no = create_application(mock_cur, "9876543210", cleaned)
    assert new_id == 101
    assert app_no.startswith("SSP")

    # Verify SQL calls: INSERT application, SELECT portal_users, INSERT portal_users, INSERT audit_log
    calls = mock_cur.execute.call_args_list
    assert len(calls) == 4
    assert "INSERT INTO applications" in calls[0][0][0]
    assert "SELECT count(*) FROM portal_users" in calls[1][0][0]
    assert "INSERT INTO portal_users" in calls[2][0][0]
    assert "INSERT INTO audit_log" in calls[3][0][0]
    assert calls[3][0][1][1] == "SUBMIT"
    assert calls[3][0][1][2] == "mcp:citizen:9876543210"


def test_fetch_jwks_from_portal_success():
    """Verify fetching JWKS from portal HTTP endpoint."""
    from common.auth import fetch_jwks_from_portal

    mock_resp = MagicMock()
    mock_resp.json.return_value = {"keys": [{"kid": "portal-key-1"}]}
    mock_resp.raise_for_status.return_value = None

    with patch("requests.get", return_value=mock_resp) as mock_get:
        data = fetch_jwks_from_portal()
        assert data == {"keys": [{"kid": "portal-key-1"}]}
        mock_get.assert_called_once()
        assert mock_get.call_args[0][0].endswith("/.well-known/jwks.json")


def test_fetch_jwks_db_fallback(rsa_keypair):
    """Verify fallback to oauth_keys table when portal HTTP endpoint is down."""
    from common.auth import fetch_jwks_from_portal
    from common.db import set_db_pool

    pem_bytes = rsa_keypair["priv"].private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")

    mock_pool = MagicMock()
    mock_conn = MagicMock()
    mock_cur = MagicMock()
    mock_pool.getconn.return_value = mock_conn
    mock_conn.cursor.return_value = mock_cur
    mock_pool.closed = False
    mock_cur.fetchall.return_value = [(rsa_keypair["kid"], pem_bytes)]

    set_db_pool(mock_pool)
    try:
        with patch("requests.get", side_effect=Exception("Network error")):
            data = fetch_jwks_from_portal()
            assert "keys" in data
            assert len(data["keys"]) == 1
            assert data["keys"][0]["kid"] == rsa_keypair["kid"]
    finally:
        set_db_pool(None)


