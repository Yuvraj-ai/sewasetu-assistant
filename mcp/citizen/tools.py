# -*- coding: utf-8 -*-
"""
Citizen MCP Server Tools for Sewa Setu.
Implements conversational tools for early eligibility checking, draft staging,
age proof document upload, atomic submission, status retrieval, and withdrawal.
"""

import os
import re
import base64
import logging
import contextvars
from datetime import datetime, date
from typing import Optional, List, Dict, Any

import requests

try:
    from common.config import (
        BLOCKS,
        MIN_AGE,
        SCHEME_DEADLINE,
        UPLOAD_DIR,
        ALLOWED_EXTENSIONS,
        MAX_UPLOAD_SIZE,
        SMS_GATEWAY_URL,
        now_ist,
    )
    from common.db import (
        get_db_cursor,
        parse_dob,
        age_on,
        validate_portal_rules,
        active_application,
        create_application,
        write_audit,
    )
except (ImportError, ModuleNotFoundError):
    from mcp.common.config import (
        BLOCKS,
        MIN_AGE,
        SCHEME_DEADLINE,
        UPLOAD_DIR,
        ALLOWED_EXTENSIONS,
        MAX_UPLOAD_SIZE,
        SMS_GATEWAY_URL,
        now_ist,
    )
    from mcp.common.db import (
        get_db_cursor,
        parse_dob,
        age_on,
        validate_portal_rules,
        active_application,
        create_application,
        write_audit,
    )

logger = logging.getLogger("mcp.citizen.tools")

# Context variable binding the authenticated citizen's identity for the current session/call
current_citizen_mobile: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "current_citizen_mobile", default=None
)
current_token_claims: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar(
    "current_token_claims", default=None
)


def set_citizen_context(mobile: Optional[str], claims: Optional[dict] = None) -> None:
    """Set request-scoped authenticated citizen context."""
    current_citizen_mobile.set(mobile)
    current_token_claims.set(claims)


def get_current_citizen_mobile() -> Optional[str]:
    """Retrieve the current session's authenticated citizen mobile number."""
    return current_citizen_mobile.get()


def send_sms_notification(mobile: str, text: str) -> bool:
    """Send SMS notification to applicant via SMS gateway proxy."""
    try:
        url = f"{SMS_GATEWAY_URL.rstrip('/')}/api/send"
        resp = requests.post(url, json={"to": mobile, "text": text}, timeout=5)
        return resp.status_code == 200
    except Exception as exc:
        logger.warning("Failed to send SMS to %s via gateway: %s", mobile, exc)
        return False


# ---------------------------------------------------------------------------
# Citizen MCP Tools
# ---------------------------------------------------------------------------

def check_eligibility(
    dob: str,
    block: str,
    mobile: Optional[str] = None,
) -> Dict[str, Any]:
    """Early Gatekeeper: Checks applicant eligibility before collecting sensitive details.

    Verifies:
    1. Scheme application window is open (IST clock).
    2. Date of birth format and minimum age (>= 60 years old).
    3. Block is one of the 6 official Purvanchal blocks.
    4. Authenticated citizen does not already possess an active application.
    """
    # 1. Scheme Window Check
    if now_ist() > SCHEME_DEADLINE:
        return {
            "eligible": False,
            "reason": "the application window has closed",
        }

    # 2. Date of Birth Format Check
    parsed_dob = parse_dob(dob)
    if parsed_dob is None:
        return {
            "eligible": False,
            "reason": "date of birth must be given as DD/MM/YYYY",
        }

    # 3. Minimum Age Check (>= 60 years)
    calculated_age = age_on(parsed_dob, now_ist().date())
    if calculated_age < MIN_AGE:
        return {
            "eligible": False,
            "reason": f"applicant must be {MIN_AGE} years of age or above",
            "calculated_age": calculated_age,
        }

    # 4. Block Verification
    cleaned_block = (block or "").strip()
    if cleaned_block not in BLOCKS:
        return {
            "eligible": False,
            "reason": "block must be one of: " + ", ".join(BLOCKS),
            "allowed_blocks": BLOCKS,
        }

    # 5. Active Duplicate Check (if mobile is provided or session is authenticated)
    eff_mobile = get_current_citizen_mobile() or (mobile or "").strip()
    if eff_mobile:
        try:
            with get_db_cursor(commit=False) as cur:
                existing = active_application(cur, eff_mobile)
                if existing:
                    return {
                        "eligible": False,
                        "reason": (
                            f"Application {existing[1]} ({existing[2]}) already exists for this mobile number. "
                            "A pending application can be withdrawn from the status portal if you need to apply afresh."
                        ),
                        "existing_application": {
                            "id": existing[0],
                            "application_no": existing[1],
                            "status": existing[2],
                        },
                    }
        except Exception as exc:
            logger.debug("Database duplicate check unavailable or skipped: %s", exc)

    return {
        "eligible": True,
        "reason": "Applicant meets all initial eligibility criteria.",
        "calculated_age": calculated_age,
        "block": cleaned_block,
    }


def validate_draft_application(
    applicant_name: Optional[str] = None,
    dob: Optional[str] = None,
    gender: Optional[str] = None,
    marital_status: Optional[str] = None,
    village: Optional[str] = None,
    block: Optional[str] = None,
    bank_account: Optional[str] = None,
    ifsc: Optional[str] = None,
    doc_path: Optional[str] = None,
    husband_name: Optional[str] = None,
    mobile: Optional[str] = None,
) -> Dict[str, Any]:
    """Conversational Staging: Evaluates partial application fields during conversation.

    Identifies missing required fields, catches validation errors early, and produces
    actionable guidance for the AI assistant without hallucinating requirements.
    """
    missing_fields: List[str] = []
    errors: List[str] = []

    # Mandatory field completeness check
    field_checks = [
        ("applicant_name", applicant_name),
        ("dob", dob),
        ("village", village),
        ("block", block),
        ("bank_account", bank_account),
        ("ifsc", ifsc),
        ("doc_path", doc_path),
    ]
    for field_name, field_val in field_checks:
        if not field_val or not str(field_val).strip():
            missing_fields.append(field_name)

    # Partial format validation for fields provided
    if dob and str(dob).strip():
        parsed_dob = parse_dob(dob)
        if parsed_dob is None:
            errors.append("date of birth must be given as DD/MM/YYYY")
        elif age_on(parsed_dob, now_ist().date()) < MIN_AGE:
            errors.append(f"applicant must be {MIN_AGE} years of age or above")

    if block and str(block).strip():
        if str(block).strip() not in BLOCKS:
            errors.append("block must be one of: " + ", ".join(BLOCKS))

    if bank_account and str(bank_account).strip():
        cleaned_acct = re.sub(r"[\s-]", "", str(bank_account))
        if not re.fullmatch(r"\d{9,18}", cleaned_acct):
            errors.append("bank account number must be 9 to 18 digits")

    if ifsc and str(ifsc).strip():
        cleaned_ifsc = re.sub(r"[\s-]", "", str(ifsc)).upper()
        if not re.fullmatch(r"[A-Z]{4}0[A-Z0-9]{6}", cleaned_ifsc):
            errors.append("IFSC must be 11 characters, e.g. SBIN0003077")

    if now_ist() > SCHEME_DEADLINE:
        errors.append("the application window has closed")

    is_ready = (len(missing_fields) == 0 and len(errors) == 0)

    # Determine guidance for assistant
    if errors:
        guidance = f"Help the applicant resolve the following error(s): {'; '.join(errors)}."
    elif missing_fields:
        friendly_fields = [f.replace("_", " ") for f in missing_fields]
        guidance = f"Ask the applicant to provide the following missing detail(s): {', '.join(friendly_fields)}."
    else:
        guidance = "All application fields are valid and ready. Present the structured preview to the applicant and request explicit confirmation before submitting."

    return {
        "is_ready": is_ready,
        "missing_fields": missing_fields,
        "errors": errors,
        "guidance_for_assistant": guidance,
        "draft": {
            "applicant_name": (applicant_name or "").strip(),
            "dob": (dob or "").strip(),
            "gender": (gender or "").strip(),
            "marital_status": (marital_status or "").strip(),
            "village": (village or "").strip(),
            "block": (block or "").strip(),
            "bank_account": (bank_account or "").strip(),
            "ifsc": (ifsc or "").strip().upper(),
            "doc_path": (doc_path or "").strip(),
            "husband_name": (husband_name or "").strip(),
        },
    }


def upload_age_proof(
    filename: str,
    content_base64: str,
    mobile: Optional[str] = None,
) -> Dict[str, Any]:
    """Upload and validate an age proof document (.pdf, .jpg, .jpeg, .png <= 5MB).

    Saves the file to the shared upload directory prefixed with citizen's mobile number.
    Returns doc_path for subsequent draft validation and application submission.
    """
    if not filename or not isinstance(filename, str):
        return {"success": False, "error": "A valid filename is required."}

    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED_EXTENSIONS:
        return {
            "success": False,
            "error": f"Invalid file format '.{ext}'. Allowed formats: {', '.join(sorted(ALLOWED_EXTENSIONS))}.",
        }

    try:
        content = base64.b64decode(content_base64)
    except Exception as exc:
        return {"success": False, "error": f"Invalid base64 document content: {exc}"}

    if len(content) > MAX_UPLOAD_SIZE:
        return {
            "success": False,
            "error": f"File size ({len(content)} bytes) exceeds the maximum allowed limit of 5 MB.",
        }

    eff_mobile = get_current_citizen_mobile() or (mobile or "").strip()
    safe_name = re.sub(r"[^a-zA-Z0-9_.-]", "_", os.path.basename(filename))
    if eff_mobile:
        target_name = f"{eff_mobile}_{safe_name}"
    else:
        target_name = safe_name

    target_path = os.path.join(UPLOAD_DIR, target_name)
    try:
        os.makedirs(UPLOAD_DIR, exist_ok=True)
        with open(target_path, "wb") as f:
            f.write(content)
    except Exception as exc:
        return {"success": False, "error": f"Failed to write uploaded file to disk: {exc}"}

    return {
        "success": True,
        "doc_path": target_path,
        "filename": target_name,
        "size_bytes": len(content),
        "message": f"Document uploaded successfully as {target_name}.",
    }


def submit_application(
    applicant_name: str,
    dob: str,
    village: str,
    block: str,
    bank_account: str,
    ifsc: str,
    doc_path: str,
    gender: Optional[str] = "",
    marital_status: Optional[str] = "",
    husband_name: Optional[str] = "",
    mobile: Optional[str] = None,
) -> Dict[str, Any]:
    """Atomic Submission: Validates portal rules and creates application in PostgreSQL.

    1. Enforces authenticated citizen identity (protects against cross-citizen IDOR).
    2. Executes exact validate_portal_rules().
    3. Rejects if an active application already exists for the mobile number.
    4. Inserts application row, creates status portal user, and records SUBMIT in audit_log.
    5. Dispatches SMS confirmation via gateway.
    """
    auth_mobile = get_current_citizen_mobile()
    if auth_mobile and mobile and mobile.strip() != auth_mobile:
        return {
            "success": False,
            "error": "Cross-citizen submission rejected: cannot submit application for another mobile number.",
        }

    eff_mobile = auth_mobile or (mobile or "").strip()
    if not eff_mobile:
        return {
            "success": False,
            "error": "Authenticated citizen mobile number is required to submit application.",
        }

    payload = {
        "applicant_name": applicant_name,
        "dob": dob,
        "village": village,
        "block": block,
        "bank_account": bank_account,
        "ifsc": ifsc,
        "gender": gender or "",
        "marital_status": marital_status or "",
        "husband_name": husband_name or "",
    }

    errors, cleaned = validate_portal_rules(payload, doc_path=doc_path)
    if errors:
        return {
            "success": False,
            "errors": errors,
            "error": "Validation failed: " + "; ".join(errors) + ".",
        }

    try:
        with get_db_cursor(commit=True) as cur:
            existing = active_application(cur, eff_mobile)
            if existing:
                return {
                    "success": False,
                    "error": (
                        f"Application {existing[1]} ({existing[2]}) already exists for this mobile number. "
                        "A pending application can be withdrawn from the status portal if you need to apply afresh."
                    ),
                    "existing_application": {
                        "id": existing[0],
                        "application_no": existing[1],
                        "status": existing[2],
                    },
                }
            new_id, app_no = create_application(
                cur,
                eff_mobile,
                cleaned,
                actor=f"mcp:citizen:{eff_mobile}",
            )
    except Exception as exc:
        return {
            "success": False,
            "error": f"Database error during application submission: {exc}",
        }

    # Dispatch SMS confirmation (non-fatal if SMS gateway is offline)
    sms_text = (
        f"Sewa Setu: application {app_no} received. Track at the status portal "
        f"with mobile no. and password (DOB as DDMMYYYY)."
    )
    send_sms_notification(eff_mobile, sms_text)

    return {
        "success": True,
        "application_id": new_id,
        "application_no": app_no,
        "status": "PENDING",
        "applicant_name": cleaned["applicant_name"],
        "mobile": eff_mobile,
        "message": f"Application {app_no} submitted successfully. Track status with mobile and DOB.",
    }


def get_application_status(mobile: Optional[str] = None) -> Dict[str, Any]:
    """Retrieve application status and history for the authenticated citizen."""
    eff_mobile = get_current_citizen_mobile() or (mobile or "").strip()
    if not eff_mobile:
        return {
            "success": False,
            "error": "Authentication required: no mobile number identified.",
        }

    try:
        with get_db_cursor(commit=False) as cur:
            cur.execute(
                """SELECT id, application_no, applicant_name, mobile, dob, village, block,
                          bank_account, ifsc, status, submitted_at, decided_at, decided_by
                   FROM applications
                   WHERE mobile = %s
                   ORDER BY submitted_at DESC LIMIT 1""",
                (eff_mobile,),
            )
            row = cur.fetchone()
            if not row:
                return {
                    "found": False,
                    "message": f"No application found for mobile number {eff_mobile}.",
                }

            return {
                "found": True,
                "application_id": row[0],
                "application_no": row[1],
                "applicant_name": row[2],
                "mobile": row[3],
                "dob": row[4].strftime("%d/%m/%Y") if row[4] else None,
                "village": row[5],
                "block": row[6],
                "bank_account": row[7],
                "ifsc": row[8],
                "status": row[9],
                "submitted_at": row[10].isoformat() if row[10] else None,
                "decided_at": row[11].isoformat() if row[11] else None,
                "decided_by": row[12],
            }
    except Exception as exc:
        return {
            "success": False,
            "error": f"Database error fetching application status: {exc}",
        }


def withdraw_application(
    application_id: int,
    mobile: Optional[str] = None,
) -> Dict[str, Any]:
    """Withdraw citizen's own PENDING application so they may apply afresh if needed.

    Strictly validates that the application belongs to the authenticated citizen.
    """
    eff_mobile = get_current_citizen_mobile() or (mobile or "").strip()
    if not eff_mobile:
        return {
            "success": False,
            "error": "Authentication required to withdraw application.",
        }

    try:
        with get_db_cursor(commit=True) as cur:
            # Step 1: Verify existence and ownership
            cur.execute(
                "SELECT mobile, status, application_no FROM applications WHERE id = %s",
                (application_id,),
            )
            row = cur.fetchone()
            if not row:
                return {"success": False, "error": "Application not found."}

            app_mobile, app_status, app_no = row[0], row[1], row[2]
            if app_mobile != eff_mobile:
                return {
                    "success": False,
                    "error": "Access denied: cannot withdraw another citizen's application.",
                }

            if app_status != "PENDING":
                return {
                    "success": False,
                    "error": f"Only a pending application can be withdrawn (current status: {app_status}).",
                }

            # Step 2: Atomic update to WITHDRAWN
            cur.execute(
                """UPDATE applications
                   SET status = 'WITHDRAWN', decided_at = %s, decided_by = 'APPLICANT'
                   WHERE id = %s AND mobile = %s AND status = 'PENDING'
                   RETURNING application_no""",
                (datetime.now(), application_id, eff_mobile),
            )
            updated = cur.fetchone()
            if updated:
                write_audit(cur, application_id, "WITHDRAW", f"mcp:citizen:{eff_mobile}")
                return {
                    "success": True,
                    "application_id": application_id,
                    "application_no": updated[0],
                    "status": "WITHDRAWN",
                    "message": f"Application {updated[0]} has been withdrawn. You may submit a new application.",
                }
            else:
                return {
                    "success": False,
                    "error": "Failed to withdraw application: state conflict.",
                }
    except Exception as exc:
        return {
            "success": False,
            "error": f"Database error during application withdrawal: {exc}",
        }
