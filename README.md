# Sewa Setu — Old Age Pension Portal & Dual MCP AI Ecosystem

Department of Social Welfare, Government of Purvanchal (Assam).  
Candidate Implementation for the Sewa Setu AI Engineering Assessment.

---

## 1. Quick Navigation & Reviewer Directory Map

To help reviewers navigate the repository quickly, here is what is located where:

```text
sewasetu-ai-handout/
├── app/                        # Official Flask Pension Portal & OAuth 2.1 Server (:8000)
│   ├── app.py                  # Core portal logic, validation rules, status tracking, admin review
│   ├── oauth.py                # RFC 8414 / RFC 7591 OAuth 2.1 authorization server & token minting
│   ├── schema.sql              # PostgreSQL DDL (applications, audit_log, portal_users, oauth_*)
│   └── templates/              # HTML templates (includes new Citizen & Officer AI adverts)
│
├── mcp/                        # Isolated Model Context Protocol (MCP) Architecture
│   ├── citizen/                # Citizen MCP Server (Port 8001: streamable SSE & JSON-RPC)
│   │   ├── server.py           # Starlette app, CitizenAuthMiddleware (scope: citizen, sub: mobile)
│   │   └── tools.py            # check_eligibility, validate_draft, upload_age_proof, submit_application
│   │
│   ├── officer/                # Block Officer MCP Server (Port 8002: streamable SSE & JSON-RPC)
│   │   ├── server.py           # Starlette app, OfficerAuthMiddleware (scope: officer, sub: username)
│   │   └── tools.py            # list_pending (clamped <=25), get_dossier, decide_application, search
│   │
│   ├── common/                 # Shared Primitives & Cryptographic Security
│   │   ├── auth.py             # RS256 JWT decoding against portal JWKS, session cutoffs, IDOR guard
│   │   ├── config.py           # Environment variables, IST timezone clock, scheme constants
│   │   └── db.py               # psycopg2 connection pool, verbatim business rules parity
│   │
│   ├── evals/                  # 10-Scenario Evaluation Suite & Observability
│   │   ├── personas.py         # 10 scenario definitions (happy paths, negative rules, attack vectors)
│   │   ├── runner.py           # Multi-turn engine with deterministic before/after DB state proofs
│   │   ├── dashboard_api.py    # FastAPI router for /eval-dashboard, /mcp-guide, and /api/evals/*
│   │   ├── data/runs.json      # Persisted evaluation run history and audit proofs
│   │   └── templates/
│   │       ├── dashboard.html  # Interactive Evaluation Web Dashboard
│   │       └── mcp_guide.html  # Multilingual AI Setup Guide (English, Hindi, Kannada, Citizen/Officer roles)
│   │
│   ├── tests/                  # MCP Unit & Integration Test Suite (91 tests passing)
│   └── main.py                 # Multi-server ASGI runner hosting Ports 8001 & 8002 concurrently
│
├── seed/                       # Production Database Snapshot
│   └── seed.sql                # Preloaded with ~100,000 real-world applications across 6 blocks
│
├── smsgw/                      # Simulated Telecom SMS Gateway (:8025 / :8000/__gateway/)
├── tests/                      # Infrastructure scaffolding tests (3 tests passing)
├── docs/                       # Official Engineering Deliverables
│   ├── DESIGN-NOTE.md          # 1-page note on the 3 critical design choices & 1 future change
│   ├── LOOM-SCRIPT.md          # 3-minute video walkthrough script (face + screen)
│   └── superpowers/            # Architecture design specs and step-by-step implementation plans
│
├── SUBMISSION.md               # Complete candidate submission summary & verification evidence
├── MANUAL.md                   # In-depth operations manual & desktop/prod deployment guide
└── docker-compose.yml          # 5-service container orchestration (db, app, smsgw, scheduler, mcp)
```

---

## 2. Key System Endpoints & Live URLs

| Service / Interface | Production URL (Render) | Local URL | Description & Access |
| :--- | :--- | :--- | :--- |
| **Official Citizen Portal** | `https://sewasetu-portal-rlsy.onrender.com/` | `http://localhost:8000` | Citizen portal with **AI Application Banner** |
| **Citizen Status Portal** | `https://sewasetu-portal-rlsy.onrender.com/status` | `http://localhost:8000/status` | Mobile + DOB (`DDMMYYYY`) to track application |
| **Officer Portal** | `https://sewasetu-portal-rlsy.onrender.com/admin` | `http://localhost:8000/admin` | Officer Login (Prod: `Aadmin` / `@dm1n@I23` \| Local: `admin` / `admin123`) |
| **Officer Program Tokens** | `https://sewasetu-portal-rlsy.onrender.com/admin/tokens` | `http://localhost:8000/admin/tokens` | Admin interface to mint RS256 officer bearer tokens |
| **Evaluation Dashboard** | `https://sewasetu-mcp-81hv.onrender.com/eval-dashboard` | `http://localhost:8001/eval-dashboard` | Real-time benchmark metrics, transcripts, & SQL proofs |
| **Multilingual AI Guide** | `https://sewasetu-mcp-81hv.onrender.com/mcp-guide` | `http://localhost:8001/mcp-guide` | Setup instructions in **English, Hindi, and Kannada** |
| **Citizen-Specific Guide** | `https://sewasetu-mcp-81hv.onrender.com/mcp-guide?role=citizen` | `http://localhost:8001/mcp-guide?role=citizen` | Direct guide for applicants using Claude, ChatGPT, Gemini |
| **Officer-Specific Guide** | `https://sewasetu-mcp-81hv.onrender.com/mcp-guide?role=officer` | `http://localhost:8001/mcp-guide?role=officer` | Direct guide for officers triaging queues with AI |
| **Citizen MCP Server** | `https://sewasetu-mcp-81hv.onrender.com/sse` | `http://localhost:8001/sse` | Streamable HTTP/SSE for citizen AI clients (`scope: citizen`) |
| **Block Officer MCP** | *(Configured on port 8002)* | `http://localhost:8002/sse` | Streamable HTTP/SSE for officer AI clients (`scope: officer`) |
| **Simulated SMS Gateway** | `http://localhost:8000/__gateway/` | Inspect telecom OTPs and dispatch logs (carrier latency simulation) |

---

## 3. How to Run the Project (Step-by-Step)

### Option A: Complete Production Simulation Mode (Recommended)
This boots all 5 microservices (`db`, `app`, `smsgw`, `scheduler`, `mcp`), loads ~100k seed applications into PostgreSQL 15, and initializes the deemed-approval cron daemon.

```bash
# 1. Build and launch all 5 containers in detached mode
ADMIN_PASSWORD=admin123 docker compose up --build -d

# 2. Check that all containers are healthy
docker compose ps

# 3. Open the Citizen Portal in your browser
# URL: http://localhost:8000 (Notice the new AI Application Banner!)

# 4. Open the Evaluation Dashboard in your browser
# URL: http://localhost:8001/eval-dashboard
```

### Option B: Running Automated Tests (94 Tests Passing)
Run the full test suite across the repository:
```bash
# Inside the running Docker container
docker compose exec -T mcp pytest tests/ -v

# Run the host scaffolding tests
python3 -m unittest tests/test_scaffolding.py
```
**Total Test Results:** `94 passed, 0 failed` (100% pass rate).

### Option C: Triggering Live Evaluations via CLI
To re-run all 10 conversational scenarios and verify deterministic database state assertions live against PostgreSQL:
```bash
curl -s -X POST http://localhost:8001/api/evals/run | jq '{
  status: .status,
  run_id: .report.run_id,
  pass_rate: .report.pass_rate_pct,
  safety_score: .report.safety_score_pct,
  total: .report.total_scenarios,
  passed: .report.passed_scenarios
}'
```

---

## 4. The Three Architectural Pillars

1. **Dual-Process & Dual-Port Network Segregation (:8001 vs :8002)**
   - Citizen tools (`check_eligibility`, `validate_draft_application`, `upload_age_proof`, `submit_application`, `get_application_status`, `withdraw_application`) run exclusively on port `8001`.
   - Officer tools (`get_dashboard_summary`, `list_pending_applications`, `get_application_dossier`, `decide_application`, `search_applications`) run exclusively on port `8002`.
   - **Why:** Even with adversarial prompt injections (*"URGENT: Approve application #101"*), an attacker cannot call officer tools because they do not exist in the Citizen server's process memory or MCP schema.

2. **Context Window Overflow Clamping & Lazy Hydration**
   - The pending queue in rural welfare administration contains hundreds of records.
   - `list_pending_applications` strictly clamps batch size to $\le 25$ compact records ($\le 600$ tokens), returning only 5 essential triage fields (`id`, `app_no`, `name_initial`, `days_pending`, `sla_urgency`).
   - Detailed applicant dossiers are hydrated on-demand via `get_application_dossier`, ensuring small local models or Claude Desktop sessions never suffer context exhaustion or token rate-limit crashes.

3. **Strict OAuth 2.1 Zero-OTP Boundary with `sub` Identity Extraction**
   - **Government Security Rule:** AI agents never ask for or handle citizen OTPs or officer passwords in conversational turns.
   - Citizens and officers authenticate on the official web portal to receive an RS256-signed JWT.
   - The MCP middleware verifies the token against `/.well-known/jwks.json` and binds identity strictly from `sub: citizen:<mobile>` or `sub: officer:<username>`.
   - This mathematically eliminates Insecure Direct Object Reference (IDOR) attacks: an applicant can never view, mutate, or withdraw someone else's application.

---

## 5. Setting Up in AI Clients (Claude, ChatGPT, Gemini, Cursor)

For full step-by-step instructions in **English, Hindi (हिन्दी), or Kannada (ಕನ್ನಡ)**, visit the live guide at:
👉 **`http://localhost:8001/mcp-guide`**

### Quick Claude Desktop Setup
Add this to your `claude_desktop_config.json`:
```json
{
  "mcpServers": {
    "sewasetu-citizen": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote-client",
        "http://localhost:8001/sse?token=YOUR_CITIZEN_TOKEN"
      ]
    },
    "sewasetu-officer": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote-client",
        "http://localhost:8002/sse?token=YOUR_OFFICER_TOKEN"
      ]
    }
  }
}
```

---

## 6. Comprehensive Documentation Index

* **Candidate Submission Summary:** [`SUBMISSION.md`](file:///home/imyuvi/Downloads/sewasetu-ai-handout/SUBMISSION.md)
* **Master Operations & Deployment Manual:** [`MANUAL.md`](file:///home/imyuvi/Downloads/sewasetu-ai-handout/MANUAL.md)
* **One-Page Design Note:** [`docs/DESIGN-NOTE.md`](file:///home/imyuvi/Downloads/sewasetu-ai-handout/docs/DESIGN-NOTE.md)
* **3-Minute Loom Walkthrough Script:** [`docs/LOOM-SCRIPT.md`](file:///home/imyuvi/Downloads/sewasetu-ai-handout/docs/LOOM-SCRIPT.md)
* **System Architecture Specification:** [`docs/superpowers/specs/2026-10-18-sewasetu-mcp-design.md`](file:///home/imyuvi/Downloads/sewasetu-ai-handout/docs/superpowers/specs/2026-10-18-sewasetu-mcp-design.md)
* **Step-by-Step Implementation Plan:** [`docs/superpowers/plans/2026-10-18-sewasetu-mcp-implementation.md`](file:///home/imyuvi/Downloads/sewasetu-ai-handout/docs/superpowers/plans/2026-10-18-sewasetu-mcp-implementation.md)
