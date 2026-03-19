# Self-Healing Pipeline Monitor (SHDP)

A production-ready, LLM-driven monitoring system for cloud data pipelines. When a pipeline fails, four AI agents automatically detect, diagnose, and propose a fix — then wait for a human engineer to approve before executing.

> **v2.0** adds Apache Airflow, Databricks, real-time WebSocket agent log, webhook-driven ADF ingestion with factory validation, and an Integrations page with live factory registration — no `.env` changes needed to onboard a new ADF factory.

---

## Features

- **Multi-platform** — Azure Data Factory, Azure Synapse Analytics, Apache Airflow, Databricks, and a generic webhook adapter. Add new platforms by implementing one abstract class.
- **4-Agent healing loop** — Signal Fusion → Root Cause Analysis → Playbook Selection → Fix Executor
- **Human-in-the-loop (HIL)** — every proposed fix requires engineer approval before execution
- **Real-time agent log** — WebSocket stream with exponential back-off reconnect; 3-second polling as fallback
- **Multi-channel notifications** — Slack webhooks + SMTP email at every incident lifecycle event
- **Live dashboard** — React + Tailwind UI with platform badges (5 platforms), priority badges, and real-time agent timeline
- **Persistent incident store** — Azure SQL via SQLAlchemy (`pipeline_monitor_incidents` table, auto-migrates)
- **Polling + webhook ingestion** — APScheduler polls on a configurable interval; all platforms accept webhook events via `/ingest/webhook/{platform}`
- **Factory registration API** — Register ADF factories via the Integrations page; webhook events are validated against the registry before processing

---

## How It Works

1. **Auto-discover** — on startup, all pipelines are listed from each configured platform
2. **Detect** — polling engine checks for failed runs every `POLL_INTERVAL_MINUTES`; or receive a webhook event
3. **Validate** — for ADF webhooks, the factory name is checked against registered factories (added via UI, no `.env` edit needed)
4. **Diagnose** — four LLM agents run in sequence: SignalFusion → RCA → Playbook; each step is streamed live via WebSocket
5. **Propose** — incident status set to `AWAITING_HIL`; engineer sees it in the UI and receives a notification
6. **Approve/Reject** — engineer reviews the RCA + fix plan and decides
7. **Execute** — if approved, the fix runs automatically (retry) or instructions are presented (schema changes, etc.)

No fix is ever applied without explicit human approval.

---

## Project Structure

```
SHDP/
├── backend/
│   ├── main.py                    FastAPI app, startup, all API routes
│   ├── config.py                  Pydantic Settings (loaded from .env)
│   ├── pipeline_client.py         Abstract PipelineClient base + factory
│   ├── adf_client.py              Azure Data Factory implementation
│   ├── synapse_client.py          Azure Synapse Analytics implementation
│   ├── airflow_client.py          Apache Airflow REST API v1 implementation
│   ├── databricks_client.py       Databricks Jobs API 2.1 implementation
│   ├── generic_webhook_adapter.py Passthrough adapter for unknown platforms
│   ├── adapter_registry.py        Auto-registers all adapters; feeds /integrations
│   ├── event_normalizer.py        NormalizedEvent model + per-platform normalizers
│   ├── adf_monitor.py             PollingEngine, WebhookHandler, PipelineFailureEvent
│   ├── factory_store.py           CRUD for registered_factories table
│   ├── agents.py                  4 LLM agents (SignalFusion, RCA, Playbook, Manager)
│   ├── fix_executor.py            Executes approved fixes (retry / manual instructions)
│   ├── incident_store.py          SQLAlchemy CRUD for pipeline_monitor_incidents
│   ├── ws_manager.py              WebSocket manager (per-incident, thread-safe)
│   ├── notifier.py                Slack + SMTP notification dispatcher
│   ├── services/
│   │   └── incident_service.py    trigger_incident() — spawns healing thread
│   └── requirements.txt
├── frontend/
│   └── src/
│       ├── App.jsx                      Root layout, polling, nav tabs, state
│       ├── api.js                       Fetch wrappers for all backend endpoints
│       ├── hooks/
│       │   └── useWebSocket.js          Native WebSocket hook with back-off reconnect
│       └── components/
│           ├── PipelineDashboard.jsx    Pipeline health cards with platform badges
│           ├── IncidentList.jsx         Scrollable incident list
│           ├── IncidentDetail.jsx       Full incident view (RCA + playbook)
│           ├── AgentLog.jsx             Real-time timeline (WebSocket + polling merge)
│           ├── HILPanel.jsx             Approve / Reject panel
│           └── Integrations.jsx         ADF factory registration form + platform cards
└── sql/
    ├── source_schema.sql
    ├── target_schema.sql
    └── seed_data.sql
```

---

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend API | Python 3.11 · FastAPI · Uvicorn |
| Scheduler | APScheduler |
| AI Agents | OpenAI GPT-4o |
| ADF Client | azure-mgmt-datafactory · azure-identity |
| Synapse Client | azure-synapse-artifacts · azure-identity |
| Airflow Client | stdlib urllib · Airflow REST API v1 |
| Databricks Client | stdlib urllib · Jobs API 2.1 |
| Real-time | FastAPI WebSocket · native browser WebSocket |
| Incident Store | Azure SQL · SQLAlchemy · pyodbc |
| Notifications | Slack Webhooks · smtplib (SMTP) |
| Frontend | React 18 · Vite · Tailwind CSS |

---

## Quick Start

### Prerequisites

- Python 3.11+
- Node.js 18+
- ODBC Driver 17 or 18 for SQL Server
- Azure SQL database (for incident storage)
- OpenAI API key (GPT-4o)
- At least one platform credential set, OR run in degraded mode (UI + incident store still work)

### 1. Backend

```bash
cd backend
python -m venv venv
venv\Scripts\activate        # Windows
pip install -r requirements.txt
uvicorn main:app --reload --port 9000
```

The `pipeline_monitor_incidents` and `registered_factories` tables are created and migrated automatically on first start.

### 2. Frontend

```bash
cd frontend
npm install
# Point to the backend (Windows — set in .env.local)
echo VITE_API_URL=http://localhost:9000 > .env.local
npm run dev                  # http://localhost:5173
```

---

## Configuration

All settings live in `backend/.env`. The app runs in **degraded mode** (no platform connected) if credentials are missing — the UI and incident store still function.

```env
# Azure Service Principal (shared by ADF + Synapse)
AZURE_CLIENT_ID=
AZURE_CLIENT_SECRET=
AZURE_TENANT_ID=

# Azure Data Factory (leave blank to disable ADF polling)
AZURE_SUBSCRIPTION_ID=
AZURE_RESOURCE_GROUP=
AZURE_FACTORY_NAME=

# Azure Synapse Analytics (leave blank to disable Synapse)
SYNAPSE_WORKSPACE_NAME=
# SYNAPSE_ENDPOINT=  # optional override; auto-built from workspace name

# Apache Airflow (leave blank to disable)
AIRFLOW_BASE_URL=
AIRFLOW_USERNAME=
AIRFLOW_PASSWORD=

# Databricks (leave blank to disable)
DATABRICKS_HOST=
DATABRICKS_TOKEN=

# Incident database (Azure SQL)
INCIDENTS_DB_CONN=mssql+pyodbc://user:pass@server/db?driver=ODBC+Driver+17+for+SQL+Server

# OpenAI
OPENAI_API_KEY=
OPENAI_MODEL=gpt-4o

# Monitor behaviour
POLL_INTERVAL_MINUTES=5
FIX_MODE=auto          # "auto" | "manual"

# Slack notifications (leave blank to disable)
SLACK_WEBHOOK_URL=

# SMTP email notifications (leave blank to disable)
SMTP_HOST=
SMTP_PORT=587
SMTP_USER=
SMTP_PASSWORD=
ALERT_EMAIL_FROM=
ALERT_EMAIL_TO=        # comma-separated for multiple recipients

# Dashboard URL (embedded in notification links)
DASHBOARD_URL=http://localhost:5173
```

---

## API Reference

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/health` | Liveness check; reports connected platforms |
| GET | `/pipelines` | All discovered pipelines with health status |
| GET | `/incidents` | List incidents; filter with `?pipeline_name=` or `?status=` |
| GET | `/incidents/{id}` | Full incident detail |
| POST | `/ingest/alert` | Legacy: raw ADF Monitor / Event Grid webhook |
| POST | `/ingest/webhook/{platform}` | Normalised ingest for any platform (no factory validation) |
| POST | `/events/adf` | ADF webhook — validates factory registration, then triggers healing |
| POST | `/hil/decision` | Submit approve/reject decision for an incident |
| POST | `/pipeline/trigger/{name}` | Manually trigger a pipeline run |
| WS | `/ws/incidents/{id}` | Real-time agent log stream (WebSocket) |
| GET | `/integrations` | All registered platform adapters with config status |
| GET | `/integrations/adf` | List registered ADF factories |
| POST | `/integrations/adf` | Register an ADF factory |
| DELETE | `/integrations/adf/{id}` | Remove an ADF factory registration |

### POST /events/adf — Payload Example

```json
{
  "data": {
    "context": {
      "resourceId": "/subscriptions/xxx/resourceGroups/rg/providers/Microsoft.DataFactory/factories/myFactory/pipelines/ingest_sales",
      "timestamp": "2025-01-01T12:00:00Z"
    },
    "properties": {
      "pipelineName": "ingest_sales",
      "runId": "abc-123",
      "ErrorMessage": "Connection timeout to SQL source",
      "failedActivityName": "Copy_SalesDB"
    }
  }
}
```

### POST /integrations/adf — Register Factory

```json
{
  "subscription_id": "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx",
  "resource_group": "my-resource-group",
  "factory_name": "myFactory"
}
```

### POST /hil/decision — HIL Decision

```json
{
  "incident_id": "uuid-here",
  "decision": "approve",
  "engineer_email": "engineer@company.com"
}
```

---

## Incident Lifecycle

```
DETECTING → RCA_IN_PROGRESS → PLAYBOOK_IN_PROGRESS → AWAITING_HIL
  → [approve] → FIXING → RESOLVED
                       → FIX_FAILED
  → [reject]  → REJECTED
  → [manual strategy] → AWAITING_MANUAL_FIX
```

---

## Fix Modes

| Mode | Behaviour |
|------|-----------|
| `auto` | Retry strategy executes automatically after HIL approval. Other strategies produce step-by-step markdown instructions. |
| `manual` | All strategies produce markdown instructions; engineer applies manually. |

---

## Webhook-Driven ADF Setup

To receive Azure Monitor alerts directly without polling:

1. **Register your factory** — open the Integrations page in the UI and fill in Subscription ID, Resource Group, and Factory Name. Or call `POST /integrations/adf` directly.

2. **Configure Azure Monitor** — in the Azure portal, create an Alert Rule on your ADF factory:
   - Signal: *Pipeline run status = Failed*
   - Action Group: Webhook action pointing to `https://your-host/events/adf`

3. **Receive events** — when a pipeline fails, Azure Monitor sends the alert payload to your endpoint. The factory name is extracted from the resource ID and validated against the registry. If matched, the 4-agent healing flow starts immediately.

---

## Adding a New Platform

1. Create `backend/yournew_client.py` implementing `PipelineClient`:
   ```python
   from pipeline_client import PipelineClient

   class YourNewClient(PipelineClient):
       @property
       def platform(self) -> str:
           return "yournew"
       # implement all abstract methods
   ```
2. Add credential settings to `config.py` and `backend/.env`.
3. Add a credential-gated block in `get_pipeline_clients()` in `pipeline_client.py`.
4. Add a normalizer function in `event_normalizer.py` and register it in `_NORMALIZERS`.
5. Add a colour/label entry in `PLATFORM_CONFIG` in `PipelineDashboard.jsx` and `IncidentList.jsx`.

Everything else (PollingEngine, AdapterRegistry, agents, fix executor, Integrations page) picks up the new platform automatically.

---

## Architecture

See [architecture.md](architecture.md) for the full system diagram, agent flow, database schema, and design decisions.
See [CONTEXT.md](CONTEXT.md) for the complete technical context used during development.
