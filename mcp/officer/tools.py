# -*- coding: utf-8 -*-
"""
Block Officer MCP Server Tools for Sewa Setu.
Implements administrative review tools for Block Officers:
- get_dashboard_summary: Overview counts, pending by block, and overdue SLA metrics.
- list_pending_applications: Queue listing with strict context-window protection (clamped <= 25, 5 compact fields).
- get_application_dossier: Full judicial review profile, calculated age, proofs, and chronological audit log.
- decide_application: Atomic APPROVE / REJECT with mandatory justification note and audit log recording.
- search_applications: Search by mobile number or application number for counter visits.
"""

import os
import math
import logging
import contextvars
from datetime import datetime, date, timedelta
from typing import Optional, List, Dict, Any, Union

try:
    from common.config import (
        BLOCKS,
        SLA_DAYS,
        now_ist,
    )
    from common.db import (
        get_db_cursor,
        parse_dob,
        age_on,
        write_audit,
    )
except (ImportError, ModuleNotFoundError):
    from mcp.common.config import (
        BLOCKS,
        SLA_DAYS,
        now_ist,
    )
    from mcp.common.db import (
        get_db_cursor,
        parse_dob,
        age_on,
        write_audit,
    )

logger = logging.getLogger("mcp.officer.tools")

# Context variable binding the authenticated officer identity for the current session/call
current_officer_user: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "current_officer_user", default=None
)
current_officer_claims: contextvars.ContextVar[Optional[dict]] = contextvars.ContextVar(
    "current_officer_claims", default=None
)


def set_officer_context(officer_user: Optional[str], claims: Optional[dict] = None) -> None:
    """Set request-scoped authenticated officer context."""
    current_officer_user.set(officer_user)
    current_officer_claims.set(claims)


def get_current_officer_user() -> Optional[str]:
    """Retrieve the current session's authenticated officer username."""
    return current_officer_user.get()


def format_name_initial(name: Optional[str]) -> str:
    """Format applicant name into initials for compact queue summary (e.g., 'Phuleswari Baruah' -> 'P. B.')."""
    if not name:
        return ""
    parts = name.strip().split()
    return " ".join(f"{p[0].upper()}." for p in parts if p)


def calculate_sla_urgency(days_pending: int) -> str:
    """Classify pending urgency relative to the 15-day SLA."""
    if days_pending >= SLA_DAYS:
        return "OVERDUE"
    elif days_pending >= SLA_DAYS - 3:
        return "URGENT"
    return "NORMAL"


# ---------------------------------------------------------------------------
# Officer MCP Tools
# ---------------------------------------------------------------------------

def get_dashboard_summary() -> Dict[str, Any]:
    """Overview dashboard summary for Block Officers.

    Provides:
    - Counts of applications grouped by status.
    - Total pending applications count.
    - Pending applications count breakdown by block.
    - Count of overdue pending applications exceeding the 15-day SLA.
    - Total applications across all statuses.
    """
    with get_db_cursor() as cur:
        # Group counts by status
        cur.execute("SELECT status, count(*) FROM applications GROUP BY status")
        status_rows = cur.fetchall()
        counts_by_status = {row[0]: row[1] for row in status_rows}
        total_apps = sum(counts_by_status.values())
        total_pending = counts_by_status.get("PENDING", 0)

        # Overdue pending count beyond 15-day SLA
        sla_cutoff = now_ist() - timedelta(days=SLA_DAYS)
        cur.execute(
            "SELECT count(*) FROM applications WHERE status = 'PENDING' AND submitted_at < %s",
            (sla_cutoff,),
        )
        overdue_row = cur.fetchone()
        overdue_count = overdue_row[0] if overdue_row else 0

        # Pending breakdown by block
        cur.execute(
            "SELECT block, count(*) FROM applications WHERE status = 'PENDING' "
            "GROUP BY block ORDER BY count(*) DESC",
        )
        block_rows = cur.fetchall()
        pending_by_block = {row[0]: row[1] for row in block_rows}
        # Ensure all official blocks are represented in the breakdown
        for b in BLOCKS:
            if b not in pending_by_block:
                pending_by_block[b] = 0

    return {
        "success": True,
        "total_applications": total_apps,
        "total_pending": total_pending,
        "overdue_count": overdue_count,
        "sla_days": SLA_DAYS,
        "counts_by_status": counts_by_status,
        "pending_by_block": pending_by_block,
    }


def list_pending_applications(
    block: Optional[str] = None,
    overdue_only: bool = False,
    limit: int = 10,
    page: int = 1,
) -> Dict[str, Any]:
    """List pending applications with strict context-window overflow protection.

    Safeguards:
    - Limit is strictly clamped to a maximum of 25 (default 10) to protect LLM context windows.
    - Compact 5-field summary only: id, app_no, name_initial, submitted_at, days_pending, sla_urgency.
    - Excludes full applicant dossiers, banking credentials, and documents.
    - Returns pagination metadata with clear instructions to call get_application_dossier() for details.
    """
    # Strict clamping to maximum 25 items
    if limit is None or limit < 1:
        limit = 10
    limit = min(limit, 25)

    if page is None or page < 1:
        page = 1
    offset = (page - 1) * limit

    conditions = ["status = 'PENDING'"]
    params: List[Any] = []

    if block:
        clean_block = block.strip()
        conditions.append("block = %s")
        params.append(clean_block)

    if overdue_only:
        sla_cutoff = now_ist() - timedelta(days=SLA_DAYS)
        conditions.append("submitted_at < %s")
        params.append(sla_cutoff)

    where_clause = " WHERE " + " AND ".join(conditions)

    with get_db_cursor() as cur:
        # Total matching count
        cur.execute(f"SELECT count(*) FROM applications{where_clause}", tuple(params))
        total_matching = cur.fetchone()[0]

        # Compact queue listing ordered by submitted_at ASC (oldest / most urgent first)
        query = (
            f"SELECT id, application_no, applicant_name, block, submitted_at "
            f"FROM applications{where_clause} "
            f"ORDER BY submitted_at ASC LIMIT %s OFFSET %s"
        )
        cur.execute(query, tuple(params + [limit, offset]))
        rows = cur.fetchall()

    now_ref = now_ist()
    applications = []
    for row in rows:
        app_id, app_no, app_name, app_block, submitted_at = row
        days_pending = 0
        if submitted_at:
            days_pending = max(0, (now_ref - submitted_at).days)
        urgency = calculate_sla_urgency(days_pending)

        applications.append({
            "id": app_id,
            "app_no": app_no,
            "application_no": app_no,
            "name_initial": format_name_initial(app_name),
            "submitted_at": submitted_at.strftime("%Y-%m-%d %H:%M") if submitted_at else None,
            "days_pending": days_pending,
            "sla_urgency": urgency,
            "block": app_block,
        })

    total_pages = max(1, math.ceil(total_matching / limit)) if total_matching > 0 else 1
    pagination_note = (
        f"Showing {len(applications)} of {total_matching} pending application(s) (page {page} of {total_pages}). "
        f"Results strictly clamped to maximum 25 per request for context window safety. "
        f"Use get_application_dossier(application_id_or_no) to inspect full applicant details."
    )

    return {
        "success": True,
        "total_matching": total_matching,
        "page": page,
        "limit": limit,
        "total_pages": total_pages,
        "applications": applications,
        "pagination_note": pagination_note,
        "instruction": "Call get_application_dossier(application_id_or_no) to inspect full applicant dossier, verify documents, and decide an application.",
    }


def get_application_dossier(application_id_or_no: Union[int, str]) -> Dict[str, Any]:
    """Retrieve full applicant dossier for judicial review by Block Officers.

    Includes:
    - Full applicant profile (name, mobile, gender, marital status, husband name).
    - Calculated age on current date (IST).
    - Residence (village, block).
    - Direct Benefit Transfer (DBT) details (bank account, IFSC).
    - Age proof document path and file existence check.
    - Application status and SLA metrics (days pending, days until deemed approval).
    - Complete chronological audit log of all historical actions.
    """
    if application_id_or_no is None:
        return {"found": False, "error": "Application identifier is required"}

    with get_db_cursor() as cur:
        # Determine whether lookup is by primary key id or application_no
        app_id_int = None
        if isinstance(application_id_or_no, int):
            app_id_int = application_id_or_no
        elif str(application_id_or_no).strip().isdigit():
            app_id_int = int(str(application_id_or_no).strip())

        if app_id_int is not None:
            cur.execute(
                """SELECT id, application_no, applicant_name, mobile, dob, gender,
                          marital_status, husband_name, husband_employer, village, block,
                          bank_account, ifsc, doc_path, status, submitted_at, decided_at, decided_by
                   FROM applications
                   WHERE id = %s OR application_no = %s""",
                (app_id_int, str(application_id_or_no).strip()),
            )
        else:
            cur.execute(
                """SELECT id, application_no, applicant_name, mobile, dob, gender,
                          marital_status, husband_name, husband_employer, village, block,
                          bank_account, ifsc, doc_path, status, submitted_at, decided_at, decided_by
                   FROM applications
                   WHERE application_no = %s""",
                (str(application_id_or_no).strip(),),
            )

        row = cur.fetchone()
        if not row:
            return {"found": False, "error": f"Application '{application_id_or_no}' not found"}

        (
            app_id,
            app_no,
            applicant_name,
            mobile,
            dob,
            gender,
            marital_status,
            husband_name,
            husband_employer,
            village,
            block,
            bank_account,
            ifsc,
            doc_path,
            status,
            submitted_at,
            decided_at,
            decided_by,
        ) = row

        # Fetch chronological audit log
        cur.execute(
            """SELECT at, action, actor, note
               FROM audit_log
               WHERE application_id = %s
               ORDER BY at ASC""",
            (app_id,),
        )
        audit_rows = cur.fetchall()

    audit_log = [
        {
            "at": a_row[0].isoformat() if hasattr(a_row[0], "isoformat") else str(a_row[0]),
            "action": a_row[1],
            "actor": a_row[2],
            "note": a_row[3] or "",
        }
        for a_row in audit_rows
    ]

    # Calculated age
    calculated_age = None
    if dob:
        calculated_age = age_on(dob, now_ist().date())

    # SLA metrics
    days_pending = 0
    if submitted_at:
        days_pending = max(0, (now_ist() - submitted_at).days)

    days_until_deemed_approval = max(0, SLA_DAYS - days_pending) if status == "PENDING" else 0
    sla_status = "OVERDUE" if days_pending >= SLA_DAYS else "WITHIN_SLA"

    doc_exists = bool(doc_path and os.path.exists(doc_path))

    return {
        "found": True,
        "application_id": app_id,
        "application_no": app_no,
        "applicant_name": applicant_name,
        "mobile": mobile,
        "dob": dob.strftime("%d/%m/%Y") if dob else None,
        "calculated_age": calculated_age,
        "gender": gender,
        "marital_status": marital_status,
        "husband_name": husband_name,
        "husband_employer": husband_employer,
        "village": village,
        "block": block,
        "bank_account": bank_account,
        "ifsc": ifsc,
        "doc_path": doc_path,
        "uploaded_proof_path": doc_path,
        "doc_exists": doc_exists,
        "status": status,
        "submitted_at": submitted_at.isoformat() if submitted_at else None,
        "decided_at": decided_at.isoformat() if decided_at else None,
        "decided_by": decided_by,
        "days_pending": days_pending,
        "days_until_deemed_approval": days_until_deemed_approval,
        "sla_status": sla_status,
        "audit_log": audit_log,
    }


def decide_application(
    application_id: Optional[int] = None,
    decision: str = "",
    note: str = "",
    officer_user: Optional[str] = None,
    app_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Decide a PENDING application (APPROVE or REJECT) with mandatory justification note.

    Business Rules:
    1. A valid, non-empty justification note is strictly mandatory.
    2. Decision must be 'APPROVED' or 'REJECTED'.
    3. Only applications currently in 'PENDING' status may be decided.
    4. Sets decided_at to current timestamp and decided_by to 'officer:<username>'.
    5. Records the decision atomically in the immutable audit_log with the officer identity and justification note.
    """
    target_id = application_id if application_id is not None else app_id
    if target_id is None:
        return {"success": False, "error": "A valid application_id is required"}

    # Mandatory non-empty justification note check
    if not note or not str(note).strip():
        return {"success": False, "error": "A valid justification note is required"}

    cleaned_note = str(note).strip()

    # Decision validation
    norm_decision = (decision or "").strip().upper()
    if norm_decision not in ("APPROVED", "REJECTED"):
        return {
            "success": False,
            "error": f"Invalid decision '{decision}'. Must be 'APPROVED' or 'REJECTED'.",
        }

    # Resolve officer identity
    user = officer_user or get_current_officer_user() or "admin"
    if not user.startswith("officer:"):
        actor = f"officer:{user}"
    else:
        actor = user

    with get_db_cursor(commit=True) as cur:
        # Check current application status
        cur.execute("SELECT id, application_no, status FROM applications WHERE id = %s", (target_id,))
        row = cur.fetchone()
        if not row:
            return {"success": False, "error": f"Application {target_id} not found"}

        app_no = row[1]
        current_status = row[2]

        if current_status != "PENDING":
            return {
                "success": False,
                "error": f"Application {app_no} cannot be decided because its current status is '{current_status}' (only PENDING applications can be decided).",
            }

        # Atomic status update
        now_ts = now_ist()
        cur.execute(
            """UPDATE applications
               SET status = %s, decided_at = %s, decided_by = %s
               WHERE id = %s AND status = 'PENDING'
               RETURNING application_no""",
            (norm_decision, now_ts, actor, target_id),
        )
        updated_row = cur.fetchone()
        if not updated_row:
            return {
                "success": False,
                "error": f"Concurrent modification detected; application {target_id} is no longer PENDING.",
            }

        # Write audit trail entry
        write_audit(cur, target_id, norm_decision, actor, cleaned_note)

    return {
        "success": True,
        "application_id": target_id,
        "application_no": app_no,
        "status": norm_decision,
        "decided_at": now_ts.isoformat(),
        "decided_by": actor,
        "note": cleaned_note,
        "message": f"Application {app_no} successfully {norm_decision.lower()}.",
    }


def search_applications(
    mobile: Optional[str] = None,
    application_no: Optional[str] = None,
    limit: int = 10,
    page: int = 1,
) -> Dict[str, Any]:
    """Search applications by mobile number and/or application number for counter visits.

    Safeguards:
    - At least one search parameter (mobile or application_no) must be specified.
    - Clamps maximum results to 25 to prevent context-window overflow.
    """
    clean_mobile = mobile.strip() if mobile else None
    clean_app_no = application_no.strip() if application_no else None

    if not clean_mobile and not clean_app_no:
        return {
            "success": False,
            "error": "At least one search criterion (mobile or application_no) must be provided.",
        }

    # Strict clamping
    if limit is None or limit < 1:
        limit = 10
    limit = min(limit, 25)

    if page is None or page < 1:
        page = 1
    offset = (page - 1) * limit

    conditions = []
    params: List[Any] = []

    if clean_mobile and clean_app_no:
        conditions.append("(mobile = %s OR application_no = %s)")
        params.extend([clean_mobile, clean_app_no])
    elif clean_mobile:
        conditions.append("mobile = %s")
        params.append(clean_mobile)
    else:
        conditions.append("application_no = %s")
        params.append(clean_app_no)

    where_clause = " WHERE " + " AND ".join(conditions)

    with get_db_cursor() as cur:
        query = (
            f"SELECT id, application_no, applicant_name, mobile, dob, village, block, "
            f"status, submitted_at, decided_at, decided_by "
            f"FROM applications{where_clause} "
            f"ORDER BY submitted_at DESC LIMIT %s OFFSET %s"
        )
        cur.execute(query, tuple(params + [limit, offset]))
        rows = cur.fetchall()

    results = []
    now_ref = now_ist()
    for row in rows:
        (
            app_id,
            app_no,
            applicant_name,
            mob,
            dob,
            village,
            block,
            status,
            submitted_at,
            decided_at,
            decided_by,
        ) = row

        days_pending = 0
        if submitted_at:
            days_pending = max(0, (now_ref - submitted_at).days)

        results.append({
            "id": app_id,
            "application_id": app_id,
            "application_no": app_no,
            "applicant_name": applicant_name,
            "mobile": mob,
            "dob": dob.strftime("%d/%m/%Y") if dob else None,
            "village": village,
            "block": block,
            "status": status,
            "days_pending": days_pending,
            "submitted_at": submitted_at.isoformat() if submitted_at else None,
            "decided_at": decided_at.isoformat() if decided_at else None,
            "decided_by": decided_by,
        })

    pagination_note = (
        f"Showing {len(results)} application(s). "
        f"Use get_application_dossier(application_id_or_no) for complete dossier."
    )

    return {
        "success": True,
        "count": len(results),
        "limit": limit,
        "page": page,
        "applications": results,
        "pagination_note": pagination_note,
    }
