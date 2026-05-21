# DataPulse Operations Playbook

**Version:** 3.0 — May 2026  
**Based on:** DataPulse TDD v3.0 (April 2026)  
**Audience:** On-call engineers, data platform SREs, new team members

---

## Table of Contents

1. [Quick Reference Cheat Sheet](#1-quick-reference-cheat-sheet)
2. [System Overview & Architecture](#2-system-overview--architecture)
3. [Prerequisites & Environment Setup](#3-prerequisites--environment-setup)
4. [Local Startup Guide](#4-local-startup-guide)
5. [Incident Lifecycle Walkthrough](#5-incident-lifecycle-walkthrough)
6. [HIL Decision Guide](#6-hil-decision-guide)
7. [All 32 Fix Strategies](#7-all-32-fix-strategies)
8. [WebSocket & Notification Reference](#8-websocket--notification-reference)
9. [Troubleshooting Guide](#9-troubleshooting-guide)
10. [Known Limitations & Workarounds](#10-known-limitations--workarounds)
11. [Production Deployment Checklist](#11-production-deployment-checklist)
12. [Security Hardening Checklist](#12-security-hardening-checklist)

---

## 1. Quick Reference Cheat Sheet

### Service URLs (local dev)

| Service | URL |
|---|---|
| Backend API | `http://localhost:8000` |
| Swagger / API docs | `http://localhost:8000/docs` |
| Frontend dashboard | `http://localhost:5173` |
| Health check | `http://localhost:8000/health` |

### Critical Endpoints

```
POST  /ingest                         Receive ADF failure webhook
GET   /incidents                      List all incidents
GET   /incidents/{id}                 Incident detail with full audit trail
POST  /hil/decision                   Approve or reject a fix
POST  /hil/chat                       Send a message in Chat HIL
GET   /hil/session/{incident_id}      Get Chat HIL session state
GET   /notifications                  Unread notifications (max 20)
GET   /health                         System health (db + openai)

WS    /ws/incidents/{incident_id}     Live incident updates
WS    /ws/notifications               Live notification bell
```

### Incident Status Quick Reference

| Status | Meaning | Action Required |
|---|---|---|
| `DETECTING` | Webhook received, Signal Fusion running | None — wait |
| `RCA_IN_PROGRESS` | AI diagnosing root cause | None — wait |
| `PLAYBOOK_IN_PROGRESS` | AI selecting fix strategy | None — wait |
| `AWAITING_HIL` | **Hard stop — needs your decision** | Review + Approve/Reject |
| `FIXING` | Automated fix executing | Monitor |
| `RESOLVED` | Fix confirmed successful | Log and close |
| `FAILED` | Fix executed but pipeline still failed | Reject with feedback |
| `AWAITING_MANUAL_FIX` | Requires manual execution | Follow `fix_instructions` |
| `REJECTED` | Engineer rejected — terminal | Closed |

### Priority Definitions

| Priority | Description | Response Time |
|---|---|---|
| P0 | Critical — data loss or production SLA breach | Immediate |
| P1 | High — major pipeline blocked | < 30 min |
| P2 | Medium — degraded throughput | < 2 hours |
| P3 | Low — non-critical or informational | Best effort |

### Send a test webhook (PowerShell)

```powershell
Invoke-RestMethod -Method POST -Uri http://localhost:8000/ingest `
  -ContentType "application/json" `
  -Body '{"pipeline_name":"test_pipe","error_message":"Arithmetic overflow","error_code":"SQL_OVERFLOW","run_id":"run_001"}'
```

### Approve a fix

```powershell
Invoke-RestMethod -Method POST -Uri http://localhost:8000/hil/decision `
  -ContentType "application/json" `
  -Body '{"incident_id":"<id>","decision":"approved","engineer_email":"you@company.com"}'
```

---

## 2. System Overview & Architecture

### What DataPulse Does

DataPulse is an AI-powered, single-tenant self-healing platform for Azure Data Factory. When a pipeline fails, it:

1. Receives the failure alert automatically (webhook or background poller)
2. Enriches the alert with real ADF run logs and activity details
3. Runs 4 AI agents to diagnose the failure and propose a fix
4. Holds at a **mandatory Human-in-the-Loop gate** — no fix ever runs without explicit engineer approval
5. Executes the approved fix via ADF REST API
6. Validates the fix by polling the new pipeline run
7. Learns from every outcome to improve future diagnoses

### Six-Layer Interactive Flow

```
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│ LAYER 1: AZURE CLOUD                                                                    │
│  ADF Pipeline Run ──► (fails) ──► Azure Monitor Metric Alert ──► POST /ingest          │
│                                    (PipelineFailedRuns > 0)      (ngrok in dev)         │
└─────────────────────────────────────────┬───────────────────────────────────────────────┘
                                          │ POST /ingest (azureMonitorCommonAlertSchema)
┌─────────────────────────────────────────▼───────────────────────────────────────────────┐
│ LAYER 2: INGESTION (routers/ingest.py)                                                  │
│  1. Filter: if monitorCondition == "Resolved" → return 202 immediately (ignored)        │
│  2. Extract pipeline_name from alertContext.condition.allOf[0].dimensions[name=="Name"] │
│  3. ADF Enrichment: fetch_latest_failed_run() → merge real error_message + error_code  │
│  4. DataValidator: if payload has rows+schema → validate_batch() → quarantine bad rows  │
│  5. BackgroundTasks.add_task(trigger_incident, fields, db) → return 202 immediately     │
└─────────────────────────────────────────┬───────────────────────────────────────────────┘
                                          │ async background task
┌─────────────────────────────────────────▼───────────────────────────────────────────────┐
│ LAYER 3: AI AGENT CHAIN (agents.py + incident_service.py)                               │
│                                                                                         │
│  Agent 0 — Pre-Validation  (data_quality incidents only)                                │
│    → Classify bad rows, assess severity, recommend: auto_heal | hil_review | quarantine │
│          ↓                                                                              │
│  Agent 1 — Signal Fusion                                                                │
│    → Dedup: if same pipeline has active incident → return existing incident ID          │
│    → Cross-pipeline: if 3+ incidents share error in 10 min → source_level_issue=True   │
│    → GPT-4o: assign P0–P3 priority + one-line summary                                  │
│          ↓                                                                              │
│  Agent 2 — Root Cause Analysis                                                          │
│    → Inject: past Experience lessons + ADF activity run logs + dataflow script          │
│    → GPT-4o: rca_hypothesis + rca_confidence (0–1) + rca_evidence[] + rca_error_category│
│          ↓                                                                              │
│  Agent 3 — Playbook Selection                                                           │
│    → Inject: RCA output + past Experience lessons                                       │
│    → GPT-4o: fix_strategy + fix_steps[] + fix_instructions + dry_run_result            │
│    → Create ChatSession (opening message with RCA + proposed fix)                      │
│    → Status → AWAITING_HIL  ◄── HARD STOP                                             │
└─────────────────────────────────────────┬───────────────────────────────────────────────┘
                                          │ notification sent + WebSocket broadcast
┌─────────────────────────────────────────▼───────────────────────────────────────────────┐
│ LAYER 4: HIL — HUMAN IN THE LOOP (routers/hil.py + ChatManager)                       │
│                                                                                         │
│  Engineer sees "Fix ready" notification in bell icon                                   │
│  Opens incident detail page                                                             │
│                                                                                         │
│  Option A — Chat HIL (POST /hil/chat):                                                 │
│    Engineer: "Can you try encoding_patch instead?"                                      │
│    ChatManager.repropose() → GPT-4o → updated_proposal (what_changed, new confidence)  │
│    → Repeat until satisfied → then POST /hil/decision                                  │
│                                                                                         │
│  Option B — Direct decision (POST /hil/decision):                                      │
│    decision=approved → status=FIXING  → trigger Fix Executor as BackgroundTask         │
│    decision=rejected → status=REJECTED (terminal)                                      │
│    decision=rejected + feedback → status=RCA_IN_PROGRESS (rework cycle)               │
└─────────────────────────────────────────┬───────────────────────────────────────────────┘
                                          │ only on approve
┌─────────────────────────────────────────▼───────────────────────────────────────────────┐
│ LAYER 5: FIX EXECUTION (fix_executor.py + adf_client.py)                               │
│                                                                                         │
│  FixRulesEngine.check_rules() → if auto_approve rule matched: override strategy        │
│  Dispatch to STRATEGY_HANDLERS[fix_strategy]                                           │
│  Execute: ADF REST API calls (GET/PUT datasets, dataflows, trigger pipeline run)        │
│  _poll_and_validate(): GET /pipelineruns/{runId} every 15 s, up to 20 attempts         │
└─────────────────────────────────────────┬───────────────────────────────────────────────┘
                                          │
┌─────────────────────────────────────────▼───────────────────────────────────────────────┐
│ LAYER 6: OUTCOMES                                                                       │
│                                                                                         │
│  RESOLVED  ──► ExperienceStore.save_experience(outcome=succeeded)                      │
│  FAILED    ──► ExperienceStore.save_experience(outcome=failed) → engineer re-reviews   │
│  AWAITING_MANUAL_FIX → engineer follows fix_instructions markdown manually             │
│                                                                                         │
│  All outcomes: if suggest_fix_rule=True → RuleManager creates shdp_fix_rules entry     │
│  Future identical failures: FixRulesEngine matches rule → auto_approve → no HIL needed │
└─────────────────────────────────────────────────────────────────────────────────────────┘
```

### Backend Module Map

| File | Responsibility |
|---|---|
| `main.py` | FastAPI app, CORS, startup hooks, health check, WebSocket endpoints |
| `agents.py` | 4 AI agents + helpers (`_gpt`, `_log_entry`, `_append_log`, `_create_notification`) |
| `fix_executor.py` | 32-strategy dispatch table; `execute_fix()` entry point; `_poll_and_validate()` |
| `adf_client.py` | ADF REST API: `get_dataset`, `put_dataset`, `fetch_run_details`, `trigger_pipeline_run` |
| `models.py` | SQLAlchemy ORM — 6 tables with `JSONColumn` TypeDecorator |
| `validator.py` | Pre-ingestion data quality validation (`validate_batch`) |
| `chat_manager.py` | Chat HIL session management + GPT-4o reproposal logic |
| `experience_store.py` | Past-resolution learning system (save + retrieve lessons) |
| `fix_rules.py` | Auto-fix rule matching engine (`check_rules`) |
| `ws_manager.py` | WebSocket `ConnectionManager` — thread-safe broadcast |
| `services/incident_service.py` | Agent chain orchestration (`trigger_incident`, `_run_chain`) |
| `routers/ingest.py` | `POST /ingest` — webhook receiver + Azure Monitor filtering |
| `routers/hil.py` | HIL decision + chat endpoints |
| `routers/incidents.py` | Incident CRUD |
| `routers/notifications.py` | Notification read/list |
| `routers/rules.py` | Fix rules CRUD + health |
| `routers/quarantine.py` | Quarantine row management |
| `routers/analytics.py` | Analytics aggregation |

### Frontend Component Tree

```
App.jsx (BrowserRouter + sticky Nav)
├── /incidents           → IncidentList.jsx
│                            live status badges, priority colours, 60s tick
├── /incidents/:id       → IncidentDetail.jsx
│                            ├── RCA Panel (hypothesis, confidence, evidence)
│                            ├── Proposed Fix Panel (strategy, steps, dry-run)
│                            ├── ChatHIL.jsx (conversational negotiation)
│                            │       └── ProposalCard (confidence badge + what_changed diff)
│                            ├── AgentLog.jsx (live pulsing timeline)
│                            ├── AuditLog.jsx (full chronological audit trail)
│                            └── ExperienceLog.jsx (past experiences for this pipeline)
├── /quarantine          → QuarantineViewer.jsx (bad rows inline correct/release/reject)
├── /rules               → RuleManager.jsx (fix rule CRUD + success rate health bar)
├── /analytics           → AnalyticsDashboard.jsx (stat cards + bar charts)
└── Nav → NotificationBell.jsx (unread badge + dropdown)
```

### Database Tables (6 tables)

| Table | Purpose |
|---|---|
| `shdp_incidents` | Core incident record — all agent outputs, HIL decisions, fix results |
| `shdp_quarantine` | Bad rows held pre-pipeline from DataValidator |
| `shdp_chat_sessions` | Chat HIL conversation state + proposals |
| `shdp_experiences` | Past resolution records for agent learning |
| `shdp_fix_rules` | Auto-approve rules for recurring patterns |
| `shdp_notifications` | In-app notification messages |

---

## 3. Prerequisites & Environment Setup

### System Requirements

| Requirement | Details |
|---|---|
| Python | 3.12 or higher |
| Node.js | 18 or higher |
| ODBC Driver | Microsoft ODBC Driver 17 for SQL Server (on backend host) |
| Azure OpenAI | GPT-4o deployment — endpoint + API key |
| Azure SQL | Database with application user created |
| Azure Data Factory | Instance with at least one pipeline (optional for agents to run; required for fix execution) |
| Service Principal | Azure AD SP with Data Factory Contributor on the ADF resource group |

### Install ODBC Driver 17 (Windows)

Download from the Microsoft Download Center. Verify installation:

```powershell
Get-OdbcDriver -Name "ODBC Driver*SQL Server" | Select-Object Name
```

Expected output: `ODBC Driver 17 for SQL Server` or `ODBC Driver 18 for SQL Server`.

### Environment Variables (.env)

Create `SHDP/backend/.env` from `.env.example`. Every variable is described below.

```env
# ── REQUIRED — system will not function without these ─────────────────────────
OPENAI_API_KEY=sk-...
# OpenAI API key with access to a GPT-4o deployment.
# All 4 agents use this key. Without it, agents fall back to pattern-matching
# and confidence scores will be low (0.5–0.65).

AZURE_SQL_CONN=mssql+pyodbc://user:password@server.database.windows.net/dbname?driver=ODBC+Driver+17+for+SQL+Server&Encrypt=yes&TrustServerCertificate=no
# SQLAlchemy connection string for Azure SQL.
# Include Encrypt=yes for production. TrustServerCertificate=no in production,
# =yes only in dev if you see SSL errors with a self-signed cert.
# Tables are auto-created on first startup — no manual migration needed.

# ── REQUIRED for ADF enrichment and fix execution ─────────────────────────────
AZURE_CLIENT_ID=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
# Service Principal application (client) ID.
# Used by azure-identity ClientSecretCredential for ADF REST API auth.

AZURE_CLIENT_SECRET=your_client_secret_here
# Service Principal client secret. Rotate every 90 days.
# Never commit to git. Use Key Vault in production.

AZURE_TENANT_ID=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
# Azure AD tenant ID — the directory the Service Principal lives in.

AZURE_SUBSCRIPTION_ID=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
# Azure subscription containing the ADF instance.
# Used to build ADF REST API base URLs.

AZURE_RESOURCE_GROUP=my-resource-group
# Resource group containing the ADF factory.
# The Service Principal needs Data Factory Contributor on this RG.

AZURE_FACTORY_NAME=my-adf-factory
# ADF factory name (not the full resource ID — just the name).
# Example: if your factory URL is https://adf.azure.com/factories/my-factory,
# set this to "my-factory".

# ── OPTIONAL — override defaults ──────────────────────────────────────────────
DASHBOARD_URL=http://localhost:5173
# Frontend URL. Added to CORS allowed origins and used in notification links.
# In production, set to your actual frontend domain.
# Default: http://localhost:5173

FIX_MODE=auto
# Reserved for future semi-automatic mode. Currently unused in logic.
# Default: auto

RETRY_DELAY_SECONDS=30
# Seconds to wait in the retry_with_delay strategy before retriggering the pipeline.
# Default in dev: 30 seconds. Recommended in production: 300 (5 minutes).
```

### Variable Reference Table

| Variable | Required | Default | Used By |
|---|---|---|---|
| `OPENAI_API_KEY` | Yes | — | All 4 agents (GPT-4o), Chat HIL reproposal, Experience keyword extraction |
| `AZURE_SQL_CONN` | Yes | — | All DB operations (SQLAlchemy) |
| `AZURE_CLIENT_ID` | For ADF | — | ADF REST API authentication |
| `AZURE_CLIENT_SECRET` | For ADF | — | ADF REST API authentication |
| `AZURE_TENANT_ID` | For ADF | — | ADF REST API authentication |
| `AZURE_SUBSCRIPTION_ID` | For ADF | — | ADF REST API URL construction |
| `AZURE_RESOURCE_GROUP` | For ADF | — | ADF REST API URL construction |
| `AZURE_FACTORY_NAME` | For ADF | — | ADF REST API URL construction |
| `DASHBOARD_URL` | No | `http://localhost:5173` | CORS origins + notification links |
| `FIX_MODE` | No | `auto` | Reserved |
| `RETRY_DELAY_SECONDS` | No | `30` | `retry_with_delay` strategy |

> **If ADF variables are missing:** Agents still run and produce diagnoses, but ADF enrichment (real error messages from activity logs) is skipped. Fix strategies that require ADF API calls (most of them) will fail silently and set `AWAITING_MANUAL_FIX`.

---

## 4. Local Startup Guide

### Step 1 — Backend

```powershell
# 1. Navigate to backend directory
cd c:\Users\Ranjani.bala\Desktop\hackfest\SHDP\backend

# 2. Create virtual environment
python -m venv venv

# 3. Activate it
.\venv\Scripts\Activate.ps1
# If you see an execution policy error:
# Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser

# 4. Install dependencies
pip install -r requirements.txt

# 5. Create .env from example
Copy-Item .env.example .env
# Now edit .env and fill in OPENAI_API_KEY and AZURE_SQL_CONN at minimum

# 6. Start the API server
uvicorn main:app --reload --port 8000 --log-level info
```

**Expected startup output:**

```
INFO:     Started server process [12345]
INFO:     Waiting for application startup.
INFO:     Application startup complete.
INFO:     Uvicorn running on http://0.0.0.0:8000 (Press CTRL+C to quit)
```

If you see `Table 'shdp_incidents' created` log lines, the database tables were just auto-created — this is normal on first run.

### Step 2 — Frontend

```powershell
# Open a second terminal window

cd c:\Users\Ranjani.bala\Desktop\hackfest\SHDP\frontend

npm install

npm run dev
```

**Expected output:**

```
  VITE v5.x.x  ready in 400ms

  ➜  Local:   http://localhost:5173/
  ➜  Network: http://192.168.x.x:5173/
```

### Step 3 — Verify Health

```powershell
Invoke-RestMethod http://localhost:8000/health
```

**All healthy:**
```json
{
  "api": "ok",
  "database": "ok",
  "openai": "ok",
  "status": "ok"
}
```

**Degraded (ADF vars missing — agents still work, no ADF calls):**
```json
{
  "api": "ok",
  "database": "ok",
  "openai": "ok",
  "status": "ok"
}
```
> Note: Health only checks database and OpenAI — it does not check ADF connectivity. Check the troubleshooting section if ADF enrichment is not working.

### Step 4 — Expose Webhook via ngrok (development only)

Azure Monitor cannot reach `localhost:8000` directly. Use ngrok to create a public tunnel:

```powershell
# Download ngrok from https://ngrok.com/ and add to PATH
ngrok http 8000
```

Note the `Forwarding` URL, e.g. `https://abc123.ngrok-free.app`.

Configure this URL as the webhook action in your Azure Monitor Action Group:

```
https://abc123.ngrok-free.app/ingest
```

> **Important:** The free tier of ngrok assigns a new URL on every restart. After restarting ngrok, you must update the webhook URL in the Azure Monitor Action Group. See Section 9 for the fix.

### Step 5 — Send a Test Webhook

```powershell
# Test basic incident creation
Invoke-RestMethod -Method POST -Uri http://localhost:8000/ingest `
  -ContentType "application/json" `
  -Body '{"pipeline_name":"test_pipeline","error_message":"Arithmetic overflow converting expression to data type int.","error_code":"SQL_OVERFLOW","run_id":"test_run_001","platform_hint":"adf"}'
```

Open `http://localhost:5173` — you should see a new incident appear and watch the agent log progress in real time.

---

## 5. Incident Lifecycle Walkthrough

### Complete Status State Machine

```
                    POST /ingest received
                           │
                           ▼
                       DETECTING
                    (Agent 1 running)
                           │
                ┌──────────┘
                │ Duplicate detected?
                │ Yes → return existing incident ID (no new record)
                │ No  ↓
                           ▼
                   RCA_IN_PROGRESS
                    (Agent 2 running)
                           │
                           ▼
               PLAYBOOK_IN_PROGRESS
                    (Agent 3 running)
                           │
                           ▼
                    AWAITING_HIL ◄──────────────── Chat HIL loop
                  [HARD STOP — no fix           (POST /hil/chat → repropose
                  runs without human action]     → POST /hil/chat again → ...)
                           │
              ┌────────────┴────────────┐
              │ Approve                 │ Reject
              ▼                         ▼
           FIXING                    REJECTED (terminal)
       (Fix Executor running)            or
              │              Reject + feedback
              │                         ▼
    ┌─────────┼──────────┐      RCA_IN_PROGRESS
    ▼         ▼          ▼         (rework cycle)
 RESOLVED  FAILED  AWAITING_MANUAL_FIX
(terminal) (terminal)   (terminal — manual action needed)
```

### Stage-by-Stage Detail

#### DETECTING

**Triggered by:** `POST /ingest` receives a webhook payload.

**What happens:**
1. `ingest.py` parses the body and checks `monitorCondition` — if `"Resolved"`, the request is discarded immediately (returns `200 {status: "ignored"}`).
2. `_extract_fields()` runs: tries Azure Monitor Common Alert Schema first, then common key names.
3. **ADF Enrichment:** if `pipeline_name` was found and ADF credentials are configured, `fetch_latest_failed_run(pipeline_name)` is called. The real `error_message`, `error_code`, and `run_id` from ADF activity logs replace the generic Azure Monitor payload values.
4. **DataValidator:** if the payload contains `rows` and `schema`, `validate_batch()` runs. Bad rows go to `shdp_quarantine`. Auto-healed rows are forwarded.
5. Agent chain runs as a `BackgroundTask` — the HTTP response is `202 Accepted` immediately.
6. Agent 1 (Signal Fusion) checks for an active incident on the same pipeline. If one exists, returns its ID. Otherwise creates a new `shdp_incidents` record with status `DETECTING`.

**Fields set at this stage:** `id`, `platform_hint`, `pipeline_name`, `error_message`, `error_code`, `run_id`, `status=DETECTING`, `created_at`

**What you see on the dashboard:** New incident card appears with status badge "DETECTING".

---

#### RCA_IN_PROGRESS

**What happens:**
1. Agent 2 (Root Cause Analysis) builds its prompt from:
   - `error_message`, `error_code`, `pipeline_name`
   - ADF activity run logs (if enrichment succeeded)
   - ADF dataflow script (if a `ExecuteDataFlow` activity failed)
   - Past Experience lessons from `ExperienceStore.get_lessons_for_agent()`
2. GPT-4o call with `temperature=0.2`, `response_format=json_object`.
3. Result: `rca_hypothesis`, `rca_confidence` (0.0–1.0), `rca_evidence` (list of strings), `rca_error_category`.
4. If GPT fails → pattern-match fallback runs (see Agent 2 Fallbacks table in Section 7).

**Fields set:** `rca_hypothesis`, `rca_confidence`, `rca_evidence`, `rca_error_category`, `status=RCA_IN_PROGRESS`

**What you see:** Agent log entry "RCA completed" with hypothesis and confidence percentage.

**Confidence interpretation:**

| Score | Meaning | Recommendation |
|---|---|---|
| 0.85 – 1.0 | High — error code + message unambiguous | Safe to approve straightforward fix |
| 0.65 – 0.84 | Moderate — strong indicators | Review evidence before approving |
| 0.50 – 0.64 | Low — pattern-match fallback used | Ask Chat HIL for more context |
| < 0.50 | Very low | Reject; investigate ADF portal directly |

---

#### PLAYBOOK_IN_PROGRESS

**What happens:**
1. Agent 3 (Playbook Selection) receives the full RCA output + past Experience lessons.
2. GPT-4o reasons freely — it is **not given a fixed list of strategies**. It proposes whatever it believes is correct.
3. Result: `fix_strategy` (any `snake_case` string), `fix_steps[]`, `fix_instructions` (markdown), `dry_run_result` (safe / unsafe / unknown), `dry_run_reasoning`.
4. A `ChatSession` is created in `shdp_chat_sessions` with an opening message summarising the RCA and proposed fix.
5. Status set to `AWAITING_HIL`.

**Fields set:** `fix_strategy`, `fix_steps`, `fix_instructions`, `dry_run_result`, `dry_run_reasoning`, `status=AWAITING_HIL`

**What you see:** Agent log "Playbook selection complete". A notification appears: "Fix ready for `{pipeline}` — strategy=`{strategy}`. Awaiting approval."

---

#### AWAITING_HIL

**This is the hard stop.** No code path in the agent chain calls the Fix Executor. The only way forward is `POST /hil/decision`.

**What you see on the dashboard:**
- Full RCA hypothesis and confidence percentage
- Evidence list (bullet points of what the agent found)
- Proposed fix strategy name
- Step-by-step `fix_steps`
- Full `fix_instructions` markdown guide
- `dry_run_result`: `safe` / `unsafe` / `unknown` with reasoning
- Chat HIL panel open with Agent 3's opening message
- Approve and Reject buttons in the HIL panel

**Your options:** See Section 6 (HIL Decision Guide) for full decision guidance.

---

#### FIXING

**Triggered by:** `POST /hil/decision` with `decision=approved`.

**What happens:**
1. `hil.py` reads `session.latest_proposal` from the active `ChatSession` — this may be different from Agent 3's original proposal if you negotiated via Chat HIL.
2. Incident `fix_strategy` and `fix_steps` are overwritten with the negotiated values.
3. `execute_fix()` is added as a `BackgroundTask`.
4. `fix_executor.py` runs `FixRulesEngine.check_rules(incident)` first — a matching auto-approve rule can override the strategy.
5. `STRATEGY_HANDLERS[fix_strategy]` is called. Unknown strategies fall back to `_execute_manual_fallback()`.
6. `_poll_and_validate()` polls `GET /pipelineruns/{runId}` every 15 seconds, up to 20 attempts.

**What you see:** Agent log entries showing each execution step in real time via WebSocket.

---

#### RESOLVED

**Triggered by:** `_poll_and_validate()` getting `status=Succeeded` from ADF.

**What happens:**
1. `post_fix_result = "succeeded"`, `post_fix_run_id` saved.
2. `ExperienceStore.save_experience(outcome="succeeded")` — lessons stored for future incidents.
3. If `suggest_fix_rule=True` in the Chat HIL response, a fix rule may be created.

---

#### FAILED

**Triggered by:** `_poll_and_validate()` getting `status=Failed` or timeout (20 attempts × 15 s = 5 minutes).

**What happens:**
1. `post_fix_result = "failed"` or `"timeout"`.
2. `ExperienceStore.save_experience(outcome="failed")`.

**What to do:** Check the updated `agent_log` in the incident detail for the ADF activity-level error message. Reject the original fix with feedback explaining what happened, to start a rework cycle with better context.

---

#### AWAITING_MANUAL_FIX

**Triggered by:** Fix Executor dispatching to `_execute_manual_fallback()` for an unknown strategy, or `storage_quota_fix` which requires Azure Support.

**What to do:** Follow the `fix_instructions` markdown in the incident detail. The instructions are generated by GPT-4o specifically for this failure — treat them as expert guidance. After completing them manually, you can delete the incident to close it.

---

## 6. HIL Decision Guide

### When to Approve

Approve when **all** of the following are true:

1. **RCA confidence ≥ 0.7** — the diagnosis is reliable.
2. **`dry_run_result = safe`** — Agent 3 assessed the fix as non-destructive.
3. **The fix strategy matches the error category** — e.g. `data_truncation_fix` for overflow errors, `encoding_patch` for encoding errors.
4. **The `fix_steps` make sense** — read them. They describe exactly what the automated executor will do. If a step surprises you, ask Chat HIL before approving.
5. **No P0 dependencies** — the pipeline's downstream consumers can tolerate a brief additional retry cycle if the fix fails.

### When to Reject

Reject **without feedback** when:
- The pipeline failure is expected (e.g. planned maintenance, known data gap).
- The incident is a duplicate you didn't catch at ingestion time.
- Manual intervention has already been completed out-of-band.

Reject **with feedback** (rework cycle) when:
- The RCA confidence is below 0.7 and the hypothesis seems wrong.
- The proposed fix strategy could cause data loss or side effects.
- You know the root cause but it is different from what the agent diagnosed.
- You want a less disruptive strategy (e.g. prefer `null_handling_patch` over `check_constraint_drop`).

### HIL Panel Field Glossary

| Field | What It Means | What to Look For |
|---|---|---|
| `rca_hypothesis` | Agent 2's explanation of why the pipeline failed | Should match the error message logically |
| `rca_confidence` | 0.0–1.0 — how certain the agent is | ≥ 0.7 = reasonable; < 0.5 = reject or ask Chat HIL |
| `rca_evidence` | List of specific clues from logs/error messages | Should cite actual error codes, column names, or activity names |
| `rca_error_category` | `data_quality` / `connection_failure` / `schema_mismatch` / `permission_error` / `unknown` | Should match what you'd independently diagnose |
| `fix_strategy` | Snake_case key identifying the automated handler | Cross-check with Section 7 strategy table |
| `fix_steps` | Ordered list of what the executor will do | Read every step. If any step modifies production data, scrutinise carefully |
| `fix_instructions` | Full markdown guide — same content as `fix_steps` but prose | Used for manual strategies or as reference |
| `dry_run_result` | `safe` / `unsafe` / `unknown` | `unsafe` = ask questions via Chat HIL before approving |
| `dry_run_reasoning` | Why the agent assessed it safe or unsafe | If reasoning is thin or vague, probe via Chat HIL |

### Chat HIL Workflow

Use Chat HIL to negotiate before making a formal decision. The chat thread is persistent and shown in the Experience Store for future incidents.

```
1. Type your question or request in the Chat HIL panel
   Examples:
   - "What column is overflowing?"
   - "Can you try null_handling_patch instead of data_truncation_fix?"
   - "What happens if this fix runs and the pipeline fails again?"

2. Agent 3 repropose with:
   - updated_understanding    (how the new message changed the diagnosis)
   - revised_fix_strategy     (may be same or different)
   - revised_fix_steps        (updated ordered steps)
   - updated_confidence       (new confidence score)
   - what_changed             (diff from previous proposal)
   - suggest_fix_rule         (whether a rule should be created)
   - agent_message            (conversational reply)

3. Review the ProposalCard — each reproposal shows confidence badge + what_changed diff

4. When satisfied, click Approve (or Reject) in the HIL panel
   → The Fix Executor will use latest_proposal, not the original Agent 3 output
```

### Approval API Reference

```http
POST /hil/decision
Content-Type: application/json

{
  "incident_id": "3f7a91bc-0000-0000-0000-000000000000",
  "decision": "approved",          // "approved" | "rejected"
  "engineer_email": "you@company.com",
  "notes": "Approved after confirming column width"   // optional
}
```

```http
POST /hil/chat
Content-Type: application/json

{
  "incident_id": "3f7a91bc-0000-0000-0000-000000000000",
  "message": "Can you try encoding_patch instead?",
  "engineer_email": "you@company.com"
}
```

```http
GET /hil/session/{incident_id}
→ Returns ChatSession: messages[], initial_proposal, latest_proposal, approval_round, status
```

---

## 7. All 32 Fix Strategies

Agent 3 reasons freely and returns any `snake_case` strategy key. The Fix Executor maps these to 32 built-in handlers. Unknown strategies fall back to `_execute_manual_fallback()`.

---

### Category 1 — Transient / Runtime (3 strategies)

| Strategy | What It Does | Selected When |
|---|---|---|
| `retry` | Re-triggers the pipeline immediately with no changes | Transient network blip, ADF internal timeout |
| `retry_with_delay` | Waits `RETRY_DELAY_SECONDS` (default 30s dev / 300s prod), then retriggers | Source briefly unavailable, resource lock needs time to release |
| `incremental_retry` | ADF `rerunActivity` — reruns only from the failed activity, not the full pipeline | Expensive upstream stages succeeded; only final activity failed |

---

### Category 2 — Schema & Data Type (5 strategies)

| Strategy | What It Does | Selected When |
|---|---|---|
| `schema_patch` | Widens a dataflow column type (e.g. `string(50)` → `string`, `integer` → `long`) via GET+PUT on ADF dataflow | Type overflow or implicit cast failure in Copy Activity or Data Flow |
| `missing_column_patch` | Adds `derivedColumn null()` for a column present in sink but absent from source. Regex: `Column\s+'([^']+)'\s+specified` (+ 5 fallback patterns) | MappingColumnNameNotFoundInSourceFile errors |
| `null_handling_patch` | Wraps a column expression with `coalesce(col, default_value)` in dataflow DSL | NOT NULL sink constraint rejects NULLs from source |
| `date_format_patch` | Swaps date format string in `toDate()` / `toTimestamp()` calls (e.g. `'dd/MM/yyyy'` ↔ `'MM/dd/yyyy'`) | Date parse failure; format in dataflow doesn't match source data |
| `encoding_patch` | Changes `encodingName` on the source dataset (e.g. `UTF-8` → `Windows-1252`) via PUT dataset | Special characters corrupted; encoding mismatch between dataset config and file |

---

### Category 3 — Auth & Credentials (3 strategies)

| Strategy | What It Does | Selected When |
|---|---|---|
| `credential_rotation` | Lists linked services, logs rotation intent, retries (assuming external rotation happened) | HTTP 401/403 — key or secret likely expired |
| `linked_service_reauth` | Retriggers pipeline to force a fresh Azure AD token fetch | Intermittent auth timeout on OAuth/Managed Identity linked service |
| `managed_identity_patch` | Updates linked service `authenticationType` to `ManagedServiceIdentity` via PUT | Persistent auth failures; managed identity is a more robust solution |

---

### Category 4 — Connectivity & Network (4 strategies)

| Strategy | What It Does | Selected When |
|---|---|---|
| `integration_runtime_restart` | POST to IR restart endpoint, polls until `Online` (every 30s, max 10 attempts), retriggers | IR node reports `Offline` or `Limited`; intermittent IR-to-source connectivity |
| `connection_timeout_patch` | Increases `connectionTimeout` on sink activity via GET+PUT pipeline JSON | Default timeout too short for current data volume |
| `source_unavailable_retry` | Waits `SOURCE_RETRY_DELAY_SECONDS` (1800s = 30 min default), then retriggers | Source in planned maintenance window |
| `firewall_bypass_flag` | Sets `allowAzureServiceAccess` flag on linked service | ADF's IPs blocked by target Azure resource firewall |

---

### Category 5 — Data Quality (4 strategies)

| Strategy | What It Does | Selected When |
|---|---|---|
| `duplicate_key_fix` | Switches Copy Activity `writeBehavior` from `insert` to `upsert`, sets `upsertSettings.keyColumns` | PRIMARY KEY constraint violation on re-run (rows already exist) |
| `data_truncation_fix` | `ALTER TABLE` to widen target column (e.g. `DECIMAL(2,0)` → `DECIMAL(3,0)`), then retriggers | `Arithmetic overflow` or `String or binary data would be truncated` |
| `empty_source_fix` | Checks source row count; if 0, marks RESOLVED as no-op; otherwise retriggers | Pipeline fails on row-count assertion or empty file/table |
| `row_count_validation_fix` | Adds pre-insert row count conditional split in dataflow | Downstream needs assurance of minimum row count before insert |

---

### Category 6 — Configuration (4 strategies)

| Strategy | What It Does | Selected When |
|---|---|---|
| `parameter_fix` | Updates a pipeline parameter value and retriggers with the corrected value | Pipeline triggered with wrong parameter (file path, date range, table name) |
| `trigger_reconfiguration` | Patches trigger `typeProperties` (schedule or event config) and retriggers manually once | Trigger fired with wrong schedule or blob path configuration |
| `activity_timeout_patch` | Increases `policy.timeout` on the failing activity | Activity times out on large datasets |
| `dependency_fix` | Polls upstream pipeline run status (every 60s) until `Succeeded`, then retriggers | Current pipeline ran before upstream dependency completed |

---

### Category 7 — Resource & Capacity (2 strategies)

| Strategy | What It Does | Selected When |
|---|---|---|
| `compute_scale_up` | Scales up IR worker count or Databricks cluster, waits, retriggers | Out-of-memory errors, compute throttling on large datasets |
| `storage_quota_fix` | Logs quota increase request, sets `AWAITING_MANUAL_FIX` with Azure portal instructions | `StorageErrorCode: ContainerQuotaExceeded` — requires Azure Support |

---

### Category 8 — V3 Data Quality & Delimiter (7 strategies)

| Strategy | What It Does | Selected When |
|---|---|---|
| `delimiter_conflict_fix` | Try-all-candidates loop (comma, pipe, tab, semicolon) → `quoteChar='"'` rescue → revert on total failure | `DelimitedTextMoreColumnsThanDefined` errors; delimiter guessing needed |
| `automated_delimiter_adjustment` | Same handler as `delimiter_conflict_fix` — alternate strategy name Agent 3 may use | Same as above |
| `bit_value_auto_heal` | Strips non-BIT characters from rows where exactly one valid BIT digit (0/1) exists | BIT column contains `'20'` → strip `'2'`, keep `'0'` (DataValidator Scenario B) |
| `bit_value_escalate` | Quarantines rows where multiple valid BIT digits are present (ambiguous) | BIT column contains `'10'` → digits 0 and 1 both present (DataValidator Scenario A) |
| `source_level_fix` | Applies fix at the source to all correlated incidents simultaneously | `source_level_issue=True` set by cross-pipeline correlation (3+ pipelines, same error, 10 min window) |
| `correct_and_rerun` | Corrects specific bad rows in the quarantine table, releases them, retriggers | Data quality issues where the source data can be programmatically corrected |
| `batch_error_consolidation` | Groups multiple bad rows into a single quarantine batch, generates consolidated fix instructions | Multiple distinct bad-row error types in the same pipeline run |

---

### Automated Delimiter Adjustment — Detailed Flow

This is the most complex strategy. Both `delimiter_conflict_fix` and `automated_delimiter_adjustment` route to the same handler:

```
Step 1: GET pipeline definition via ADF REST API
Step 2: Find Copy activities → extract source dataset name
Step 3: GET dataset → read current columnDelimiter
Step 4: Build candidates = [comma, pipe, tab, semicolon] minus current
Step 5: For each candidate delimiter:
          a. GET fresh dataset body (to get latest etag)
          b. Remove etag field (prevents 412 Precondition Failed)
          c. Set new columnDelimiter
          d. PUT dataset (update ADF)
          e. Trigger pipeline run
          f. Poll every 15s, up to 10 attempts
          g. If Succeeded → status=RESOLVED → stop
          h. If Failed → try next candidate
Step 6: If all candidates failed:
          a. GET fresh dataset body
          b. Add quoteChar='"' (handles values containing the delimiter)
          c. PUT dataset
          d. Trigger pipeline run
          e. Poll as above
Step 7: If rescue also failed → revert to original delimiter → AWAITING_MANUAL_FIX
```

---

### Fallback for Unknown Strategies

If Agent 3 proposes a strategy key not in `STRATEGY_HANDLERS`, `_execute_manual_fallback()` runs:
- Sets status to `AWAITING_MANUAL_FIX`
- Formats `fix_steps` as a clean numbered markdown list
- Logs the unknown strategy name to `agent_log` for audit

---

## 8. WebSocket & Notification Reference

### WebSocket Endpoints

| Endpoint | Events | Purpose |
|---|---|---|
| `ws://localhost:8000/ws/incidents/{incident_id}` | `incident_update`, `chat_update` | Live incident detail stream |
| `ws://localhost:8000/ws/notifications` | `notification` | Global notification bell |

### Incident Update Event

Broadcast on every `_append_log()` call — agent actions, fix steps, validation results:

```json
{
  "type": "incident_update",
  "incident_id": "3f7a91bc-...",
  "status": "RCA_IN_PROGRESS",
  "log_entry": {
    "timestamp": "2026-05-04T14:32:10.986Z",
    "agent": "RCA",
    "action": "completed",
    "detail": "Hypothesis: Arithmetic overflow in DECIMAL(2,0) column. Confidence: 0.87"
  }
}
```

### Chat Update Event

Broadcast when Chat HIL reproposal completes:

```json
{
  "type": "chat_update",
  "incident_id": "3f7a91bc-...",
  "role": "assistant",
  "message": "I've updated the proposal to use null_handling_patch...",
  "proposal": {
    "fix_strategy": "null_handling_patch",
    "fix_steps": ["..."],
    "updated_confidence": 0.82,
    "what_changed": "Switched from data_truncation_fix to null_handling_patch based on engineer feedback"
  },
  "confidence": 0.82
}
```

### Notification Update Event

Broadcast on every `_create_notification()` call:

```json
{
  "type": "notification",
  "unread_count": 3
}
```

The `NotificationBell` component re-fetches `GET /notifications` on receiving this.

### Notification Messages by Lifecycle Stage

| Stage | Notification Message |
|---|---|
| New incident (P0) | `[P0] New incident: {pipeline} — {summary}` |
| New incident (P1–P3) | `[P{n}] New incident: {pipeline} — {summary}` |
| RCA complete | `RCA complete for {pipeline}: {error_category}` |
| Fix ready for approval | `Fix ready for {pipeline} — strategy={strategy}. Awaiting approval.` |
| Fix approved | `Fix approved by {engineer} — executing for {pipeline}` |
| Fix rejected with feedback | `Fix rejected by {engineer} — reworking with feedback for {pipeline}` |
| Fix rejected (permanent) | `Fix rejected by {engineer} for {pipeline}` |

### agent_log Entry Schema

Every entry in the `agent_log` JSON array:

```json
{
  "timestamp": "2026-05-04T14:32:10.986Z",
  "agent": "RCA",
  "action": "completed",
  "detail": "Hypothesis: ... (confidence=0.87)"
}
```

**Agent values:** `SIGNAL_FUSION` | `RCA` | `PLAYBOOK` | `FIX_EXECUTOR` | `HIL` | `PRE_VALIDATION`  
**Action values:** `started` | `completed` | `error` | `decision` | `fallback` | `poll`

### WebSocket Connection Internals

- Backend: `ws_manager.py` holds `dict[str, set[WebSocket]]` keyed by `incident_id`.
- Broadcast is called from background threads using `asyncio.run_coroutine_threadsafe()` — thread-safe by design.
- Failed broadcasts (disconnected client) are silently caught and the socket is removed from the active set.
- Frontend: `IncidentDetail` deduplicates incoming `log_entry` events by `timestamp+agent` before appending to state — prevents double-append from React StrictMode's double-mount behaviour.

---

## 9. Troubleshooting Guide

### Diagnostic Checklist (start here)

```
1. GET http://localhost:8000/health
   → All three fields ("database", "openai", "api") must be "ok"
   
2. Check backend terminal for:
   → [AUDIT] entries — every agent action
   → ERROR or Traceback — exceptions
   
3. Open incident detail in browser
   → Agent log panel shows exactly where the chain stopped
```

---

### Issue: No incident created after sending webhook

| Check | Cause | Fix |
|---|---|---|
| Is `Content-Type: application/json` set? | Server rejects non-JSON body | Add header to request |
| Is `pipeline_name` in the payload? | Signal Fusion requires it | Add `"pipeline_name": "..."` to webhook body |
| Is database reachable? | `AZURE_SQL_CONN` wrong or SQL Server firewall blocking | Check health endpoint; verify firewall allows backend IP |
| Is it an Azure Monitor "Resolved" alert? | `monitorCondition: "Resolved"` is filtered out intentionally | This is correct behaviour — no action needed |

---

### Issue: ngrok URL changes after restart — webhook stops working

**Cause:** Free-tier ngrok assigns a new subdomain on every restart.

**Fix:**
1. Get the new ngrok URL from the terminal: `Forwarding → https://newurl.ngrok-free.app`
2. In the Azure Portal: go to **Azure Monitor → Alerts → Action Groups → {your group} → Edit**
3. In the Webhook action, update the URL to `https://newurl.ngrok-free.app/ingest`
4. Click **Save**

**Permanent fix:** Use ngrok's reserved domain feature (paid tier) or switch to a static tunnel (Azure Relay, Cloudflare Tunnel) so the URL is stable.

---

### Issue: Azure Monitor "Resolved" alerts create phantom incidents

**Cause:** Azure Monitor fires two calls per alert event — `Fired` and `Resolved`. Before v2, both created incidents.

**Status:** Fixed in v2.0. `ingest.py` checks `body['data']['essentials']['monitorCondition']` and returns `200 {status: "ignored"}` for `"Resolved"`.

**If you are still seeing this:** Verify you are on the latest code. Check that the `monitorCondition` key is at `data.essentials.monitorCondition` in the payload — Azure Monitor occasionally uses a slightly different schema path in preview alert types.

---

### Issue: ADF enrichment not working — agents run with generic error messages

**Symptoms:** RCA confidence is low (0.5–0.65); `rca_hypothesis` says "connectivity issue" for every incident regardless of actual error; `agent_log` shows no "ADF enrichment" entries.

**Root cause checklist:**

```
1. Are all 6 ADF variables set?
   $env:AZURE_CLIENT_ID, $env:AZURE_CLIENT_SECRET, $env:AZURE_TENANT_ID
   $env:AZURE_SUBSCRIPTION_ID, $env:AZURE_RESOURCE_GROUP, $env:AZURE_FACTORY_NAME
   → A single missing variable disables enrichment entirely

2. Does the Service Principal have Data Factory Contributor role?
   → Azure Portal → ADF resource → Access Control (IAM) → Role Assignments

3. Is pipeline_name being extracted correctly from Azure Monitor payload?
   → The payload must follow azureMonitorCommonAlertSchema
   → pipeline_name comes from alertContext.condition.allOf[0].dimensions
     where dimension.name == "Name"
   → Check backend logs for "_extract_fields: pipeline_name=None"
   → If None: the dimensions structure is wrong — check Alert schema type in Azure Monitor

4. Is the ADF factory name exactly right (case-sensitive)?
   → AZURE_FACTORY_NAME must exactly match the factory resource name in Azure
```

**Historical context:** Before v2, `_pipeline_from_dimensions()` checked `dim.get('name') == 'PipelineName'` which never matched. Fixed in v2 to match `'Name'`. If you forked from pre-v2 code, this bug may still be present.

---

### Issue: Incident stuck at DETECTING (agent chain never starts)

**Cause checklist:**

1. `OPENAI_API_KEY` missing or invalid → health endpoint shows `"openai": "not configured"`
2. Database write failed → check for SQLAlchemy `OperationalError` in backend logs
3. Background task silently crashed → look for `Traceback` in backend terminal immediately after the webhook was received
4. `FIX_MODE=manual` → change to `auto` and restart

---

### Issue: Duplicate agent log entries in the UI

**Cause:** React 18 StrictMode (dev mode only) double-mounts components, opening two WebSocket connections to the same `incident_id` channel. Both connections receive every broadcast, causing the same `log_entry` to be appended twice.

**Status:** Fixed in v2. `IncidentDetail.jsx` deduplicates by checking whether an entry with the same `timestamp` + `agent` already exists in state before appending.

**If you still see duplicates:**
- Confirm you are running the latest frontend code.
- Open browser DevTools → Network → WS tab → check if two connections are open to `/ws/incidents/{id}`.
- If the dedup check is missing from `IncidentDetail.jsx`, add:
  ```javascript
  if (prev.some(e => e.timestamp === entry.timestamp && e.agent === entry.agent)) return prev;
  return [...prev, entry];
  ```

---

### Issue: Fix executes but pipeline still fails (FAILED status)

**Diagnosis steps:**
1. Open incident detail — the updated `agent_log` will contain a `FIX_EXECUTOR` entry with the ADF activity-level error from the post-fix run.
2. Compare the new error to the original error — are they different? A different error means the original fix worked partially but exposed a secondary issue.
3. Check `rca_confidence` on the original diagnosis — if it was below 0.7, the wrong root cause was targeted.

**Action:** Reject the incident with detailed feedback. Example: *"The data_truncation_fix widened the DECIMAL column but the pipeline now fails with a NULL constraint on the same column. The actual issue is nulls in the source."* The rework cycle will use this feedback to produce a better RCA.

---

### Issue: Post-fix validation times out — pipeline shows FAILED but actually succeeded

**Cause:** `_poll_and_validate()` polls for 20 × 15 seconds = 5 minutes maximum. Long-running pipelines (> 5 min) will time out and set `post_fix_result = "timeout"`, triggering `FAILED` status even if the pipeline eventually succeeds.

**Workaround:**
1. Check the ADF portal directly to see if the pipeline actually ran successfully.
2. If it did succeed, you can manually delete the `FAILED` incident — the pipeline is healthy.
3. In production, consider increasing the polling loop: in `fix_executor.py`, change `max_attempts=20` to a higher value.

---

### Issue: WebSocket not updating in browser

1. Confirm backend is running on port 8000 and frontend on 5173.
2. Open DevTools → Console → look for WebSocket connection errors.
3. If behind a corporate proxy: ensure the proxy forwards `Upgrade: websocket` and `Connection: Upgrade` headers.
4. Try hard-refreshing (`Ctrl+Shift+R`) — stale JS bundle may have a broken WS URL.

---

### Issue: CORS errors in browser console (OPTIONS 400)

**Cause:** Frontend origin not in backend CORS allowed origins list.

**Fix:** Set `DASHBOARD_URL=http://localhost:5173` (or your actual frontend URL) in `.env`. The backend adds this to allowed origins at startup.

Allowed origins are: `localhost:3000`, `localhost:5173`, `localhost:5174`, `127.0.0.1:5173`, `127.0.0.1:5174`, and `{DASHBOARD_URL}`.

---

### Issue: SSL certificate verify failed on OpenAI API calls

**Cause:** Corporate proxy intercepts TLS and presents its own certificate, which Python's `ssl` module rejects.

**Status:** Fixed in v3. All OpenAI clients use `httpx.Client(verify=False)`. `urllib3.disable_warnings()` suppresses the `InsecureRequestWarning` in logs.

**If you see this in a fresh install:** Confirm `agents.py` and `chat_manager.py` instantiate their OpenAI clients with `http_client=httpx.Client(verify=False)`.

---

## 10. Known Limitations & Workarounds

| Limitation | Detail | Workaround |
|---|---|---|
| **Single-tenant only** | One DataPulse installation monitors one Azure subscription and factory. No multi-factory or multi-tenant support. | Deploy separate DataPulse instances per factory. |
| **No API authentication** | All REST endpoints are open — no bearer token or API key required. Acceptable for internal dev; dangerous if internet-facing. | Add Azure AD OAuth2 middleware before production deployment. |
| **ngrok URL changes on free tier** | Every ngrok restart produces a new subdomain, requiring manual Azure Monitor action group update. | Use ngrok reserved domains (paid), Azure Relay, or Cloudflare Tunnel for stable URLs. |
| **No database migration framework** | Tables are auto-created via `create_all()`. Schema changes (ALTER TABLE) must be applied manually. | Add Alembic for proper migration versioning before production. |
| **ADF dataflow patch is regex-based** | `schema_patch` and related strategies modify ADF DSL `scriptLines` using regex. Complex nested or multi-sink dataflows may not be handled correctly. | Test on non-production pipelines first. Verify in ADF portal after patch. |
| **Post-fix validation timeout = 5 minutes** | Polling loop is 20 attempts × 15 s. Long-running pipelines may show `timeout` even when they eventually succeed. | Check ADF portal directly for long pipelines. Increase `max_attempts` in `fix_executor.py` if needed. |
| **Agent 3 free reasoning can hallucinate** | Agent 3 proposes any strategy it believes is correct. It can invent strategy names not in `STRATEGY_HANDLERS`, which fall through to `_execute_manual_fallback()`. | Always read `fix_steps` before approving. Use Chat HIL to probe unusual proposals. |
| **React StrictMode double WebSocket** | Dev mode only. Two WS connections open per incident; deduplication handles it but root cause persists. | Production builds do not use StrictMode — not an issue in production. |
| **No email / Teams notifications** | Engineers must monitor the dashboard or rely on Azure Monitor to notice `AWAITING_HIL` incidents. | Set up Azure Monitor alerts on the `shdp_notifications` table or add email integration. |
| **SSL bypass is permanent** | `verify=False` on OpenAI calls suppresses all SSL errors, including legitimate certificate failures. | Replace with proper corporate CA certificate configuration for production outside corporate proxy. |
| **No test coverage** | No unit or integration tests. All testing is manual end-to-end. | Add pytest + httpx test client; mock ADF and OpenAI responses. |
| **Chat HIL messages not streamed** | Agent reproposal is a single response; no streaming. For complex reproposals, the UI may appear frozen briefly. | This is a UX limitation only — no data is lost. |

---

## 11. Production Deployment Checklist

### Infrastructure

- [ ] Azure SQL Database provisioned — recommend `General Purpose, 4 vCores` or higher for production
- [ ] Azure OpenAI resource with GPT-4o deployment active; deployment name noted
- [ ] ADF instance exists with all target pipelines defined
- [ ] Service Principal created in Azure AD with:
  - [ ] `Data Factory Contributor` role on the ADF resource group
  - [ ] `Storage Blob Data Contributor` on storage account if file-level fixes are needed
  - [ ] Expiry reminder set for `AZURE_CLIENT_SECRET` (recommended: 90-day rotation)
- [ ] ODBC Driver 17 for SQL Server installed on every backend host
- [ ] Python 3.12+ and Node.js 18+ installed

### Secrets

- [ ] All secrets stored in Azure Key Vault — NOT in `.env` files committed to git
- [ ] Backend loads secrets at startup via `DefaultAzureCredential` or Key Vault SDK
- [ ] `.env` file is in `.gitignore` and never appears in git history
- [ ] `AZURE_CLIENT_SECRET` rotation procedure documented and scheduled

### Application Configuration

- [ ] `DASHBOARD_URL` set to production frontend URL (used in CORS + notification links)
- [ ] `RETRY_DELAY_SECONDS` tuned to production pipeline SLAs (recommend 300)
- [ ] `AZURE_SQL_CONN` uses a dedicated application user — not the server admin
- [ ] Connection string includes `Encrypt=yes;TrustServerCertificate=no`
- [ ] All 6 ADF environment variables confirmed correct against Azure Portal values

### Database

- [ ] Application DB user has: `SELECT, INSERT, UPDATE, DELETE` on all `shdp_*` tables
- [ ] If `data_truncation_fix` is enabled: user also has `ALTER TABLE` on target data tables
- [ ] Tables verified to exist (run health check after first startup)
- [ ] Azure SQL TDE (Transparent Data Encryption) confirmed enabled
- [ ] Azure Defender for SQL enabled on the database

### Serving & Networking

- [ ] Backend behind a reverse proxy (Azure API Management, Application Gateway, or nginx)
- [ ] TLS termination on the proxy — FastAPI itself must not handle TLS in production
- [ ] Proxy passes WebSocket upgrade headers (`Upgrade`, `Connection`) through unchanged
- [ ] Port 8000 not directly internet-facing — only proxy endpoint is public
- [ ] Process manager (systemd, supervisord, Azure Container Apps) restarts backend on crash
- [ ] Frontend built with `npm run build`; `dist/` served as static files (Azure Static Web Apps, nginx, CDN)

### Azure Monitor Integration

- [ ] Azure Monitor Metric Alert configured: `PipelineFailedRuns > 0`, 1-minute evaluation window
- [ ] Action Group webhook URL updated to production backend URL (not ngrok)
- [ ] Alert uses `azureMonitorCommonAlertSchema` (required for pipeline name extraction)
- [ ] Both `Fired` and `Resolved` condition types enabled (DataPulse filters `Resolved` automatically)
- [ ] Alert rule covers all critical pipelines

### Monitoring

- [ ] Backend logs forwarded to Azure Monitor Log Analytics workspace or equivalent
- [ ] Alert configured on `[AUDIT] FAILED` log entries
- [ ] Health probe: `GET /health` every 60 seconds — alert on non-`"ok"` response
- [ ] Alert on `FAILED` incident count per hour exceeding threshold
- [ ] OpenAI API quota monitored — 3 GPT-4o calls per incident × estimated incident volume
- [ ] Alert on ADF Service Principal secret expiry (90-day rotation)

### Functional Verification (run after deploy)

- [ ] `GET /health` returns all `"ok"`
- [ ] Send test webhook → incident appears in dashboard
- [ ] Agent chain completes through `AWAITING_HIL`
- [ ] Submit `POST /hil/decision` with `decision=approved` → `FIXING` status
- [ ] Post-fix validation result appears in agent log
- [ ] WebSocket updates visible in browser in real time
- [ ] Notification bell updates on incident creation

---

## 12. Security Hardening Checklist

### Secrets Management

- [ ] **Never** store secrets in code or committed files
- [ ] Use Azure Key Vault with managed identity access (removes `AZURE_CLIENT_SECRET` from env entirely)
- [ ] Rotate `AZURE_CLIENT_SECRET` every 90 days; set Azure AD notification for 30 days before expiry
- [ ] `AZURE_SQL_CONN` and `OPENAI_API_KEY` treated as high-sensitivity — access logged in Key Vault
- [ ] All credentials excluded from application logs (verify no `print()` or `logger.debug()` outputs secrets)

### Network Security

- [ ] Backend in private VNet; exposed only through Application Gateway or API Management with WAF
- [ ] Azure SQL Server firewall restricts connections to backend host IPs only (or VNet service endpoint)
- [ ] Private Endpoints configured for Azure SQL, Azure OpenAI, and Azure Storage in production
- [ ] `/ingest` webhook endpoint protected with IP allowlisting (Azure Monitor outbound IP range) or HMAC signature verification
- [ ] No ingress on port 8000 directly — only proxy port 443 (HTTPS)

### API Authentication & Authorization

- [ ] All REST endpoints protected with Azure AD OAuth 2.0 bearer token validation at middleware or proxy layer
- [ ] `POST /hil/decision` validates that `engineer_email` matches the authenticated user's identity — prevents impersonation
- [ ] P0 incidents require an additional confirmation step (two-person integrity for high-impact fixes)
- [ ] WebSocket connections validate `Authorization` header on upgrade request

### Input Validation & Injection Prevention

- [ ] Maximum webhook body size enforced at proxy layer (recommended: 1 MB)
- [ ] `pipeline_name` and `error_message` from webhook sanitised before use in GPT-4o prompts — strip control characters, truncate to reasonable length
- [ ] All database operations use SQLAlchemy ORM parameterised queries — no raw SQL string concatenation
- [ ] ADF REST API calls use managed SDK (`azure-mgmt-datafactory`) — not string-interpolated URLs

### Data Privacy

- [ ] `shdp_quarantine.raw_value` may contain PII (raw pipeline data rows) — classify and apply appropriate access controls and retention policy
- [ ] `shdp_incidents.error_message` may contain connection strings or file paths leaked by ADF — audit logged fields; scrub sensitive patterns before writing
- [ ] `shdp_experiences.conversation_summary` contains engineer chat messages — apply same sensitivity classification as incident data
- [ ] Data retention policy defined for all `shdp_*` tables (recommended: 90 days for incidents, 365 days for experiences)

### Audit & Compliance

- [ ] `agent_log` (immutable JSON append-only array) forwarded to Azure Monitor Logs for long-term retention
- [ ] All HIL decisions (`engineer_email`, `decision`, `decided_at`) indexed and queryable for compliance audits
- [ ] Azure SQL Auditing enabled — all queries logged to storage account or Log Analytics
- [ ] RBAC review: only designated on-call engineers can call `POST /hil/decision`

### Container & Runtime Isolation (if containerised)

- [ ] Backend runs as non-root user (UID 1000)
- [ ] Minimal base image (`python:3.12-slim`) — no build tools in final image
- [ ] Read-only container filesystem; only `/tmp` and log path writable
- [ ] Azure Managed Identity assigned to container host — eliminates need for `AZURE_CLIENT_SECRET` in environment
- [ ] Container image scanned for CVEs before deployment (Microsoft Defender for Containers)

### Dependency Security

- [ ] All Python dependencies pinned to exact versions in `requirements.txt`
- [ ] `pip audit` or GitHub Dependabot enabled on repository
- [ ] `npm audit` run before every production frontend build
- [ ] `azure-mgmt-datafactory`, `openai`, `pyodbc`, and `azure-identity` kept current (security patches)
- [ ] SSL bypass (`verify=False`) replaced with proper corporate CA certificate bundle before production deployment outside corporate proxy

### Fix Execution Safety

- [ ] HIL gate is the primary safety control — enforce architecturally (do not add `bypass=True` flags)
- [ ] `data_truncation_fix` (runs `ALTER TABLE`) requires explicit database-level permission grant — do not give the application user `ALTER ANY TABLE`
- [ ] `check_constraint_drop` and `managed_identity_patch` are high-impact — consider requiring P0/P1 escalation approval
- [ ] Fix rules with `auto_approve=True` are audited quarterly — unused or low-success-rate rules disabled

---

*DataPulse Operations Playbook v3.0 — Generated May 2026*  
*Source: DataPulse TDD v2.0 (March 2026) + TDD v3.0 (April 2026) + codebase review*
