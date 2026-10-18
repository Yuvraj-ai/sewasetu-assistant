# -*- coding: utf-8 -*-
"""
Database connection pool and central portal business rules for Sewa Setu MCP subsystems.
Maintains 100% parity with app/app.py logic and database operations.
"""

import re
import random
import hashlib
from typing import Tuple, List, Optional, Any
from datetime import datetime, date
from contextlib import contextmanager

import psycopg2
from psycopg2 import pool

from common.config import (
    DB_HOST,
    DB_PORT,
    DB_NAME,
    DB_USER,
    DB_PASSWORD,
    DB_POOL_MIN_CONN,
    DB_POOL_MAX_CONN,
    BLOCKS,
    MIN_AGE,
    SCHEME_DEADLINE,
    ACTIVE_STATUSES,
    now_ist,
)

_db_pool: Optional[pool.ThreadedConnectionPool] = None


def init_db_pool(
    minconn: Optional[int] = None,
    maxconn: Optional[int] = None,
    host: Optional[str] = None,
    port: Optional[int] = None,
    dbname: Optional[str] = None,
    user: Optional[str] = None,
    password: Optional[str] = None,
) -> pool.ThreadedConnectionPool:
    """Initialize the threaded PostgreSQL connection pool."""
    global _db_pool
    if _db_pool is not None and not _db_pool.closed:
        return _db_pool

    _db_pool = pool.ThreadedConnectionPool(
        minconn=minconn or DB_POOL_MIN_CONN,
        maxconn=maxconn or DB_POOL_MAX_CONN,
        host=host or DB_HOST,
        port=port or DB_PORT,
        dbname=dbname or DB_NAME,
        user=user or DB_USER,
        password=password or DB_PASSWORD,
    )
    return _db_pool


def set_db_pool(custom_pool: Optional[pool.ThreadedConnectionPool]) -> None:
    """Explicitly set or mock the connection pool."""
    global _db_pool
    _db_pool = custom_pool


def get_db_connection() -> psycopg2.extensions.connection:
    """Get a database connection from the pool.

    The caller is responsible for releasing it via release_db_connection().
    """
    global _db_pool
    if _db_pool is None or _db_pool.closed:
        init_db_pool()
    return _db_pool.getconn()


def release_db_connection(conn: psycopg2.extensions.connection) -> None:
    """Return a database connection to the pool."""
    global _db_pool
    if _db_pool is not None and not _db_pool.closed:
        _db_pool.putconn(conn)
    else:
        conn.close()


def close_db_pool() -> None:
    """Close all connections and terminate the pool."""
    global _db_pool
    if _db_pool is not None:
        try:
            _db_pool.closeall()
        finally:
            _db_pool = None


@contextmanager
def get_db_cursor(commit: bool = False):
    """Context manager for acquiring a pooled connection and cursor safely."""
    conn = get_db_connection()
    try:
        cur = conn.cursor()
        try:
            yield cur
            if commit:
                conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()
    finally:
        release_db_connection(conn)


# ---------------------------------------------------------------------------
# Scheme rules: verbatim parity with app/app.py
# ---------------------------------------------------------------------------

def sanitize(value: Any, maxlen: int = 100) -> str:
    """Trim whitespace and cap at column width, counting characters not bytes."""
    if value is None:
        return ""
    return str(value).strip()[:maxlen]


def hash_password(p: str) -> str:
    """SHA-256 hash for portal user passwords."""
    return hashlib.sha256(p.encode("utf-8")).hexdigest()


def new_application_no() -> str:
    """Generate official application number matching portal pattern: SSP + 2-digit year + 6 random digits."""
    return "SSP" + datetime.now().strftime("%y") + str(random.randint(100000, 999999))


def parse_dob(raw: Optional[str]) -> Optional[date]:
    """Parse date of birth in DD/MM/YYYY format."""
    try:
        return datetime.strptime((raw or "").strip(), "%d/%m/%Y").date()
    except ValueError:
        return None


def age_on(dob: date, on: date) -> int:
    """Calculate age on given date."""
    return on.year - dob.year - ((on.month, on.day) < (dob.month, dob.day))


def validate_portal_rules(data: dict, doc_path: Optional[str] = None) -> Tuple[List[str], dict]:
    """Validate a complete application against the portal's single source of truth.

    Returns (errors, cleaned) where:
    - errors: list of plain-language violation messages (empty if valid)
    - cleaned: normalized dictionary matching DB schema columns ready for insertion
    """
    if doc_path is None:
        doc_path = data.get("doc_path") or ""

    errors = []
    cleaned = {
        "applicant_name": sanitize(data.get("applicant_name")),
        "village": (data.get("village") or "").strip(),
        "block": (data.get("block") or "").strip(),
        "gender": data.get("gender") or "",
        "marital_status": data.get("marital_status") or "",
        "husband_name": (data.get("husband_name") or "").strip(),
        "husband_employer": "",  # no longer collected per dept. circular
        "bank_account": re.sub(r"[\s-]", "", data.get("bank_account") or ""),
        "ifsc": re.sub(r"[\s-]", "", (data.get("ifsc") or "")).upper(),
        "doc_path": doc_path or "",
        "dob": None,
    }

    for label, key in (
        ("full name", "applicant_name"),
        ("village", "village"),
        ("block", "block"),
        ("bank account", "bank_account"),
    ):
        if not cleaned[key]:
            errors.append("%s is required" % label)

    if cleaned["block"] and cleaned["block"] not in BLOCKS:
        errors.append("block must be one of: " + ", ".join(BLOCKS))

    if cleaned["bank_account"] and not re.fullmatch(r"\d{9,18}", cleaned["bank_account"]):
        errors.append("bank account number must be 9 to 18 digits")

    if cleaned["ifsc"] and not re.fullmatch(r"[A-Z]{4}0[A-Z0-9]{6}", cleaned["ifsc"]):
        errors.append("IFSC must be 11 characters, e.g. SBIN0003077")

    dob = parse_dob(data.get("dob"))
    if dob is None:
        errors.append("date of birth must be given as DD/MM/YYYY")
    else:
        cleaned["dob"] = dob
        if age_on(dob, now_ist().date()) < MIN_AGE:
            errors.append("applicant must be %d years of age or above" % MIN_AGE)

    if not cleaned["doc_path"]:
        errors.append("age proof document is required")

    if now_ist() > SCHEME_DEADLINE:
        errors.append("the application window has closed")

    return errors, cleaned


# Alias for app.py compatibility
validate_application = validate_portal_rules


def active_application(cur, mobile: str) -> Optional[Tuple[Any, ...]]:
    """Query the applicant's current live application, if any.
    Returns (id, application_no, status) or None.
    """
    cur.execute(
        "SELECT id, application_no, status FROM applications "
        "WHERE mobile = %s AND status IN %s "
        "ORDER BY submitted_at DESC LIMIT 1",
        (mobile, ACTIVE_STATUSES),
    )
    return cur.fetchone()


def write_audit(cur, app_id: int, action: str, actor: str, note: str = "") -> None:
    """Record an audit trail event in audit_log."""
    cur.execute(
        "INSERT INTO audit_log (application_id, action, actor, note, at) "
        "VALUES (%s, %s, %s, %s, %s)",
        (app_id, action, actor, note, datetime.now()),
    )


def create_application(
    cur,
    mobile: str,
    cleaned: dict,
    actor: Optional[str] = None,
) -> Tuple[int, str]:
    """Insert a validated application; ensure the status-portal account exists.

    The caller commits. Returns (id, application_no).
    """
    app_no = new_application_no()
    cur.execute(
        """INSERT INTO applications
           (application_no, applicant_name, mobile, dob, gender, marital_status,
            husband_name, husband_employer, village, block, bank_account, ifsc,
            doc_path, status, submitted_at)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'PENDING',%s)
           RETURNING id""",
        (
            app_no,
            cleaned["applicant_name"],
            mobile,
            cleaned["dob"],
            cleaned.get("gender") or "",
            cleaned.get("marital_status") or "",
            cleaned.get("husband_name") or "",
            cleaned.get("husband_employer") or "",
            cleaned["village"],
            cleaned["block"],
            cleaned["bank_account"],
            cleaned["ifsc"],
            cleaned["doc_path"],
            datetime.now(),
        ),
    )
    new_id = cur.fetchone()[0]

    # Status portal account: password is DOB as DDMMYYYY per dept. circular
    portal_pass = cleaned["dob"].strftime("%d%m%Y")
    cur.execute("SELECT count(*) FROM portal_users WHERE mobile = %s", (mobile,))
    if cur.fetchone()[0] == 0:
        cur.execute(
            "INSERT INTO portal_users (mobile, password_hash) VALUES (%s,%s)",
            (mobile, hash_password(portal_pass)),
        )

    audit_actor = actor or f"mcp:citizen:{mobile}"
    write_audit(cur, new_id, "SUBMIT", audit_actor)
    return new_id, app_no
