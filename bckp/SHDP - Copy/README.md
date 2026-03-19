# Self-Healing Data Pipeline (SHDP)

A full-stack AI-powered system that automatically detects, diagnoses, and proposes fixes for data pipeline failures — with a mandatory human approval gate before any change is applied.

## Demo Scenario

A column in the source database is renamed from `total_price` → `grand_total`. The nightly ETL pipeline breaks because it still queries the old column name. Instead of silently failing, the system:

1. **Detects** the schema mismatch automatically
2. **Analyses** the root cause using AI agents
3. **Proposes** a targeted fix with a dry-run validation
4. **Waits** for an on-call engineer to approve via the web UI
5. **Applies** the fix and validates row counts

No fix is ever applied without human approval.

---

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Backend API | Python 3.11 · FastAPI · Uvicorn |
| Scheduler | APScheduler (10-minute interval) |
| AI Agents | OpenAI GPT-4o (standard API) |
| Database | Azure SQL (ODBC Driver 17) · SQLAlchemy |
| Incident Store | Azure SQL (`incidents` table, JSON blob) |
| Frontend | React 18 · Vite · dark glassmorphism UI |

---

## Project Structure

```
SHDP/
├── backend/
│   ├── main.py           # FastAPI app, routes, APScheduler setup
│   ├── pipeline.py       # ETL logic: run_pipeline() + apply_fix()
│   ├── agents.py         # 4 AI agents: SignalFusion, RCA, Playbook, Manager
│   ├── schema_diff.py    # Compares source vs target column lists
│   ├── cosmos_client.py  # Incident CRUD (stored in Azure SQL, not Cosmos)
│   ├── config.py         # Loads .env / Azure Key Vault settings
│   ├── requirements.txt
│   └── .env              # DB connection strings + OpenAI key (never commit)
├── frontend/
│   ├── src/
│   │   ├── App.jsx                     # Root component, 3-second polling
│   │   ├── api.js                      # Fetch wrappers for backend endpoints
│   │   └── components/
│   │       ├── PipelineStatus.jsx      # Health bar + Trigger button
│   │       ├── IncidentList.jsx        # Sidebar list of incidents
│   │       ├── IncidentDetail.jsx      # Schema diff + pipeline diagram
│   │       ├── AgentLog.jsx            # Real-time agent activity log
│   │       └── HILPanel.jsx            # Approve / Reject panel
│   ├── index.html
│   ├── vite.config.js
│   └── package.json
└── sql/
    ├── source_schema.sql   # Source DB: sales table with grand_total column
    ├── target_schema.sql   # Target DB: sales table with total_price column
    ├── seed_data.sql       # 20 sample sales rows for source DB
    └── incidents_schema.sql
```

---

## Prerequisites

- Python 3.11+
- Node.js 18+
- ODBC Driver 17 for SQL Server
- Azure SQL Server with two databases (`sh-source`, `sh-target`)
- OpenAI API key

---

## Setup & Run

### 1. Backend

```bash
cd backend
pip install -r requirements.txt
```

Create `backend/.env`:
```env
SOURCE_DB_CONN=mssql+pyodbc://<user>:<pass>@<server>:1433/sh-source?driver=ODBC+Driver+17+for+SQL+Server&Encrypt=yes&TrustServerCertificate=no
TARGET_DB_CONN=mssql+pyodbc://<user>:<pass>@<server>:1433/sh-target?driver=ODBC+Driver+17+for+SQL+Server&Encrypt=yes&TrustServerCertificate=no
OPENAI_API_KEY=sk-...
OPENAI_MODEL=gpt-4o
```

Start the backend:
```bash
uvicorn main:app --reload --port 8001
```

### 2. Database Schema

The `incidents` table is created automatically on first start.

For the sales tables, either run the SQL scripts manually or use the provided files:
```bash
# Run against sh-source
sql/source_schema.sql
sql/seed_data.sql

# Run against sh-target
sql/target_schema.sql
```

### 3. Frontend

```bash
cd frontend
npm install
npm run dev
```

Frontend runs on [http://localhost:5173](http://localhost:5173)

### 4. Azure SQL Firewall

Add your machine's IP to the Azure SQL Server firewall:

> Azure Portal → SQL Servers → `<your-server>` → Networking → Add firewall rule

---

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/pipeline/status` | Health, last run time, active incident count |
| `POST` | `/pipeline/trigger` | Manually run the ETL (for demo/testing) |
| `GET` | `/incidents` | All incidents, newest first |
| `GET` | `/incidents/{id}` | Single incident detail |
| `POST` | `/hil/decision` | Submit approve/reject decision |

### HIL Decision Payload
```json
{
  "incident_id": "INC-1234567890",
  "decision": "approve",
  "engineer_email": "oncall@company.com"
}
```

---

## The Self-Healing Flow

```
Pipeline runs every 10 min
        │
        ▼
  ETL fails on SQL error
        │
        ▼
  manager_agent() kicks in
   ┌────┴────────────────────┐
   │                         │
   ▼                         ▼
SignalFusion Agent      schema_diff
Groups errors,          compares source
assigns priority P0-P3  vs target columns
   │
   ▼
RCA Agent
Identifies root cause
Assigns confidence score
   │
   ▼
Playbook Agent
Selects fix strategy:
  retry / schema_patch / backfill
Runs dry-run validation
   │
   ▼
Status: AWAITING_HIL
(no fix applied yet)
   │
   ▼
Engineer reviews in UI
Clicks Approve or Reject
   │
   ├─ Reject → status: REJECTED
   │
   └─ Approve → apply_fix() runs
                Validates row counts
                Status: RESOLVED
```

---

## Incident States

| Status | Meaning |
|--------|---------|
| `DETECTING` | SignalFusion agent running |
| `RCA` | Root cause analysis in progress |
| `AWAITING_HIL` | Fix proposed, waiting for human approval |
| `APPLYING` | Fix is being applied |
| `RESOLVED` | Fix applied, row counts validated |
| `REJECTED` | Engineer rejected the proposed fix |
| `FAILED` | Fix application encountered an error |
