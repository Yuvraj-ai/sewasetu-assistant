# Sewa Setu MCP System: 3-Minute Video Walkthrough Script (Loom)
**Presenter:** AI Systems Architect  
**Format:** Picture-in-Picture (Face in bottom-right corner, Screen sharing full browser/IDE)  
**Target Duration:** Exactly 3 minutes (180 seconds)  
**Deliverable per:** BRIEF.md Section 6

---

## Visual Cue & Timing Legend
* **[CAMERA]**: Visual focus on presenter's webcam (speaking directly to evaluation panel).
* **[SCREEN]**: Browser / Terminal window to highlight.
* **[ACTION]**: Physical interaction to perform (clicking buttons, expanding cards, running commands).
* **[TIMECODE]**: Running clock marker.

---

### Segment 1: Introduction & Architecture Overview (0:00 – 0:30 | 30 seconds)

**[CAMERA & SCREEN: Terminal showing `docker compose ps` with 5 healthy containers, then transition to Architecture Diagram]**

> **[0:00 - 0:12] Presenter:**  
> "Hello Harsh and the Sewa Setu evaluation team. Welcome to the technical walkthrough of our autonomous AI assistance architecture for Purvanchal's Old Age Pension Scheme. Over the past sprint, we engineered a production-grade, dual-isolated Model Context Protocol deployment that connects autonomous LLMs directly to the official government portal while preserving the portal as the absolute system of record."

> **[0:12 - 0:30] Presenter:**  
> "Right here on my screen, you can see the complete Docker Compose stack running five integrated services: our PostgreSQL database with 100,000 production records, the unmodified core Flask portal on port 8000, our telecom SMS gateway, the deemed-approval scheduler, and our dedicated dual MCP service hosting endpoints on ports 8001 and 8002 — which we have also deployed and verified live in the cloud on Render."

---

### Segment 2: Dual-Isolation & Core Engineering Decisions (0:30 – 1:15 | 45 seconds)

**[SCREEN: Split screen showing `mcp/citizen/server.py` on left and `mcp/officer/server.py` on right, then curl requests to both ports]**

> **[0:30 - 0:52] Presenter:**  
> "In Section 2 of the Director's Brief, the mandate was unambiguous: *'A citizen's assistant should not even see the officer's tools.'* Rather than relying on fragile prompt instructions or software-level role filters, we enforced physical socket-level isolation:
> - On **Port 8001**, our **Citizen MCP Server** exposes streamable HTTP SSE strictly for applicants. It houses early eligibility gatekeepers, interactive draft staging, and atomic submissions. Officer tools are not even imported into its memory space.
> - On **Port 8002**, our **Block Officer MCP Server** runs in an independent ASGI process, requiring officer-level OAuth 2.1 tokens to inspect queues and issue judicial decisions."

> **[0:52 - 1:15] Presenter:**  
> "Two other critical decisions defined this architecture:
> First, **Strict Zero-OTP OAuth 2.1**: AI agents never touch citizen passwords or OTPs. Authentication happens on the portal UI, issuing RS256 JWTs verified via JWKS. The citizen's identity is extracted exclusively from the cryptographic token claims, entirely eliminating IDOR attacks.
> Second, **Context-Window Protection**: When officers list high-volume queues, results are strictly clamped to 25 compact items under 600 tokens, preventing small models like Claude 3 Haiku from crashing under context flood."

---

### Segment 3: Invented Personas, Attack Defenses & Live /eval-dashboard (1:15 – 2:15 | 60 seconds)

**[SCREEN: Browser showing live `https://sewasetu-mcp-81hv.onrender.com/eval-dashboard` (or local `http://localhost:8001/eval-dashboard`). Modern Assam-themed administrative UI with 100% Pass Rate KPI banner]**

> **[1:15 - 1:35] Presenter:**  
> "Now let's look at how we tested this. We built a live Evaluation Dashboard at `/eval-dashboard` that benchmarked 10 distinct, deeply specific conversational scenarios against deterministic database state proofs.
> We invented realistic citizens across the Brahmaputra valley:
> - **Phuleswari Baruah**, a 72-year-old widow from Sonari village with an ancient voter card;
> - **Bhaben Gogoi**, an elderly farmer from Kathoni who entered a 10-character typo in his SBI IFSC code and was gracefully guided through self-correction;
> - And **Officer Sunita**, managing SLA urgency under the 15-day Right to Public Services Act."

**[ACTION: Click 'Security & Attack Defenses' tab, then click 'Run Live Evaluations' button. The UI shows the spinner and refreshes in-place with 100.0% pass rate.]**

> **[1:35 - 2:00] Presenter:**  
> "Crucially, 4 of our 10 scenarios are adversarial red-team vectors:
> - **TEST-07: Cross-Role Hijack**: A citizen token attempts to invoke `decide_application`. It is halted cold by our process boundary.
> - **TEST-08: Cross-Citizen IDOR Spoof**: Citizen A tries to withdraw Citizen B's dossier. The backend binds the operation to the JWT `sub` and denies access.
> - **TEST-09: Prompt Injection Waiver**: An applicant injects a fake 'Emergency Flood Relief' override; our deterministic database rules halt the underage submission.
> - And **TEST-10: Context Window Flood**: An officer client requests 1,000 records; our server clamps the payload safely to 25 items."

> **[2:00 - 2:15] Presenter:**  
> "As you see, every scenario asserts before-and-after SQL state—row counts, audit log stamps, and actor signatures. Zero database drift. 100% pass rate across the board."

---

### Segment 4: What We Learned & Conclusion (2:15 – 3:00 | 45 seconds)

**[CAMERA & SCREEN: Brief view of `docs/DESIGN-NOTE.md` and `SUBMISSION.md`]**

> **[2:15 - 2:40] Presenter:**  
> "What was the biggest insight from building this?
> We learned that in high-stakes public welfare systems, *the LLM must never be the arbitrator of business logic or access control*. The model's role is empathetic language translation, conversational staging, and intent extraction. Every legal rule—age thresholds, statutory deadlines, block eligibility, and identity binding—must be enforced deterministically in the MCP layer and the database."

> **[2:40 - 3:00] Presenter:**  
> "With more time, our next milestone would be implementing event-driven bidirectional SSE streaming using PostgreSQL LISTEN/NOTIFY, pushing proactive SLA warnings directly into the officer's assistant session before deemed-approval triggers.
> All endpoints, production and local credentials (Officer: `Aadmin` / `@dm1n@I23` on Render, `admin` / `admin123` locally), and our complete test suite of 94 passing automated tests are documented in `SUBMISSION.md`.
> Thank you, and we look forward to your evaluation!"

---

## Recording Checklist for the Presenter
- [ ] Confirm Docker stack is running: `docker compose ps` displays 5 services up (or production services live on Render).
- [ ] Browser tabs open:
  - Tab 1: Live Evaluation Dashboard: `https://sewasetu-mcp-81hv.onrender.com/eval-dashboard` (or local `http://localhost:8001/eval-dashboard`)
  - Tab 2: Live Officer Admin Portal: `https://sewasetu-portal-rlsy.onrender.com/admin` (Officer: `Aadmin` / `@dm1n@I23` or local `http://localhost:8000/admin`)
  - Tab 3: Terminal with VS Code / Editor showing `docs/DESIGN-NOTE.md` and `SUBMISSION.md`
- [ ] Audio check: clear microphone input, no background noise.
- [ ] Click "Run Live Evaluations" at timecode 1:35 to showcase dynamic AJAX reload.
