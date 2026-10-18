# -*- coding: utf-8 -*-
"""
Shared environment configuration and scheme constants for Sewa Setu MCP subsystems.
"""

import os
from datetime import datetime
from zoneinfo import ZoneInfo

# Indian Standard Time (Portal Clock)
IST = ZoneInfo("Asia/Kolkata")


def now_ist() -> datetime:
    """The portal's clock is Indian Standard Time regardless of where the server runs."""
    return datetime.now(IST).replace(tzinfo=None)


# Database Configuration
_DATABASE_URL = os.environ.get("DATABASE_URL")
if _DATABASE_URL:
    from urllib.parse import urlparse
    _parsed = urlparse(_DATABASE_URL)
    DB_HOST = _parsed.hostname or os.environ.get("DB_HOST", "db")
    DB_PORT = _parsed.port or int(os.environ.get("DB_PORT", "5432"))
    DB_NAME = (_parsed.path or "").lstrip("/") or os.environ.get("DB_NAME", "sewasetu")
    DB_USER = _parsed.username or os.environ.get("DB_USER", "sewasetu")
    DB_PASSWORD = _parsed.password or os.environ.get("DB_PASSWORD", "sewasetu123")
else:
    DB_HOST = os.environ.get("DB_HOST", "db")
    DB_PORT = int(os.environ.get("DB_PORT", "5432"))
    DB_NAME = os.environ.get("DB_NAME", "sewasetu")
    DB_USER = os.environ.get("DB_USER", "sewasetu")
    DB_PASSWORD = os.environ.get("DB_PASSWORD", "sewasetu123")

DB_POOL_MIN_CONN = int(os.environ.get("DB_POOL_MIN_CONN", "1"))
DB_POOL_MAX_CONN = int(os.environ.get("DB_POOL_MAX_CONN", "10"))

# Service URLs
PORTAL_URL = os.environ.get("PORTAL_URL", "http://app:8000").rstrip("/")
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")
SMS_GATEWAY_URL = os.environ.get("SMS_GATEWAY_URL", "http://smsgw:8025").rstrip("/")

# File Storage
UPLOAD_DIR = os.environ.get("UPLOAD_DIR", "/var/sewasetu/uploads")
ALLOWED_EXTENSIONS = {"pdf", "jpg", "jpeg", "png"}
MAX_UPLOAD_SIZE = 5 * 1024 * 1024  # 5 MB

# Scheme Rules & Boundaries (verbatim parity with app/app.py)
SCHEME_DEADLINE_RAW = os.environ.get("SCHEME_DEADLINE", "2026-10-31 23:59")
try:
    SCHEME_DEADLINE = datetime.strptime(SCHEME_DEADLINE_RAW, "%Y-%m-%d %H:%M")
except ValueError:
    SCHEME_DEADLINE = datetime(2026, 10, 31, 23, 59)

MIN_AGE = int(os.environ.get("MIN_AGE", "60"))
SLA_DAYS = int(os.environ.get("SLA_DAYS", "15"))

BLOCKS = [
    "Sonari",
    "Rajapara",
    "Dhemaji Pathar",
    "Borgaon",
    "Namti",
    "Khelua",
]

# Active statuses where an applicant may only hold at most one application.
ACTIVE_STATUSES = ("PENDING", "APPROVED", "DEEMED_APPROVED")

# Allowed JWT Issuers
ALLOWED_ISSUERS = {
    PORTAL_URL,
    PUBLIC_BASE_URL,
    "http://localhost:8000",
    "http://app:8000",
}
