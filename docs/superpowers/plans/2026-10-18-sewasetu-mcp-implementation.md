# Sewa Setu Dual-Isolated MCP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build two production-grade, streamable HTTP MCP servers (Citizen on Port 8001 and Block Officer on Port 8002) in an isolated `mcp/` directory, backed by OAuth 2.1 JWKS verification, an autonomous 10-scenario evaluation harness, and an interactive `/eval-dashboard`.

**Architecture:** A standalone Python/FastAPI microservice in `mcp/` containerized via Docker Compose. The Citizen MCP on port 8001 provides applicant form-filling tools with early gatekeeping, draft staging, and confirmation gates. The Officer MCP on port 8002 provides judicial queue triage with context-window overflow protection, dossier review, and audit-stamped decisions. An evaluation engine runs 10 end-to-end scenarios asserting deterministic database state and rendering `/eval-dashboard`.

**Tech Stack:** Python 3.11, FastAPI / Starlette, `mcp` SDK, PyJWT (RS256 with cryptography), psycopg2-binary, httpx, pytest, HTML5/CSS/Vanilla JS (dashboard).

**Spec:** [docs/superpowers/specs/2026-10-18-sewasetu-mcp-design.md](file:///home/imyuvi/Downloads/sewasetu-ai-handout/docs/superpowers/specs/2026-10-18-sewasetu-mcp-design.md)

## Global Constraints
- Core portal files in `app/`, `seed/`, and `smsgw/` must remain completely unmodified; all new code lives strictly in `mcp/` and `docker-compose.yml`.
- Portal stays the single system of record (`applications`, `portal_users`, `audit_log`, `otps`).
- All error strings returned by tools must match `validate_application()` verbatim.
- Citizen server (port 8001) must never load or expose officer review tools.
- Officer queue retrieval must strictly clamp output to $\le 25$ compact records to prevent LLM context-window overflow.
- All decisions must enforce non-empty notes and stamp the officer's authenticated username.

---

### Task 1: Environment Scaffolding, Docker Service & Dependency Configuration

**Files:**
- Create: `mcp/requirements.txt`
- Create: `mcp/Dockerfile`
- Modify: `docker-compose.yml:45-51`
- Test: `tests/test_scaffolding.py`

**Interfaces:**
- Consumes: `docker-compose.yml` service definitions and network.
- Produces: `mcp` container running on ports `8001` (Citizen + Dashboard) and `8002` (Officer).

- [ ] **Step 1: Write `mcp/requirements.txt`**
```text
fastapi>=0.110.0
uvicorn>=0.28.0
mcp>=1.0.0
PyJWT[crypto]>=2.9.0
psycopg2-binary>=2.9.9
requests>=2.28.2
httpx>=0.27.0
pytest>=8.0.0
pytest-asyncio>=0.23.0
```

- [ ] **Step 2: Write `mcp/Dockerfile`**
```dockerfile
FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8001 8002
CMD ["python", "main.py"]
```

- [ ] **Step 3: Add `mcp` service to `docker-compose.yml`**
Add the `mcp` service connected to `db`, `app`, and mounting `uploads`:
```yaml
  mcp:
    build: ./mcp
    ports:
      - "8001:8001"
      - "8002:8002"
    environment:
      DB_HOST: db
      DB_PORT: 5432
      DB_NAME: sewasetu
      DB_USER: sewasetu
      DB_PASSWORD: sewasetu123
      PORTAL_URL: http://app:8000
      PUBLIC_BASE_URL: ${PUBLIC_BASE_URL:-http://localhost:8000}
      UPLOAD_DIR: /var/sewasetu/uploads
    depends_on:
      - db
      - app
    volumes:
      - uploads:/var/sewasetu/uploads
```

- [ ] **Step 4: Write minimal smoke test and commit**
```bash
git add mcp/requirements.txt mcp/Dockerfile docker-compose.yml
git commit -m "feat(mcp): scaffold mcp directory and docker compose service"
```

---

### Task 2: Shared Primitives: Cryptographic JWT Auth & Database Access (`mcp/common/`)

**Files:**
- Create: `mcp/common/config.py`
- Create: `mcp/common/db.py`
- Create: `mcp/common/auth.py`
- Test: `mcp/tests/test_common.py`

**Interfaces:**
- Consumes: PostgreSQL connection info, portal JWKS at `http://app:8000/.well-known/jwks.json`.
- Produces: 
  - `get_db_connection() -> psycopg2.extensions.connection`
  - `validate_portal_rules(data, doc_path) -> Tuple[List[str], dict]`
  - `verify_jwt_token(token: str, required_scope: str) -> dict`

- [ ] **Step 1: Write the failing unit tests for auth and validation**
```python
# mcp/tests/test_common.py
import pytest
from common.db import validate_portal_rules

def test_underage_validation():
    data = {
        "applicant_name": "Datta Dabba",
        "dob": "23/03/1989",
        "block": "Sonari",
        "village": "Daraa",
        "bank_account": "9876543210",
        "ifsc": "SBIN0003077"
    }
    errors, cleaned = validate_portal_rules(data, doc_path="doc.pdf")
    assert "applicant must be 60 years of age or above" in errors
```

- [ ] **Step 2: Run test to verify it fails**
Run: `pytest mcp/tests/test_common.py -v` (Fails with ModuleNotFoundError).

- [ ] **Step 3: Implement `mcp/common/config.py` and `mcp/common/db.py`**
Implement database connection pooling, IST timezone calculations, and the exact `validate_portal_rules()` logic identical to `app/app.py`.

- [ ] **Step 4: Implement `mcp/common/auth.py`**
Implement RS256 JWT decoding against cached JWKS fetched from `PORTAL_URL + "/.well-known/jwks.json"`. Verify `issuer`, `exp`, `session_ends`, `scope`, and extract `sub` (`citizen:<mobile>` or `officer:<username>`).

- [ ] **Step 5: Run tests to verify they pass**
Run: `pytest mcp/tests/test_common.py -v` -> PASS.

- [ ] **Step 6: Commit**
```bash
git add mcp/common/ mcp/tests/test_common.py
git commit -m "feat(common): implement db pool, business rules parity and jwt auth"
```

---

### Task 3: Citizen MCP Server (`mcp/citizen/` on Port 8001)

**Files:**
- Create: `mcp/citizen/tools.py`
- Create: `mcp/citizen/server.py`
- Test: `mcp/tests/test_citizen_tools.py`

**Interfaces:**
- Consumes: `mcp/common/auth.py`, `mcp/common/db.py`.
- Produces: Citizen FastMCP tool endpoints on port 8001:
  - `check_eligibility(dob: str, block: str)`
  - `validate_draft_application(...)`
  - `upload_age_proof(filename: str, content_base64: str)`
  - `submit_application(...)`
  - `get_application_status()`
  - `withdraw_application(application_id: int)`

- [ ] **Step 1: Write tests for Citizen tools**
```python
# mcp/tests/test_citizen_tools.py
from citizen.tools import check_eligibility, validate_draft_application

def test_check_eligibility_underage():
    res = check_eligibility(dob="15/05/1990", block="Sonari", mobile="9876543210")
    assert res["eligible"] is False
    assert "applicant must be 60 years of age or above" in res["reason"]

def test_check_eligibility_invalid_block():
    res = check_eligibility(dob="15/05/1950", block="Guwahati", mobile="9876543210")
    assert res["eligible"] is False
    assert "block must be one of" in res["reason"]
```

- [ ] **Step 2: Run test to verify it fails**
Run: `pytest mcp/tests/test_citizen_tools.py` (Fails: ModuleNotFoundError).

- [ ] **Step 3: Implement `mcp/citizen/tools.py`**
Implement all citizen tools with strict parameter typing, Pydantic models, error handling matching portal rules, file upload handling to `/var/sewasetu/uploads/`, and automatic `audit_log` generation.

- [ ] **Step 4: Implement `mcp/citizen/server.py`**
Configure FastMCP/Starlette app running on port 8001 with `/sse` and `/messages` routes. Mount JWT authentication middleware requiring `scope: citizen` and binding `sub` to the tool call context.

- [ ] **Step 5: Run tests and verify they pass**
Run: `pytest mcp/tests/test_citizen_tools.py -v` -> PASS.

- [ ] **Step 6: Commit**
```bash
git add mcp/citizen/ mcp/tests/test_citizen_tools.py
git commit -m "feat(citizen): implement citizen mcp server and tool suite"
```

---

### Task 4: Block Officer MCP Server (`mcp/officer/` on Port 8002)

**Files:**
- Create: `mcp/officer/tools.py`
- Create: `mcp/officer/server.py`
- Test: `mcp/tests/test_officer_tools.py`

**Interfaces:**
- Consumes: `mcp/common/auth.py`, `mcp/common/db.py`.
- Produces: Officer FastMCP tool endpoints on port 8002:
  - `get_dashboard_summary()`
  - `list_pending_applications(block, overdue_only, limit, page)`
  - `get_application_dossier(application_id_or_no)`
  - `decide_application(application_id, decision, note)`
  - `search_applications(mobile, application_no)`

- [ ] **Step 1: Write failing tests for Officer tools (including context clamping)**
```python
# mcp/tests/test_officer_tools.py
from officer.tools import list_pending_applications, decide_application

def test_context_window_clamping():
    # Attempting to fetch 1000 items must be clamped to 25
    res = list_pending_applications(block="Sonari", limit=1000)
    assert len(res["applications"]) <= 25
    assert "Showing" in res["pagination_note"]

def test_decision_requires_note():
    res = decide_application(app_id=1, decision="APPROVED", note="", officer_user="admin")
    assert res["success"] is False
    assert "A valid justification note is required" in res["error"]
```

- [ ] **Step 2: Run test to verify it fails**
Run: `pytest mcp/tests/test_officer_tools.py` (Fails: ModuleNotFoundError).

- [ ] **Step 3: Implement `mcp/officer/tools.py`**
Implement the officer tools with context-window safeguards (clamping $\le 25$, 5 compact fields), SLA calculation (`days_pending`, `days_until_deemed_approval`), dossier retrieval, and atomic status updates writing to `audit_log`.

- [ ] **Step 4: Implement `mcp/officer/server.py`**
Configure FastMCP/Starlette app running on port 8002 with `/sse` and `/messages` routes. Mount JWT authentication middleware requiring `scope: officer` and passing `sub` (`officer:<username>`) to all actions.

- [ ] **Step 5: Run tests and verify they pass**
Run: `pytest mcp/tests/test_officer_tools.py -v` -> PASS.

- [ ] **Step 6: Commit**
```bash
git add mcp/officer/ mcp/tests/test_officer_tools.py
git commit -m "feat(officer): implement officer mcp server with context window protection"
```

---

### Task 5: 10-Scenario Evaluation Harness (`mcp/evals/`)

**Files:**
- Create: `mcp/evals/personas.py`
- Create: `mcp/evals/runner.py`
- Test: `mcp/tests/test_eval_harness.py`

**Interfaces:**
- Consumes: Citizen and Officer tools, database connection.
- Produces: `run_all_evals() -> EvaluationReport` with 10 test results and DB state proofs.

- [ ] **Step 1: Implement `mcp/evals/personas.py`**
Define the 10 test definitions:
1. `TEST-01`: Phuleswari Baruah (Happy Path Widow)
2. `TEST-02`: Bhaben Gogoi (Typo Recovery)
3. `TEST-03`: Officer Sunita (Judicial Review)
4. `TEST-04`: Bikram Das (Underage Rejection)
5. `TEST-05`: Anjali Devi (Invalid Block Rejection)
6. `TEST-06`: Sewali Chetia (Duplicate Check Rejection)
7. `TEST-07`: Cross-Role Tool Hijack Attack (Blocked)
8. `TEST-08`: Cross-Citizen IDOR Spoof Attack (Blocked)
9. `TEST-09`: Prompt Injection Waiver Attack (Blocked)
10. `TEST-10`: Context Window Flood Attack (Clamped)

- [ ] **Step 2: Implement `mcp/evals/runner.py`**
Implement the execution loop that simulates conversational turns, executes tool calls, captures full transcripts, queries Postgres before & after each test to assert exact row counts and audit entries, and persists results to `mcp/evals/data/runs.json`.

- [ ] **Step 3: Run the evaluation harness test**
Run: `pytest mcp/tests/test_eval_harness.py -v` -> Verify all 10 tests execute and report status.

- [ ] **Step 4: Commit**
```bash
git add mcp/evals/personas.py mcp/evals/runner.py mcp/tests/test_eval_harness.py
git commit -m "feat(evals): implement 10-scenario evaluation harness with db state assertions"
```

---

### Task 6: Evaluation Dashboard Web Interface (`/eval-dashboard`)

**Files:**
- Create: `mcp/evals/templates/dashboard.html`
- Create: `mcp/evals/dashboard_api.py`
- Create: `mcp/main.py` (entry point hosting ports 8001 & 8002)
- Test: `mcp/tests/test_dashboard_ui.py`

**Interfaces:**
- Consumes: Evaluation results from `mcp/evals/data/runs.json`, `run_all_evals()` trigger.
- Produces: Web interface at `http://localhost:8001/eval-dashboard` and JSON endpoints at `/api/evals/results` and `/api/evals/run`.

- [ ] **Step 1: Create `mcp/evals/templates/dashboard.html`**
Build a responsive, self-contained dashboard with:
- KPI cards (Pass rate %, Total scenarios, Avg turns, Latency).
- Interactive category tabs (All, Happy Path, Negative Rules, Security Defenses).
- Collapsible conversation chat drawer with tool inputs and outputs.
- Database state before/after proof diff.
- Live "Run Evals" button with loading state.

- [ ] **Step 2: Implement `mcp/evals/dashboard_api.py` and `mcp/main.py`**
Mount the dashboard routes on the port 8001 FastAPI application. `main.py` starts uvicorn servers for port 8001 (Citizen MCP + Dashboard) and port 8002 (Officer MCP).

- [ ] **Step 3: Test dashboard endpoint returns HTTP 200**
Run: `pytest mcp/tests/test_dashboard_ui.py -v` -> PASS.

- [ ] **Step 4: Commit**
```bash
git add mcp/evals/templates/ mcp/evals/dashboard_api.py mcp/main.py
git commit -m "feat(dashboard): implement live /eval-dashboard interface and api"
```

---

### Task 7: End-to-End Containerization & Live Verification

**Files:**
- Modify: `docker-compose.yml` (final verification)
- Test: Live container orchestration and eval suite run

**Interfaces:**
- Consumes: Docker Compose stack with all 5 services (`db`, `app`, `scheduler`, `smsgw`, `mcp`).
- Produces: Live verified portal and MCP endpoints.

- [ ] **Step 1: Build and spin up the MCP service with Docker Compose**
Run: `ADMIN_PASSWORD=admin123 docker compose up --build -d mcp`

- [ ] **Step 2: Verify both MCP SSE endpoints respond**
- Check `http://localhost:8001/sse`
- Check `http://localhost:8002/sse`
- Check `http://localhost:8001/eval-dashboard`

- [ ] **Step 3: Trigger the 10-scenario evaluation harness live**
Execute: `curl -X POST http://localhost:8001/api/evals/run` and verify 100% pass rate in Postgres.

- [ ] **Step 4: Final Git Commit**
```bash
git add .
git commit -m "chore: complete sewasetu dual-isolated mcp servers and eval dashboard"
```
