# DataPulse — Self-Healing Data Pipeline

DataPulse is an AI-powered monitoring and auto-remediation platform for Azure Data Factory pipelines. When a pipeline fails, instead of an engineer manually investigating, DataPulse automatically diagnoses the failure using four chained GPT-4o AI agents and presents a proposed fix for human approval. **No fix ever executes without a human approving it first.**

---

## How It Works

```
ADF Pipeline Fails
       ↓
Azure Monitor fires webhook → DataPulse ingests alert
       ↓
Agent 1 — Signal Fusion       (deduplication, priority P0-P3)
       ↓
Agent 2 — Root Cause Analysis (hypothesis + confidence score)
       ↓
Agent 3 — Playbook Selection  (fix strategy + dry-run assessment)
       ↓
AWAITING HUMAN APPROVAL  <-- engineer reviews on dashboard
       ↓ (approve)
Agent 4 — Fix Executor        (retry / schema_patch / credential_rotation / backfill)
       ↓
RESOLVED
```

---

## Features

- **Universal webhook ingestion** — accepts Azure Monitor common alert schema and any custom JSON payload
- **4-agent GPT-4o chain** — Signal Fusion, RCA, Playbook, Fix Executor
- **Human-in-the-Loop gate** — no automated fix runs without engineer approval
- **4 automated fix strategies** — retry, schema patch (ADF dataflow), credential rotation, backfill
- **Multi-tenant** — manage multiple clients, each with their own webhook URL
- **Real-time dashboard** — live WebSocket updates, no page refresh needed
- **Notification bell** — instant alerts when incidents need attention

---

## Tech Stack

| Layer | Technology |
|---|---|
| Backend | Python 3.11+, FastAPI, SQLAlchemy 2.0 |
| AI | OpenAI GPT-4o |
| Database | Azure SQL (pyodbc) |
| ADF Integration | Azure REST API + azure-mgmt-datafactory |
| Auth | Azure ClientSecretCredential (Service Principal) |
| Frontend | React 18, Vite 5, Tailwind CSS 3 |
| Real-time | WebSocket (FastAPI native) |

---

## Quick Start

### Backend

```bash
cd shdp/backend

# Create and activate virtual environment
python -m venv venv
venv\Scripts\activate        # Windows
# source venv/bin/activate   # macOS/Linux

# Install dependencies
pip install -r requirements.txt

# Configure environment
cp .env.example .env
# Edit .env with your OPENAI_API_KEY and AZURE_SQL_CONN at minimum

# Start the server
uvicorn main:app --reload --port 8000
```

API: `http://localhost:8000`
Interactive docs: `http://localhost:8000/docs`

### Frontend

```bash
cd shdp/frontend

npm install
npm run dev
```

Dashboard: `http://localhost:5173`

### Expose webhook (for Azure Monitor)

```bash
ngrok http 8000
```

Use the ngrok HTTPS URL in your Azure Monitor alert rule action:
`https://<your-ngrok-url>/ingest/<client_id>`

---

## Environment Variables

| Variable | Required | Description |
|---|---|---|
| `OPENAI_API_KEY` | Yes | OpenAI API key for GPT-4o agents |
| `AZURE_SQL_CONN` | Yes | SQLAlchemy connection string for Azure SQL |
| `DASHBOARD_URL` | No | Frontend URL added to CORS (default: `http://localhost:5173`) |
| `FIX_MODE` | No | `auto` (default) |
| `AZURE_CLIENT_ID` | Yes* | Service Principal client ID |
| `AZURE_CLIENT_SECRET` | Yes* | Service Principal secret |
| `AZURE_TENANT_ID` | Yes* | Azure AD tenant ID |
| `AZURE_SUBSCRIPTION_ID` | Yes* | Azure subscription ID |
| `AZURE_RESOURCE_GROUP` | Yes* | ADF resource group name |
| `AZURE_FACTORY_NAME` | Yes* | ADF factory name |

*Required for ADF run enrichment and fix execution.

> If `OPENAI_API_KEY` or `AZURE_SQL_CONN` are missing, the app starts in **degraded mode** — it boots and shows the dashboard but agent runs and DB operations fail gracefully.

---

## Onboarding a New Client

1. Go to the **Clients** page and click **Add Client**
2. Enter the client name and industry
3. Copy the generated **Webhook URL**: `http://your-server/ingest/{client_id}`
4. Add it to your Azure Monitor alert rule as the action webhook URL
5. The next pipeline failure will automatically appear in the **Incidents** page

---

## API Reference

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Health check |
| `POST` | `/clients` | Create client |
| `GET` | `/clients` | List clients |
| `DELETE` | `/clients/{id}` | Delete client |
| `POST` | `/ingest/{client_id}` | Webhook receiver |
| `GET` | `/incidents` | List incidents (filter: `client_id`, `status`) |
| `GET` | `/incidents/{id}` | Get incident detail |
| `DELETE` | `/incidents/{id}` | Delete incident |
| `POST` | `/hil/decision` | Submit approve / reject |
| `GET` | `/notifications` | Unread notifications |
| `POST` | `/notifications/{id}/read` | Mark as read |
| `WS` | `/ws/incidents/{id}` | Live incident updates |
| `WS` | `/ws/notifications` | Live notification stream |

---

## Incident Status Flow

```
DETECTING
  -> RCA_IN_PROGRESS
    -> PLAYBOOK_IN_PROGRESS
      -> AWAITING_HIL
          -> (approve) -> FIXING -> RESOLVED
                                 -> FIX_FAILED
          -> (reject)  -> REJECTED
          -> (manual)  -> AWAITING_MANUAL_FIX
```

---

## Fix Strategies

| Strategy | Trigger Condition | What It Does |
|---|---|---|
| `retry` | Transient failure / timeout | Re-triggers the ADF pipeline run |
| `schema_patch` | Column type mismatch in dataflow | Patches the dataflow scriptLines via ADF REST API |
| `credential_rotation` | Auth / token failure | Lists linked services then re-triggers pipeline |
| `backfill` | Missing historical data | Re-triggers with `backfill_date` = yesterday |
| `manual_intervention` | Unknown / complex failure | Provides step-by-step instructions for the engineer |
