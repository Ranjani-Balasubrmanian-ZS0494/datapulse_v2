# SHDP — Technical Context

This document captures the full technical context of the Self-Healing Pipeline Monitor: what every file does, every configuration field, every API contract, and the exact state of the system. Use this as the authoritative reference when resuming work.

---

## Repository Layout

```
SHDP/
├── backend/                Python FastAPI service
│   ├── .env                Credentials (never committed)
│   ├── config.py           Pydantic Settings
│   ├── main.py             App entry point + all routes
│   ├── pipeline_client.py  Abstract base + factory
│   ├── adf_client.py       ADF implementation
│   ├── synapse_client.py   Synapse implementation
│   ├── adf_monitor.py      PollingEngine + WebhookHandler
│   ├── agents.py           4 LLM agents
│   ├── fix_executor.py     Fix execution logic
│   ├── incident_store.py   SQL CRUD
│   ├── notifier.py         Slack + SMTP dispatcher
│   └── requirements.txt
├── frontend/               React + Vite + Tailwind
│   ├── src/
│   │   ├── App.jsx
│   │   ├── api.js
│   │   └── components/
│   │       ├── PipelineDashboard.jsx
│   │       ├── IncidentList.jsx
│   │       ├── IncidentDetail.jsx
│   │       ├── AgentLog.jsx
│   │       └── HILPanel.jsx
│   ├── package.json
│   └── vite.config.js
├── sql/
│   ├── source_schema.sql
│   ├── target_schema.sql
│   └── seed_data.sql
├── README.md
├── architecture.md
└── CONTEXT.md              (this file)
```

---

## Backend — File by File

### `config.py`

Pydantic `BaseSettings` that auto-loads from `backend/.env`. All fields have empty string defaults so the app starts without any credentials (degraded mode).

**Fields:**

| Field | Purpose |
|-------|---------|
| `AZURE_CLIENT_ID` | Service Principal client ID (shared ADF + Synapse) |
| `AZURE_CLIENT_SECRET` | Service Principal secret |
| `AZURE_TENANT_ID` | AAD tenant ID |
| `AZURE_SUBSCRIPTION_ID` | Required for ADF |
| `AZURE_RESOURCE_GROUP` | Required for ADF |
| `AZURE_FACTORY_NAME` | ADF factory name |
| `SYNAPSE_WORKSPACE_NAME` | Required for Synapse |
| `SYNAPSE_ENDPOINT` | Optional override; auto-built as `https://{workspace}.dev.azuresynapse.net` |
| `INCIDENTS_DB_CONN` | SQLAlchemy connection string (mssql+pyodbc) |
| `OPENAI_API_KEY` | GPT-4o key |
| `OPENAI_MODEL` | Default `gpt-4o` |
| `POLL_INTERVAL_MINUTES` | Default `5` |
| `FIX_MODE` | `"auto"` or `"manual"` |
| `SLACK_WEBHOOK_URL` | Incoming Webhook URL; leave blank to disable |
| `SMTP_HOST/PORT/USER/PASSWORD` | SMTP server credentials |
| `ALERT_EMAIL_FROM` | Sender address |
| `ALERT_EMAIL_TO` | Recipient(s), comma-separated |
| `DASHBOARD_URL` | Base URL embedded in notification links |

---

### `pipeline_client.py`

**`PipelineClient` (ABC)** — contract every platform must implement:

```python
platform: str           # "adf" | "synapse"
list_pipelines()        # → list[{name, id}]
get_recent_runs(name, hours=2)   # → list[{run_id, status, start_time, duration, ...}]
get_run_logs(run_id)    # → list[{activity_name, status, error, ...}]
get_pipeline_definition(name)    # → dict (full JSON definition)
trigger_pipeline(name)  # → new run_id (str)
get_run_status(run_id)  # → status str ("Succeeded" | "Failed" | "InProgress" | ...)
```

**`get_pipeline_clients()`** — factory function:
- Checks if ADF credentials are all present → instantiates `AdfClient`
- Checks if Synapse credentials are all present → instantiates `SynapseClient`
- Returns list; may be empty if no credentials configured
- Called at startup (`_init_platforms`) and lazily inside agents

---

### `adf_client.py`

Wraps `azure-mgmt-datafactory`. Uses `ClientSecretCredential` from `azure-identity`.

- `platform` → `"adf"`
- `list_pipelines()` → paginates `pipelines_client.list_by_factory()`
- `get_recent_runs()` → `pipeline_runs_client.query_by_factory()` with time filter
- `get_run_logs()` → `activity_runs_client.query_by_pipeline_run()`
- `get_pipeline_definition()` → `pipelines_client.get()`
- `trigger_pipeline()` → `pipeline_runs_client.create_run()`
- `get_run_status()` → `pipeline_runs_client.get()`

---

### `synapse_client.py`

Wraps `azure-synapse-artifacts` (`ArtifactsClient`). Endpoint: `https://{SYNAPSE_WORKSPACE_NAME}.dev.azuresynapse.net`.

- `platform` → `"synapse"`
- Mirrors the same interface as `AdfClient`

---

### `adf_monitor.py`

**`PipelineFailureEvent`** dataclass:
```python
pipeline_name: str
run_id: str
error_message: str
failed_activity: str | None
error_code: str | None
timestamp: str
platform: str = "unknown"
raw_payload: dict = field(default_factory=dict)
```

**`PollingEngine`**:
- `__init__(clients: list[PipelineClient])`
- `set_pipelines(platform, names)` — registers which pipelines to watch per platform
- `poll()` — iterates all clients, all their pipelines; calls `get_recent_runs(hours=2)`; emits `PipelineFailureEvent` for any Failed run not in `seen_run_ids`; runs `manager_agent` in a background thread

**`WebhookHandler`**:
- `parse(payload) → PipelineFailureEvent` — normalises ADF Monitor alert schema and Azure Event Grid schema

---

### `agents.py`

Four functions chained by `manager_agent`:

**`signal_fusion_agent(event)`**
- Dedup check: if an active incident exists for this pipeline, return it immediately
- GPT-4o call → `{priority: "P0"-"P3", summary: str}`
- Creates incident via `incident_store.create_incident(event)`
- Updates: `status=DETECTING`, `priority`, `agent_log`
- Fires `notifier.notify_incident_created()`

**`rca_agent(incident)`**
- Updates: `status=RCA_IN_PROGRESS`
- Fetches run logs + pipeline definition via platform-specific client
- GPT-4o call → `{hypothesis, confidence, evidence[], error_category}`
- Updates: `rca_hypothesis`, `rca_confidence`, `rca_evidence`, `rca_error_category`, `agent_log`

**`playbook_agent(incident)`**
- Updates: `status=PLAYBOOK_IN_PROGRESS`
- GPT-4o call → `{fix_strategy, fix_steps[], dry_run_result, dry_run_reasoning, requires_hil}`
- Updates: `status=AWAITING_HIL`, `fix_strategy`, `fix_steps`, `agent_log`
- Fires `notifier.notify_hil_required()`

**`manager_agent(event)`** — orchestrator (runs in background thread):
- Calls `signal_fusion → rca → playbook` in sequence
- Wraps each in try/except; on failure calls `_fail_incident()` (status=FIX_FAILED)
- Skips re-running agents if incident is already past DETECTING (dedup path)

**LLM config**: `temperature=0.2`, `response_format={"type": "json_object"}`, model from `settings.OPENAI_MODEL`

---

### `fix_executor.py`

**`execute_fix(incident)`** — entry point called from `/hil/decision` approve path:

1. Resolves platform client by `incident["platform"]`
2. If `FIX_MODE == "manual"` → always `_produce_manual_instructions()`
3. If `fix_strategy == "retry"` → `_execute_retry()`
4. Else → `_produce_manual_instructions()`

**`_execute_retry(incident, client, _log_entry)`**:
- `client.trigger_pipeline(pipeline_name)` → new run_id
- `_poll_run(client, run_id, timeout_seconds=600, poll_interval=30)`
- Succeeded → `status=RESOLVED` + `notify_incident_resolved()`
- Otherwise → `status=FIX_FAILED` + `notify_fix_failed()`

**`_produce_manual_instructions(incident, strategy, _log_entry)`**:
- Formats numbered markdown from `incident["fix_steps"]`
- `status=AWAITING_MANUAL_FIX`, `fix_instructions=<markdown>`

---

### `incident_store.py`

SQLAlchemy (mssql+pyodbc). Engine is a lazy singleton with `pool_pre_ping=True`, `pool_size=5`, `max_overflow=10`.

**Table**: `pipeline_monitor_incidents` — created with `IF NOT EXISTS`; `platform` column added via migration if missing.

**Public API**:
```python
create_incident(event) → dict
update_incident(incident_id, **fields) → dict
get_incident(incident_id) → dict          # raises KeyError if not found
list_incidents(pipeline_name=None, status=None) → list[dict]
```

JSON columns (`agent_log`, `fix_steps`, `rca_evidence`) are serialized on write and deserialized on read.

---

### `notifier.py`

**Channels** (both called via `_dispatch(subject, body)`):
- `_send_slack(message)` — POST to `SLACK_WEBHOOK_URL` via `urllib.request`; disabled if URL is blank
- `_send_email(subject, body)` — SMTP STARTTLS via `smtplib`; disabled if `SMTP_HOST` is blank

**Events fired**:
| Function | When | Content |
|----------|------|---------|
| `notify_incident_created` | After SignalFusion | Platform, pipeline, priority, error, dashboard link |
| `notify_hil_required` | After Playbook | Platform, pipeline, RCA, confidence, strategy, approval link |
| `notify_incident_resolved` | After successful retry | Platform, pipeline, strategy, engineer |
| `notify_fix_failed` | After failed retry | Platform, pipeline, strategy, manual review link |

All notification functions are fire-and-forget — exceptions are caught and printed.

---

### `main.py`

**Globals**: `_clients`, `_polling_engine`, `_pipeline_registry`

**Startup (`lifespan`)**: calls `_init_platforms()`, then `_scheduler.add_job(_run_poll, "interval", minutes=...)` and `_scheduler.start()`

**`_init_platforms()`**:
1. `_clients = get_pipeline_clients()`
2. For each client: `client.list_pipelines()` → adds `platform` field → appends to `_pipeline_registry`
3. `_polling_engine.set_pipelines(client.platform, names)`

**Routes**:

| Route | What it does |
|-------|-------------|
| `GET /health` | Returns `platforms_connected`, `pipelines_discovered`, `fix_mode`, timestamp |
| `GET /pipelines` | For each pipeline in registry: fetches latest run, checks active incidents, computes health (HEALTHY/RUNNING/FAILED/HEALING/AWAITING_APPROVAL) |
| `GET /incidents` | `incident_store.list_incidents(pipeline_name, status)` |
| `GET /incidents/{id}` | `incident_store.get_incident(id)` |
| `POST /ingest/alert` | `WebhookHandler.parse(payload)` → `manager_agent(event)` in background |
| `POST /hil/decision` | approve → `execute_fix(incident)` in background; reject → `status=REJECTED` |
| `POST /pipeline/trigger/{name}` | Routes to correct client by pipeline registry lookup |

**CORS**: `http://localhost:5173` and `http://localhost:3000`

---

## Frontend — File by File

### `api.js`

Fetch wrappers against `http://localhost:8000`:
- `getPipelines()` → GET `/pipelines` → returns `data.pipelines`
- `getIncidents(pipelineName?)` → GET `/incidents` → returns `data.incidents`
- `getIncident(id)` → GET `/incidents/{id}`
- `submitHILDecision(incidentId, decision, engineerEmail)` → POST `/hil/decision`
- `triggerPipeline(name)` → POST `/pipeline/trigger/{name}`

### `App.jsx`

State: `pipelines`, `incidents`, `selectedPipelineName`, `selectedIncidentId`, `loading`, `apiError`

- Polls `getPipelines()` + `getIncidents()` every 3 s via `setInterval`
- Filters incidents by selected pipeline
- Layout: header | left sidebar (PipelineDashboard + IncidentList) | main (IncidentDetail + AgentLog + HILPanel)

### `PipelineDashboard.jsx`

- Platform badge: ADF (blue), Synapse (purple), unknown (gray)
- Status badge: HEALTHY (green), RUNNING (blue pulse), FAILED (red), HEALING (orange pulse), AWAITING_APPROVAL (yellow)
- Hover trigger button calls `triggerPipeline(name)`

### `IncidentList.jsx`

- Priority badge: P0 (red), P1 (orange), P2 (yellow), P3 (gray)
- Platform badge: ADF (blue), Synapse (purple)
- Status chip: see `STATUS_CONFIG` in file
- Active incidents show a blue pulse dot
- `timeAgo()` helper formats relative timestamps

### `IncidentDetail.jsx`

- Shows: pipeline name, platform, run ID, error message, error code, failed activity
- RCA section: hypothesis, confidence bar, evidence list, error category
- Playbook section: strategy, numbered fix steps

### `AgentLog.jsx`

- Timeline of all entries in `incident.agent_log`
- Each entry: agent name, action, detail, timestamp
- Active/in-progress agents show animated pulse

### `HILPanel.jsx`

- Shown only when `status === AWAITING_HIL` or `AWAITING_MANUAL_FIX`
- Auto mode: "Approve & Auto-Execute" / "Reject" buttons + email input
- Manual mode: renders `fix_instructions` (markdown) + "I've Applied the Fix" / "Reject"
- Calls `submitHILDecision()` from `api.js`

---

## Running the System

```bash
# Backend
cd backend
venv\Scripts\activate
uvicorn main:app --port 8000

# Frontend
cd frontend
npm run dev
```

**Test an incident end-to-end** (no real platform needed):
```bash
curl -X POST http://localhost:8000/ingest/alert \
  -H "Content-Type: application/json" \
  -d "{\"pipeline_name\":\"test_pipeline\",\"run_id\":\"run-001\",\"error_message\":\"Connection timeout\",\"failed_activity\":\"CopyData\",\"error_code\":\"2200\",\"platform\":\"adf\"}"
```

Then open `http://localhost:5173` to watch the agents work in real time.

---

## Known Constraints

- `seen_run_ids` is an in-memory set — restarting the backend will re-detect the same failed runs. Safe for development; for production use a DB-backed set.
- `_poll_run` blocks a background thread for up to 10 minutes during retry. Acceptable for low-volume use; for high volume, use async polling.
- Multi-recipient email (`ALERT_EMAIL_TO` with commas) is sent as a single `To:` header — works with most SMTP servers but may need adjusting for some.
- The frontend polls every 3 s with simple fetch — no WebSocket or SSE. Sufficient for single-team dashboards.

---

## Extending the System

### Add a new platform

1. `backend/newplatform_client.py` — implement `PipelineClient`
2. `pipeline_client.py` — add credential check + instantiation in `get_pipeline_clients()`
3. `PipelineDashboard.jsx` + `IncidentList.jsx` — add entry in `PLATFORM_CONFIG`

### Add a new notification channel

1. `notifier.py` — add `_send_teams(message)` (or Teams, PagerDuty, etc.)
2. Call it inside `_dispatch(subject, body)`
3. Add the webhook URL field to `config.py` and `.env`

### Add a new fix strategy

1. `agents.py` (playbook system prompt) — add the strategy name and description
2. `fix_executor.py` (`execute_fix`) — add a branch for the new strategy
3. `architecture.md` — update the fix strategies table
