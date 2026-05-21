# DataPulse Operations Playbook

**Version:** 1.0 — May 2026  
**Audience:** Platform engineers, on-call SREs, data engineers

---

## Table of Contents

1. [System Overview & Architecture](#1-system-overview--architecture)
2. [Prerequisites & Environment Setup](#2-prerequisites--environment-setup)
3. [Local Startup](#3-local-startup)
4. [Incident Lifecycle Walkthrough](#4-incident-lifecycle-walkthrough)
5. [HIL Approval / Rejection Workflow](#5-hil-approval--rejection-workflow)
6. [All 25 Fix Strategies](#6-all-25-fix-strategies)
7. [WebSocket & Notification System](#7-websocket--notification-system)
8. [Troubleshooting Guide](#8-troubleshooting-guide)
9. [Production Deployment Checklist](#9-production-deployment-checklist)
10. [Security Hardening](#10-security-hardening)

---

## 1. System Overview & Architecture

### What DataPulse Does

DataPulse is a **self-healing data pipeline platform** that automatically detects Azure Data Factory (ADF) pipeline failures, diagnoses root causes using a chain of four AI agents, proposes a fix strategy, and executes the fix — but **only after a human engineer explicitly approves**. The Human-in-the-Loop (HIL) gate is a hard architectural constraint: no fix ever runs without approval.

### Core Capabilities

| Capability | Description |
|---|---|
| Auto-ingestion | Accepts failure webhooks from ADF, monitoring tools, or any system |
| Background polling | Polls ADF every 60 s for failures that have no alert rule wired up |
| 4-agent AI chain | Signal Fusion → RCA → Playbook → Fix Executor |
| Chat HIL | Engineers can negotiate the fix strategy via chat before approving |
| Post-fix validation | Polls ADF run result every 15 s (up to 5 min) to confirm success |
| Experience learning | Saves resolved incidents as lessons; feeds future RCA agents |
| Auto-approve rules | Optional rules to approve low-risk, high-confidence fixes automatically |

### Architecture Diagram

```
┌──────────────────────────────────────────────────────────────────────┐
│                         DataPulse Platform                           │
│                                                                      │
│  Webhook / ADF Poller                                                │
│        │                                                             │
│        ▼                                                             │
│  ┌─────────────┐   ┌──────────────────────────────────────────────┐ │
│  │  FastAPI     │   │            Agent Chain (async)               │ │
│  │  (main.py)  │──▶│  Agent 0 (Pre-Validation, optional)          │ │
│  │             │   │      ↓                                        │ │
│  │  REST API   │   │  Agent 1: Signal Fusion                       │ │
│  │  WebSocket  │   │      ↓  (creates incident)                   │ │
│  └─────────────┘   │  Agent 2: Root Cause Analysis                │ │
│        │           │      ↓                                        │ │
│        │           │  Agent 3: Playbook Selection                  │ │
│        │           │      ↓  (status → AWAITING_HIL)              │ │
│        │           │  ◀── HIL Hard Stop ──────────────────────────│ │
│        │           │      ↓  (on approval)                        │ │
│        │           │  Agent 4: Fix Executor + Post-Fix Validation  │ │
│        │           └──────────────────────────────────────────────┘ │
│        │                                                             │
│        ▼                                                             │
│  ┌─────────────────────────────────────────────────────────────┐    │
│  │  Azure SQL Database (7 tables)                              │    │
│  │  shdp_incidents · shdp_quarantine · shdp_chat_sessions      │    │
│  │  shdp_experiences · shdp_fix_rules · shdp_strategy_library  │    │
│  │  shdp_notifications                                         │    │
│  └─────────────────────────────────────────────────────────────┘    │
│                                                                      │
│  External Integrations                                               │
│  ┌─────────────┐   ┌──────────────────┐   ┌──────────────────────┐ │
│  │ Azure OpenAI│   │ Azure Data Factory│   │ Azure Blob Storage   │ │
│  │ GPT-4o      │   │ SDK + REST API   │   │ (file-level fixes)   │ │
│  └─────────────┘   └──────────────────┘   └──────────────────────┘ │
└──────────────────────────────────────────────────────────────────────┘

Frontend: React + Vite + Tailwind CSS (port 5173)
Backend:  FastAPI + Uvicorn (port 8000)
```

### Technology Stack

| Layer | Technology |
|---|---|
| Backend framework | FastAPI (Python 3.10+) |
| ORM | SQLAlchemy |
| AI | Azure OpenAI GPT-4o |
| Pipeline integration | Azure Data Factory SDK + REST API 2018-06-01 |
| Database | Azure SQL Server (mssql+pyodbc) |
| Real-time | WebSocket (FastAPI native) |
| Frontend | React 18 + Vite + Tailwind CSS |
| Auth to Azure | Service Principal (client_id + secret) |

---

## 2. Prerequisites & Environment Setup

### System Requirements

- Python 3.10 or higher
- Node.js 18+ and npm
- ODBC Driver 17 or 18 for SQL Server (for `pyodbc`)
- Access to Azure subscription with:
  - Azure OpenAI resource with GPT-4o deployment
  - Azure SQL Database (or SQL Server)
  - Azure Data Factory instance (optional but required for fix execution)
  - Service Principal with Contributor role on ADF resource group

### Install ODBC Driver (Windows)

Download and install **Microsoft ODBC Driver 18 for SQL Server** from the Microsoft download center. Verify with:

```powershell
Get-OdbcDriver -Name "ODBC Driver*SQL Server" | Select Name
```

### Environment Variables

Copy `.env.example` to `.env` in the `SHDP/backend/` directory and fill in every value:

```env
# ── REQUIRED ─────────────────────────────────────────────────────────
# Azure OpenAI — GPT-4o endpoint
AZURE_OPENAI_API_KEY=your_openai_api_key_here

# Azure SQL connection string (SQLAlchemy format)
# Example: mssql+pyodbc://user:pass@server.database.windows.net/dbname?driver=ODBC+Driver+18+for+SQL+Server
AZURE_SQL_CONN=mssql+pyodbc://...

# ── OPTIONAL: behaviour ───────────────────────────────────────────────
# URL of the frontend (used in notification links)
DASHBOARD_URL=http://localhost:5173

# "auto" = agents run without needing explicit trigger
# "manual" = an operator must manually kick off agents
FIX_MODE=auto

# Seconds to wait before a standard retry (default: 300)
RETRY_DELAY_SECONDS=300

# Seconds to wait before retry when source is unavailable (default: 1800)
SOURCE_RETRY_DELAY_SECONDS=1800

# ── OPTIONAL: ADF integration ─────────────────────────────────────────
# Service Principal credentials for ADF enrichment and fix execution
# If omitted, agents still work but have no live ADF context
AZURE_CLIENT_ID=your_sp_client_id
AZURE_CLIENT_SECRET=your_sp_client_secret
AZURE_TENANT_ID=your_tenant_id
AZURE_SUBSCRIPTION_ID=your_subscription_id

# ADF resource identifiers
AZURE_RESOURCE_GROUP=your_resource_group
AZURE_FACTORY_NAME=your_adf_name

# Storage account for file-level fixes (e.g. encoding_patch)
AZURE_STORAGE_ACCOUNT_NAME=your_storage_account
```

### Variable Reference Table

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `AZURE_OPENAI_API_KEY` | Yes | — | GPT-4o inference |
| `AZURE_SQL_CONN` | Yes | — | SQLAlchemy connection string |
| `DASHBOARD_URL` | No | `http://localhost:5173` | Notification hyperlinks |
| `FIX_MODE` | No | `auto` | Agent chain trigger mode |
| `RETRY_DELAY_SECONDS` | No | `300` | Retry wait time |
| `SOURCE_RETRY_DELAY_SECONDS` | No | `1800` | Source-unavailable retry |
| `AZURE_CLIENT_ID` | No* | — | Service Principal |
| `AZURE_CLIENT_SECRET` | No* | — | Service Principal |
| `AZURE_TENANT_ID` | No* | — | Azure tenant |
| `AZURE_SUBSCRIPTION_ID` | No* | — | Azure subscription |
| `AZURE_RESOURCE_GROUP` | No* | — | ADF resource group |
| `AZURE_FACTORY_NAME` | No* | — | ADF instance name |
| `AZURE_STORAGE_ACCOUNT_NAME` | No | — | Blob storage for file fixes |

*Required for ADF enrichment and automated fix execution.

---

## 3. Local Startup

### Backend

```powershell
# From the repo root
cd SHDP\backend

# Create and activate virtual environment
python -m venv venv
.\venv\Scripts\Activate.ps1

# Install dependencies
pip install -r requirements.txt

# Copy and configure environment
Copy-Item .env.example .env
notepad .env   # fill in AZURE_OPENAI_API_KEY and AZURE_SQL_CONN at minimum

# Start the API server
uvicorn main:app --reload --port 8000
```

Successful startup output:

```
INFO:     Started server process
INFO:     Waiting for application startup.
INFO:     Application startup complete.
INFO:     Uvicorn running on http://0.0.0.0:8000
```

### Frontend

```powershell
# From the repo root (separate terminal)
cd SHDP\frontend

npm install
npm run dev
```

Successful startup output:

```
  VITE v5.x.x  ready in 300ms
  ➜  Local:   http://localhost:5173/
```

### Verify Health

```powershell
Invoke-RestMethod http://localhost:8000/health
```

Expected response (all systems nominal):

```json
{
  "status": "healthy",
  "database": "connected",
  "openai": "configured",
  "timestamp": "2026-05-04T14:00:00Z"
}
```

Degraded response (some env vars missing — agents will fail gracefully but system boots):

```json
{
  "status": "degraded",
  "database": "connected",
  "openai": "not configured"
}
```

### Send a Test Webhook

```powershell
$body = @{
    pipeline_name  = "test_pipeline"
    error_message  = "Arithmetic overflow converting expression to data type int"
    error_code     = "SQL_OVERFLOW"
    run_id         = "test_run_001"
} | ConvertTo-Json

Invoke-RestMethod -Method POST `
    -Uri http://localhost:8000/ingest `
    -ContentType "application/json" `
    -Body $body
```

Navigate to `http://localhost:5173` to watch the incident appear and agents progress in real time.

### Interactive API Documentation

FastAPI's built-in Swagger UI is available at `http://localhost:8000/docs` while the server is running.

---

## 4. Incident Lifecycle Walkthrough

Every incident progresses through a defined set of statuses. The diagram below shows every valid transition:

```
Webhook / ADF Poller
        │
        ▼
   DETECTING ──────────────────────────────────────────┐
        │  (Agent 1: Signal Fusion)                    │ Duplicate
        ▼                                              │ → returns
  RCA_IN_PROGRESS                                      │   existing
        │  (Agent 2: RCA)                              │   incident ID
        ▼
 PLAYBOOK_IN_PROGRESS
        │  (Agent 3: Playbook)
        ▼
  AWAITING_HIL ◀──────────────────── Chat HIL loop
        │                            (Engineer sends message
        │                             → Agent 3 repropose
        │                             → Engineer re-reviews)
        ├─── Engineer approves ──────────────────────────────▶ FIXING
        │                                                         │
        │                                                    Post-fix validation
        │                                                    (polls every 15 s,
        │                                                     max 20 attempts)
        │                                                         │
        │                                              ┌──────────┴──────────┐
        │                                              ▼                     ▼
        │                                          RESOLVED             FIX_FAILED
        │
        ├─── Engineer rejects (no feedback) ─────────────────▶ REJECTED
        │
        └─── Engineer rejects (with feedback) ───────────────▶ RCA_IN_PROGRESS
                                                               (rework cycle)

Terminal status for manual-only strategies:
  AWAITING_HIL ──▶ AWAITING_MANUAL_FIX
```

### Stage-by-Stage Detail

#### Stage 1: DETECTING

**Trigger:** Webhook arrives at `POST /ingest`, or background ADF poller finds a failed run.

**What happens:**
- Payload is normalised and enriched with live ADF data (activity run logs, dataflow scripts, pipeline definition).
- If the same pipeline already has an active incident (status = DETECTING, RCA_IN_PROGRESS, PLAYBOOK_IN_PROGRESS, or AWAITING_HIL), the existing incident ID is returned — no duplicate is created.
- If a `validation_summary` field is present (data quality failure), Agent 0 (Pre-Validation) classifies bad rows and groups error types before proceeding.
- Agent 1 (Signal Fusion) assigns a priority (P0–P3) and writes a human-readable summary.

**Key fields set:** `priority`, `summary`, `platform_hint`, `pipeline_name`, `error_message`, `error_code`

#### Stage 2: RCA_IN_PROGRESS

**What happens:**
- Agent 2 receives the full enriched payload plus any lessons from past similar incidents.
- It issues a GPT-4o prompt with all available context: error message, error code, ADF activity logs, dataflow script, pipeline schema, past experience.
- Output is a structured hypothesis with a confidence score (0.0–1.0) and evidence list.
- If GPT-4o fails, pattern-matching fallback covers seven common ADF error types automatically.

**Error categories produced:** `connection_failure`, `schema_mismatch`, `data_quality`, `permission_error`, `unknown`

**Key fields set:** `rca_hypothesis`, `rca_confidence`, `rca_evidence` (JSON array), `rca_error_category`

**RCA confidence scale:**

| Score | Meaning |
|---|---|
| 0.9 – 1.0 | Definitive match — error code + message are unambiguous |
| 0.7 – 0.89 | High confidence — strong indicators in logs |
| 0.5 – 0.69 | Moderate — some evidence, manual review recommended |
| < 0.5 | Low — fallback heuristic used; verify before approving fix |

#### Stage 3: PLAYBOOK_IN_PROGRESS

**What happens:**
- Agent 3 receives the RCA result plus any prior engineer feedback (if this is a rework cycle).
- It reasons freely about the best fix strategy — it is not restricted to a fixed list.
- Output includes: `fix_strategy` (snake_case key), ordered `fix_steps`, markdown `fix_instructions`, and a dry-run safety assessment (`dry_run_result`: safe / unsafe / unknown).
- A ChatSession is created so engineers can ask questions or negotiate before approving.

**Key fields set:** `fix_strategy`, `fix_steps`, `fix_instructions`, `dry_run_result`, `dry_run_reasoning`

#### Stage 4: AWAITING_HIL (Hard Stop)

**What happens:**
- Status is set to AWAITING_HIL. Nothing else runs until an engineer acts.
- A notification is pushed: "Fix ready for `{pipeline}` — strategy=`{strategy}`. Awaiting approval."
- The engineer can either:
  - **Review and approve/reject** via the HIL panel.
  - **Use Chat HIL** to message the agent, ask for a different strategy, or request clarification. The agent repropose, and the cycle repeats until the engineer is satisfied.

**Key operational rule:** This is a hard stop. The fix executor (`Agent 4`) is never called until `POST /hil/decision` receives `decision=approved`.

#### Stage 5: FIXING

**What happens (after approval):**
- Fix Executor looks up the approved `fix_strategy` in its STRATEGY_HANDLERS map.
- If the strategy is novel (negotiated via Chat HIL and not in the built-in map), it is saved to `shdp_strategy_library` and hot-registered.
- The strategy handler executes (API calls, ADF patches, SQL alterations, etc.).
- The pipeline is triggered and the run ID is saved as `post_fix_run_id`.
- Post-fix validation polls ADF every 15 seconds for up to 20 attempts (~5 minutes).

#### Stage 6: RESOLVED or FIX_FAILED

**RESOLVED:** ADF run status = `Succeeded`. Experience record is saved with `outcome=resolved`.

**FIX_FAILED:** ADF run status = `Failed` or validation timed out. The activity-level error is fetched from ADF and saved. Experience record saved with `outcome=failed`. An engineer must manually intervene or re-trigger a new incident.

**AWAITING_MANUAL_FIX:** Set when the selected strategy has no automated executor. The engineer must follow the `fix_instructions` markdown manually, then close the incident.

---

## 5. HIL Approval / Rejection Workflow

### Approval Flow

```
Engineer opens IncidentDetail page (http://localhost:5173)
        │
        ▼
Reviews:
  • RCA hypothesis and confidence score
  • Evidence list
  • Fix strategy name
  • Step-by-step fix_steps
  • fix_instructions (full markdown guide)
  • dry_run_result (safe / unsafe / unknown)
  • dry_run_reasoning
        │
        ├── Satisfied → clicks Approve
        │         │
        │         ▼
        │   POST /hil/decision
        │   { "incident_id": "...", "decision": "approved", "engineer_email": "..." }
        │         │
        │         ▼
        │   Status → FIXING → (executor runs) → RESOLVED / FIX_FAILED
        │
        └── Not satisfied → see rejection or chat flows below
```

### Rejection Flow (No Feedback)

```
Engineer clicks Reject (no feedback provided)
        │
        ▼
POST /hil/decision
{ "incident_id": "...", "decision": "rejected" }
        │
        ▼
Status → REJECTED (terminal; incident is closed)
```

### Rejection Flow (With Feedback — Rework Cycle)

```
Engineer clicks Reject and provides feedback text
        │
        ▼
POST /hil/decision
{ "incident_id": "...", "decision": "rejected",
  "feedback": "The data_truncation_fix is too disruptive; try null_handling_patch instead" }
        │
        ▼
Status → RCA_IN_PROGRESS
        │
        ▼  (Agent 2 re-runs with engineer feedback injected)
PLAYBOOK_IN_PROGRESS
        │
        ▼  (Agent 3 repropose, respects feedback)
AWAITING_HIL (engineer reviews again)
```

This rework cycle can repeat indefinitely until the engineer approves, rejects permanently, or the incident is deleted.

### Chat HIL Flow

Chat HIL allows negotiating the fix **before** making a formal approve/reject decision. The chat thread persists in a `ChatSession` record.

```
Engineer types a message in the Chat panel
        │
        ▼
POST /hil/chat
{ "incident_id": "...", "message": "Can you try encoding_patch instead?" }
        │
        ▼
Agent 3 repropose (reads full message history for context)
Responds with updated fix_strategy + rationale
        │
        ▼
Engineer reads response (via GET /hil/session/{incident_id})
        │
        ├── Happy with reproposal → POST /hil/decision with decision=approved
        └── Wants more negotiation → POST /hil/chat again
```

**Chat session states:** `active` → `approved` / `rejected` (set when HIL decision is submitted).

### API Reference for HIL Endpoints

```
POST /hil/decision
Body: {
  "incident_id": "string",
  "decision": "approved" | "rejected",
  "engineer_email": "string",        // optional
  "feedback": "string"               // optional — triggers rework if rejected
}

POST /hil/chat
Body: {
  "incident_id": "string",
  "message": "string"
}

GET /hil/session/{incident_id}
Returns: ChatSession with messages array, latest_proposal, approval_round
```

---

## 6. All 25 Fix Strategies

Strategies are grouped by category. Each entry documents: **what it does**, **when it is selected**, and **what automated actions are taken**.

---

### Category 1 — Transient / Runtime (3 strategies)

#### 1. `retry`
**What it does:** Re-triggers the exact same pipeline run immediately with no changes.  
**Selected when:** Transient network blip, ADF internal timeout, intermittent resource contention.  
**Automated action:** Calls ADF `createRun` API on the existing pipeline, saves the new `run_id`, polls for success.

#### 2. `retry_with_delay`
**What it does:** Waits `RETRY_DELAY_SECONDS` (default 5 minutes) then retriggers.  
**Selected when:** Source system is briefly unavailable, a resource lock needs time to release.  
**Automated action:** `asyncio.sleep(RETRY_DELAY_SECONDS)` → `createRun` → post-fix validation.

#### 3. `incremental_retry`
**What it does:** Reruns only from the failed activity rather than restarting the entire pipeline.  
**Selected when:** Pipeline has expensive upstream stages that succeeded; only the final activity failed.  
**Automated action:** ADF `rerunActivity` API call targeting the specific failed activity node.

---

### Category 2 — Schema & Data Type (5 strategies)

#### 4. `schema_patch`
**What it does:** Widens a dataflow column's data type to accept the incoming data (e.g. `string(50)` → `string(255)`, `integer` → `long`).  
**Selected when:** RCA identifies a type overflow or implicit cast failure in a Copy Activity or Data Flow.  
**Automated action:** Fetches dataflow definition via ADF REST API → edits the `typeProperties.typeConversion` or column mapping → publishes updated dataflow → triggers pipeline.

#### 5. `missing_column_patch`
**What it does:** Adds a `derivedColumn` transformation that outputs `null()` for a column present in the sink but absent from the source.  
**Selected when:** Source schema has fewer columns than the sink schema; adding a nullable column avoids the mapping error.  
**Automated action:** Patches dataflow JSON to inject a derived-column expression → publishes → retriggers.

#### 6. `null_handling_patch`
**What it does:** Wraps a problematic column expression with `coalesce(col, default_value)` in the dataflow to handle unexpected NULLs.  
**Selected when:** A NOT NULL sink constraint rejects incoming NULL values from the source.  
**Automated action:** Locates the column in the dataflow script → wraps expression → publishes → retriggers.

#### 7. `date_format_patch`
**What it does:** Swaps the date format string in a `toDate()` or `toTimestamp()` dataflow call (e.g. `'dd/MM/yyyy'` ↔ `'MM/dd/yyyy'`).  
**Selected when:** RCA detects a date parse failure; the format in the dataflow does not match the source data's actual date layout.  
**Automated action:** Finds the malformed `toDate()` call in dataflow scriptLines → substitutes the correct format string → publishes → retriggers.

#### 8. `encoding_patch`
**What it does:** Changes the `encodingName` property of the source dataset (e.g. `UTF-8` → `Windows-1252` or vice versa).  
**Selected when:** Special characters (accents, currency symbols) are corrupted or cause parse failures because the dataset encoding does not match the file's actual encoding.  
**Automated action:** Fetches the ADF dataset JSON → patches `typeProperties.encodingName` → updates dataset → retriggers pipeline.

---

### Category 3 — Auth & Credentials (3 strategies)

#### 9. `credential_rotation`
**What it does:** Lists linked services in ADF, signals that credential rotation is needed (logs a structured alert), then retries the pipeline assuming credentials have been refreshed out-of-band.  
**Selected when:** HTTP 401 / 403 errors that are not a missing permission (key/secret likely expired).  
**Automated action:** Lists linked services → logs rotation intent to agent_log → waits for external rotation → retriggers.

#### 10. `linked_service_reauth`
**What it does:** Identifies the linked service that failed and retries, relying on Azure AD token refresh (for OAuth / Managed Identity scenarios where the token simply expired).  
**Selected when:** Intermittent authentication timeout on a linked service that uses Azure AD tokens.  
**Automated action:** Fetches linked service definition → logs identity → retriggers pipeline (new token fetched by ADF at runtime).

#### 11. `managed_identity_patch`
**What it does:** Updates the linked service's authentication type from `ServicePrincipal` or `Basic` to `ManagedServiceIdentity`.  
**Selected when:** Persistent auth failures where using the assigned managed identity is a more robust and rotation-free solution.  
**Automated action:** Patches linked service `typeProperties.authenticationType` to `ManagedServiceIdentity` via ADF REST API → retriggers.

---

### Category 4 — Connectivity & Network (4 strategies)

#### 12. `integration_runtime_restart`
**What it does:** Restarts the self-hosted Integration Runtime (IR), polls until its status returns to `Online`, then retriggers.  
**Selected when:** IR node health check reports `Offline` or `Limited`; network connectivity from IR host to data source is intermittent.  
**Automated action:** REST POST to IR node restart endpoint → polls IR status every 30 s (max 10 attempts) → retriggers when Online.

#### 13. `connection_timeout_patch`
**What it does:** Increases the `connectionTimeout` property on the sink activity's settings.  
**Selected when:** Sink (e.g. SQL Database) accepts connections but the pipeline's default timeout is too short for the current data volume.  
**Automated action:** Fetches pipeline JSON → locates sink activity → bumps `connectionTimeout` → publishes → retriggers.

#### 14. `source_unavailable_retry`
**What it does:** Waits `SOURCE_RETRY_DELAY_SECONDS` (default 30 minutes) for the source system to recover, then retriggers.  
**Selected when:** Source is known to have a maintenance window or is temporarily down.  
**Automated action:** `asyncio.sleep(SOURCE_RETRY_DELAY_SECONDS)` → retriggers.

#### 15. `firewall_bypass_flag`
**What it does:** Sets the `allowAzureServiceAccess` flag on the linked service to allow ADF's internal IPs.  
**Selected when:** Firewall rules on the target Azure resource are blocking ADF's traffic.  
**Automated action:** Patches the linked service with the bypass flag → retriggers.

---

### Category 5 — Data Quality (4 strategies)

#### 16. `duplicate_key_fix`
**What it does:** Switches the sink from INSERT to UPSERT mode (merge on primary key), eliminating `PRIMARY KEY constraint violation` errors.  
**Selected when:** Re-running a pipeline would attempt to insert rows that already exist in the destination table.  
**Automated action:** Patches Copy Activity `writeBehavior` from `insert` to `upsert` → sets `upsertSettings.keyColumns` → retriggers.

#### 17. `data_truncation_fix`
**What it does:** Executes an `ALTER TABLE` to widen the target column (e.g. `DECIMAL(2,0)` → `DECIMAL(3,0)`, `VARCHAR(50)` → `VARCHAR(255)`) then retriggers the pipeline.  
**Selected when:** `Arithmetic overflow` or `String or binary data would be truncated` error where the destination column is too narrow for the incoming data.  
**Automated action:** Parses column name and type from error message → runs `ALTER TABLE` on Azure SQL via `pyodbc` → retriggers.

#### 18. `empty_source_fix`
**What it does:** Checks whether the source is actually empty and marks the pipeline run as a no-op success if so (zero rows is not an error).  
**Selected when:** The pipeline fails on a row-count assertion or tries to process an empty file/table.  
**Automated action:** Queries source row count → if 0, marks incident RESOLVED without running pipeline; otherwise retriggers.

#### 19. `row_count_validation_fix`
**What it does:** Adds a pre-insert row count validation check inside the dataflow to gate the insert step.  
**Selected when:** Data volume expectations are violated; downstream processing needs assurance that source has sufficient data.  
**Automated action:** Patches dataflow to add a conditional split on row count → publishes → retriggers.

---

### Category 6 — Configuration (4 strategies)

#### 20. `parameter_fix`
**What it does:** Updates a pipeline parameter value and retriggers with the corrected value.  
**Selected when:** A pipeline parameter (e.g. file path, table name, date range) was passed incorrectly when the run was originally triggered.  
**Automated action:** Identifies the malformed parameter from the error message → patches `createRun` request with corrected parameter → retriggers.

#### 21. `trigger_reconfiguration`
**What it does:** Reconfigures the ADF trigger (schedule or storage event) and retriggers manually.  
**Selected when:** The pipeline's trigger fired with incorrect configuration (wrong schedule, wrong blob path).  
**Automated action:** Fetches trigger definition → patches `typeProperties` → updates trigger → retriggers pipeline once manually.

#### 22. `activity_timeout_patch`
**What it does:** Increases the `timeout` property on the failing activity.  
**Selected when:** An activity times out on large datasets that take longer than the currently configured limit.  
**Automated action:** Fetches pipeline JSON → locates failing activity → increases `policy.timeout` → publishes → retriggers.

#### 23. `dependency_fix`
**What it does:** Waits for an upstream dependency pipeline to complete before retriggering the current pipeline.  
**Selected when:** The pipeline depends on data produced by another pipeline that had not completed when this pipeline was triggered.  
**Automated action:** Polls upstream pipeline run status every 60 s → retriggers current pipeline when upstream reaches `Succeeded`.

---

### Category 7 — Resource & Capacity (2 strategies)

#### 24. `compute_scale_up`
**What it does:** Scales up the compute resource (Azure IR worker count, Databricks cluster size, etc.) and retriggers.  
**Selected when:** Out-of-memory errors, slow throughput, or compute throttling on large datasets.  
**Automated action:** Updates IR or compute resource configuration via Azure REST API → waits for scale completion → retriggers.

#### 25. `storage_quota_fix`
**What it does:** Logs a structured quota increase request and sets incident status to AWAITING_MANUAL_FIX, since quota increases require Azure Support.  
**Selected when:** `StorageErrorCode: ContainerQuotaExceeded` or similar errors.  
**Automated action:** Logs detailed storage metrics to agent_log → sets `fix_steps` with Azure portal instructions → transitions to AWAITING_MANUAL_FIX.

---

### Additional Embedded-Delimiter & Data Quality Strategies

These may be selected by Agent 3 when dealing with CSV/delimited data issues:

| Strategy | What It Does |
|---|---|
| `pipeline_fault_tolerance_patch` | Enables `skipIncompatibleRow` on Copy Activity — bad rows are skipped and written to a reject log instead of aborting the run |
| `dataflow_truncate_patch` | Adds `truncate: true` to the sink in the dataflow — clears the destination table before insert, preventing PRIMARY KEY duplicates on rerun |
| `check_constraint_drop` | Drops a CHECK constraint on the target table that is rejecting valid business data |
| `correct_and_rerun` | Corrects specific bad rows in the source (or quarantine log), then retriggers |
| `manual_intervention` | Used as a fallback for unknown or highly contextual errors; sets AWAITING_MANUAL_FIX with full GPT-written instructions |

---

## 7. WebSocket & Notification System

### WebSocket Endpoints

DataPulse has two WebSocket channels:

| Endpoint | Purpose |
|---|---|
| `ws://localhost:8000/ws/incidents/{incident_id}` | Live incident detail stream (agent log, status changes) |
| `ws://localhost:8000/ws/notifications` | Global notification bell (unread count) |

### Incident WebSocket — Message Format

Every agent action is broadcast as a structured message on the incident's channel:

```json
{
  "type": "incident_update",
  "incident_id": "3f7a91bc-...",
  "status": "RCA_IN_PROGRESS",
  "log_entry": {
    "timestamp": "2026-05-04T14:32:10.123Z",
    "agent": "RCA",
    "action": "completed",
    "detail": "Hypothesis: Arithmetic overflow in DECIMAL column. Confidence: 0.87"
  }
}
```

Frontend components subscribe to this channel and render each log entry in the AgentLog panel in real time.

### Notification WebSocket — Message Format

```json
{
  "type": "notification",
  "unread_count": 3
}
```

The NotificationBell component re-fetches unread notifications from `GET /notifications` when it receives this message.

### Notification REST Endpoints

```
GET  /notifications             → Returns last 20 unread notifications
POST /notifications/{id}/read   → Marks a notification as read
```

### Notification Messages (by lifecycle stage)

| Trigger | Message |
|---|---|
| New incident created (P0) | `[P0] New incident: {pipeline} — {summary}` |
| New incident created (P1–P3) | `[P{n}] New incident: {pipeline} — {summary}` |
| RCA complete | `RCA complete for {pipeline}: {error_category}` |
| Fix ready for approval | `Fix ready for {pipeline} — strategy={strategy}. Awaiting approval.` |
| Approved | `Fix approved by {engineer} — executing for {pipeline}` |
| Rejected with feedback | `Fix rejected by {engineer} — reworking with feedback for {pipeline}` |
| Rejected (permanent) | `Fix rejected by {engineer} for {pipeline}` |

### WebSocket Connection Lifecycle

The frontend AgentLog component manages reconnection automatically. On disconnect, it retries with exponential back-off. The backend maintains active connection sets in memory (`ConnectionManager`) — connections are not persisted across server restarts.

### Connection Manager Internals

- Active connections stored in a `dict[str, set[WebSocket]]` keyed by `incident_id`.
- Broadcast is synchronous (`broadcast_notification_sync`) to avoid blocking the agent chain's async loop.
- A failed broadcast (client disconnected) is caught silently and the socket is removed from the active set.

---

## 8. Troubleshooting Guide

### Diagnostic Checklist

Before diving into specific errors, run these three checks:

1. **Health endpoint:** `GET http://localhost:8000/health` — confirms DB and OpenAI connectivity.
2. **Backend logs:** Watch the terminal running `uvicorn` for `[AUDIT]` and `[adf_poller]` lines.
3. **Agent log panel:** Open the incident detail in the UI — every agent step is logged with a timestamp.

---

### Common Issues & Resolutions

#### No incident is created when webhook is sent

| Check | Resolution |
|---|---|
| Is the request body valid JSON? | Use `Content-Type: application/json` header; validate JSON with a linter. |
| Is the database reachable? | Check `AZURE_SQL_CONN`; run health endpoint; verify SQL Server firewall allows your IP. |
| Is `pipeline_name` missing from payload? | DataPulse requires at minimum `pipeline_name`. Add it to the payload. |

#### Incident stuck at DETECTING

The agent chain did not start. Possible causes:

- `AZURE_OPENAI_API_KEY` is missing or invalid — check health endpoint and look for `openai: not configured`.
- Database write failed during Signal Fusion — check backend logs for SQLAlchemy errors.
- `FIX_MODE=manual` — agents require a manual trigger; change to `auto` for autonomous operation.

#### Incident stuck at RCA_IN_PROGRESS or PLAYBOOK_IN_PROGRESS

The GPT-4o call is hanging or failed:

- Check OpenAI API key quota and rate limits.
- Backend logs will show the exception from the failed GPT call.
- The system will apply pattern-matching fallback after the API call fails — if the incident is truly stuck, the fallback also failed, which means the database is unreachable or the incident record was lost.

#### HIL decision returns 404

The `incident_id` in the request body does not exist in the database. Verify using `GET /incidents/{incident_id}`.

#### Fix executes but pipeline still fails (FIX_FAILED)

1. Open the incident detail — the `post_fix_result` and updated `agent_log` entries will include the ADF activity-level error message.
2. The fix strategy addressed the wrong symptom — check the `rca_confidence` score; if below 0.7, the RCA was uncertain.
3. Reject with feedback explaining what the actual error was. The rework cycle will start a new, more informed RCA.

#### ADF enrichment not working (no activity log data in RCA)

All five ADF variables (`AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `AZURE_RESOURCE_GROUP`, `AZURE_FACTORY_NAME`) must be set. A single missing variable disables ADF enrichment entirely.

Check with:

```powershell
$env:AZURE_CLIENT_ID
$env:AZURE_FACTORY_NAME
```

#### WebSocket not updating in the browser

- Ensure both backend (port 8000) and frontend (port 5173) are running.
- Check for CORS errors in the browser console — the backend allows `*` by default in development.
- If behind a proxy, ensure the proxy passes `Upgrade: websocket` and `Connection: Upgrade` headers.

#### Background ADF poller not creating incidents

The poller (`[adf_poller]`) runs every 60 seconds and looks for failed runs in the last 2 minutes. If no incidents appear:

- Verify all 6 ADF env variables are set.
- The poller logs `[adf_poller] checked, N new incidents` each cycle — if N is always 0, the Service Principal may not have access to the ADF resource.
- Ensure the Service Principal has at least **Data Factory Contributor** role on the resource group.

---

### Common ADF Error Patterns & Expected Strategies

| Error Message Pattern | Expected RCA Category | Likely Fix Strategy |
|---|---|---|
| `Arithmetic overflow converting expression to data type` | `data_quality` | `data_truncation_fix` |
| `String or binary data would be truncated` | `data_quality` | `data_truncation_fix` |
| `Violation of PRIMARY KEY constraint` | `data_quality` | `duplicate_key_fix` or `dataflow_truncate_patch` |
| `Cannot insert the value NULL into column` | `data_quality` | `null_handling_patch` |
| `Invalid character value for cast specification` | `data_quality` | `date_format_patch` or `encoding_patch` |
| `The conversion of a varchar data type to a datetime data type` | `data_quality` | `date_format_patch` |
| `CHECK constraint` violated | `data_quality` | `check_constraint_drop` |
| `Login failed`, `Access denied`, HTTP 401 | `permission_error` | `credential_rotation` or `linked_service_reauth` |
| `Connection timed out`, `Network unreachable` | `connection_failure` | `integration_runtime_restart` or `retry_with_delay` |
| `Source contains 0 rows` | `data_quality` | `empty_source_fix` |

---

### Known Limitations

| Limitation | Workaround |
|---|---|
| ADF enrichment requires a 2018-06-01 API version | Not configurable — this is hardcoded and matches current ADF GA versions |
| Post-fix validation timeout is ~5 minutes | Long-running pipelines (>5 min) will report `TimedOut` even if they eventually succeed. Check ADF portal directly. |
| Chat HIL messages are not streamed | Agent response is a single reply; multi-turn negotiation requires multiple `POST /hil/chat` calls |
| Background poller has a 2-minute detection window | A pipeline that fails and recovers within 2 minutes may not be detected. Wire ADF alert rules to the webhook for full coverage. |
| Novel strategies from Chat HIL run once before being registered | If the same novel strategy is approved on two concurrent incidents simultaneously, there may be a registration race. Unlikely in practice. |
| WebSocket connections are not persisted across server restarts | Clients must reconnect — the React frontend handles this automatically. |
| Auto-approve rules do not override P0 incidents | P0 incidents always go to AWAITING_HIL regardless of fix rule settings. |

---

## 9. Production Deployment Checklist

### Infrastructure

- [ ] Azure SQL Database provisioned (General Purpose tier or higher recommended)
- [ ] Azure OpenAI resource created with GPT-4o deployment; deployment name matches config
- [ ] ADF instance exists with at least one pipeline
- [ ] Service Principal created in Azure AD with:
  - [ ] **Data Factory Contributor** on the ADF resource group
  - [ ] **Storage Blob Data Contributor** on the storage account (if using file-level fixes)
  - [ ] **SQL DB Contributor** on the Azure SQL resource (if using `data_truncation_fix`)
- [ ] ODBC Driver 18 for SQL Server installed on the server running DataPulse

### Application Configuration

- [ ] All required env variables set (never in code — use Azure Key Vault or a secrets manager)
- [ ] `DASHBOARD_URL` points to the production frontend URL
- [ ] `FIX_MODE=auto` confirmed intentional (or set to `manual` if you want all fixes to require explicit trigger)
- [ ] `RETRY_DELAY_SECONDS` and `SOURCE_RETRY_DELAY_SECONDS` tuned to your pipeline SLAs
- [ ] ADF alert rules wired to `POST /ingest` webhook URL for every critical pipeline

### Database

- [ ] `AZURE_SQL_CONN` uses a dedicated application user — not the server admin
- [ ] Application user has: `SELECT, INSERT, UPDATE, DELETE` on `shdp_*` tables; `ALTER TABLE` on target data tables if `data_truncation_fix` is enabled
- [ ] Database migrations ran successfully (check that all 7 `shdp_` tables exist)
- [ ] Connection string uses `Encrypt=yes;TrustServerCertificate=no` in production

### Serving

- [ ] Backend runs behind a reverse proxy (nginx / Azure API Management / Application Gateway)
- [ ] TLS termination configured on the proxy — never run FastAPI with plain HTTP in production
- [ ] WebSocket upgrade headers (`Upgrade`, `Connection`) are passed through the proxy
- [ ] Backend is not exposed on port 8000 directly; only the proxy is internet-facing
- [ ] Process manager (systemd, supervisord, Azure App Service) ensures backend restarts on crash
- [ ] Frontend built with `npm run build` and served as static files — not via `npm run dev`

### Frontend Build

```bash
cd SHDP/frontend
npm run build
# dist/ directory contains the static assets — serve via nginx or Azure Static Web Apps
```

### Monitoring

- [ ] Backend stdout/stderr forwarded to a log aggregator (Azure Monitor, Datadog, etc.)
- [ ] Alert on `[AUDIT] FAILED` log entries
- [ ] Alert on `health.status == "degraded"` (probe `/health` every 60 s)
- [ ] Alert on `FIX_FAILED` incident count per hour
- [ ] OpenAI API quota monitored — GPT-4o calls happen for every incident × 3 agents

### ADF Webhook Integration

Configure an ADF pipeline failure alert in Azure Monitor to call:

```
POST https://your-datapulse-domain.com/ingest
Content-Type: application/json

{
  "pipeline_name": "<pipelineName>",
  "run_id": "<runId>",
  "error_message": "<errorMessage>",
  "error_code": "<errorCode>",
  "platform_hint": "adf"
}
```

Use Azure Monitor Action Groups with a Webhook action to automate this.

---

## 10. Security Hardening

### Secrets Management

- **Never** store secrets in `.env` files committed to git. Use Azure Key Vault.
- Load secrets at runtime via the Azure Key Vault SDK or Azure App Service / Container Apps secret injection.
- Rotate `AZURE_CLIENT_SECRET` at least every 90 days; set an Azure AD notification for expiry.
- The `AZURE_SQL_CONN` connection string contains the database password — treat it as a high-sensitivity secret.

### Network Security

- Place the DataPulse backend in a private VNet; expose only through an Application Gateway or API Management instance with WAF enabled.
- Restrict the Azure SQL Server firewall to only the DataPulse backend's egress IP (or VNet service endpoint).
- Enable Private Endpoints for Azure SQL, Azure Storage, and Azure OpenAI when in production.
- The `/ingest` webhook endpoint is unauthenticated by default — add IP allowlisting or a shared webhook secret (HMAC signature) to prevent arbitrary incident injection.

### Authentication & Authorization

- The HIL endpoints (`/hil/decision`, `/hil/chat`) have no authentication in the current codebase. Add at minimum:
  - **Azure AD authentication** (OAuth 2.0 bearer token) enforced at the proxy or middleware layer.
  - Validate that the `engineer_email` in the decision matches the authenticated user's identity.
- Consider role-based access: only designated on-call engineers should be able to approve P0/P1 fixes.

### Input Validation

- The `/ingest` endpoint accepts arbitrary JSON. Any pipeline-level injection through `error_message` or `pipeline_name` fields is passed to GPT-4o prompts — these are sandboxed by the model but should be sanitised.
- Maximum payload size should be enforced at the proxy layer (recommend 1 MB limit) to prevent memory exhaustion via large webhook bodies.

### Data Security

- Agent logs stored in `shdp_incidents.agent_log` may contain fragments of raw error messages, which could include connection strings or file paths. Audit what is logged and scrub sensitive patterns before writing to the database.
- Quarantined rows in `shdp_quarantine` contain `raw_value` (raw data from the pipeline). If the pipeline processes PII, this table must be treated as a PII data store with appropriate access controls and retention policies.
- Enable Transparent Data Encryption (TDE) on Azure SQL — this is on by default for Azure SQL Database.
- Enable Azure Defender for SQL on the database to detect SQL injection attempts and anomalous queries.

### Audit Trail

- Every fix action is logged to `shdp_incidents.agent_log` (immutable append-only JSON array).
- Every HIL decision is logged with `engineer_email`, `decision`, and `decided_at` timestamp.
- Forward these audit events to an immutable log store (Azure Monitor Log Analytics workspace with log retention policy).
- Consider enabling Azure SQL Auditing to log all database queries for compliance.

### Dependency Security

- Pin all Python dependencies in `requirements.txt` with exact versions.
- Run `pip audit` or Dependabot on the repository to detect known CVEs.
- Pin Node.js dependencies; run `npm audit` before each production build.
- The `azure-mgmt-datafactory`, `openai`, and `pyodbc` packages should be kept up to date, as they interact with external services.

### Container / Process Isolation

- Run the backend as a non-root user (UID 1000) if containerised.
- Use a minimal base image (e.g. `python:3.11-slim`) and remove build tools from the final image.
- Set `read-only` filesystem where possible; only the `/tmp` directory and the application log path need write access.
- Do not mount the Azure service principal certificate or key file into the container; use the Azure Managed Identity for the container host instead, and remove `AZURE_CLIENT_SECRET` from the environment entirely.

---

*End of DataPulse Operations Playbook*
