# Architecture — Self-Healing Data Pipeline (SHDP)

## Overview

SHDP is a three-tier system: a React frontend, a FastAPI backend, and two Azure SQL databases. The backend runs a scheduled ETL job that deliberately queries a renamed column to simulate a real-world schema drift failure. When the ETL fails, four AI agents run in sequence to detect, diagnose, and propose a fix — which is only applied after a human approves it.

---

## High-Level Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        Browser (localhost:5173)                  │
│                                                                  │
│   ┌──────────────┐  ┌─────────────────┐  ┌──────────────────┐  │
│   │IncidentList  │  │ IncidentDetail  │  │    HILPanel      │  │
│   │(sidebar)     │  │ + AgentLog      │  │ Approve / Reject │  │
│   └──────────────┘  └─────────────────┘  └──────────────────┘  │
│                  React 18 · Vite · polls every 3 s              │
└────────────────────────────┬────────────────────────────────────┘
                             │ HTTP (localhost:8001)
                             │
┌────────────────────────────▼────────────────────────────────────┐
│                     FastAPI Backend (Uvicorn)                    │
│                                                                  │
│  ┌─────────────┐  ┌──────────────┐  ┌────────────────────────┐ │
│  │ /pipeline   │  │ /incidents   │  │    /hil/decision       │ │
│  │  /status    │  │  /incidents  │  │  approve → apply_fix() │ │
│  │  /trigger   │  │  /{id}       │  │  reject  → REJECTED    │ │
│  └──────┬──────┘  └──────┬───────┘  └────────────────────────┘ │
│         │                │                                       │
│  ┌──────▼──────┐  ┌──────▼───────┐                             │
│  │ pipeline.py │  │cosmos_client │                             │
│  │run_pipeline │  │(Azure SQL)   │                             │
│  │apply_fix    │  └──────────────┘                             │
│  └──────┬──────┘                                               │
│         │ on failure                                            │
│  ┌──────▼──────────────────────────┐                           │
│  │         agents.py               │                           │
│  │  manager_agent() orchestrates:  │                           │
│  │  1. signal_fusion_agent()       │                           │
│  │  2. rca_agent()                 │                           │
│  │  3. playbook_agent()            │                           │
│  └──────────────┬──────────────────┘                           │
│                 │ OpenAI API (GPT-4o)                           │
└─────────────────┼───────────────────────────────────────────────┘
                  │
     ┌────────────▼─────────────┐
     │  Azure SQL (trustage)    │
     │                          │
     │  sh-source               │
     │  └─ sales                │
     │     ├─ id (IDENTITY)     │
     │     ├─ product_name      │
     │     ├─ grand_total  ◄── renamed column (breaks ETL)
     │     └─ sale_date         │
     │                          │
     │  sh-target               │
     │  ├─ sales                │
     │  │  ├─ id (IDENTITY)     │
     │  │  ├─ product_name      │
     │  │  ├─ total_price  ◄── old name still expected
     │  │  └─ sale_date         │
     │  └─ incidents            │
     │     ├─ id (PK)           │
     │     ├─ data (JSON blob)  │
     │     └─ created_at        │
     └──────────────────────────┘
```

---

## Component Breakdown

### Backend

#### `main.py` — FastAPI App + Scheduler
- Mounts CORS middleware allowing `localhost:5173`
- Starts APScheduler on startup: runs `run_pipeline()` every **10 minutes**
- Exposes 5 REST endpoints
- `system_health_pct` = `max(0, 100 - active_incidents × 20)`

#### `pipeline.py` — ETL Logic
Two functions:

**`run_pipeline()`**
- Queries source DB: `SELECT id, product_name, total_price, sale_date FROM sales`
- This deliberately fails because the source column was renamed to `grand_total`
- On failure: calls `get_schema_diff()` then `manager_agent(error, schema_diff)`
- Returns `{status, incident_id, error}`

**`apply_fix()`**
- Only callable when incident status is `AWAITING_HIL`
- Sets status to `APPLYING`
- Re-runs ETL with corrected alias: `SELECT product_name, grand_total AS total_price ...`
- Clears target table then inserts all rows (no explicit `id` — IDENTITY auto-generates)
- Validates: source row count == target row count
- Sets status to `RESOLVED` or `FAILED`

#### `agents.py` — Four AI Agents

All agents call `OpenAI(gpt-4o)` with `response_format=json_object` and `temperature=0.2`.

```
manager_agent(error, schema_diff)
       │
       ├─▶ signal_fusion_agent(errors, schema_diff)
       │        Groups signals → assigns priority P0–P3
       │        Creates incident document in Azure SQL
       │        Returns: {priority, summary, grouped_signals}
       │
       ├─▶ rca_agent(incident)
       │        Analyses error + schema diff
       │        Returns: {hypothesis, confidence 0–1, evidence[]}
       │        Updates incident: status → RCA
       │
       └─▶ playbook_agent(incident)
                Selects fix: retry | schema_patch | backfill
                Returns: {selected_fix, steps[], dry_run_result, requires_hil, rollback_ref}
                Updates incident: status → AWAITING_HIL
```

The manager logs the final orchestration summary and returns the `incident_id`.

#### `schema_diff.py` — Column Comparator
Queries `INFORMATION_SCHEMA.COLUMNS` on both DBs for the `sales` table.
Returns:
```json
{
  "source_columns": ["id", "product_name", "grand_total", "sale_date"],
  "target_columns": ["id", "product_name", "total_price", "sale_date"],
  "missing_in_source": ["total_price"],
  "new_in_source": ["grand_total"]
}
```

#### `cosmos_client.py` — Incident Store (Azure SQL)
Despite the name, this uses **Azure SQL**, not Cosmos DB. Incidents are stored as JSON blobs in the `incidents` table on `sh-target`:

```sql
CREATE TABLE incidents (
    id         NVARCHAR(100) NOT NULL PRIMARY KEY,
    data       NVARCHAR(MAX) NOT NULL,   -- full JSON document
    created_at DATETIME2     NOT NULL DEFAULT GETUTCDATE()
);
```

Operations: `create_incident`, `update_incident` (read-merge-write), `get_incident`, `list_incidents`

#### `config.py` — Settings
Loads from `.env` via `python-dotenv`. If `KEY_VAULT_URL` is set, overrides with Azure Key Vault secrets. Single `settings` singleton imported by all modules.

---

### Frontend

#### Data Flow
```
App.jsx
  └── setInterval(fetchAll, 3000)        ← polls every 3 seconds
        ├── GET /pipeline/status
        └── GET /incidents
              │
              ├── PipelineStatus.jsx     ← health %, status badge, Trigger button
              ├── IncidentList.jsx       ← sidebar, click to select
              ├── IncidentDetail.jsx     ← schema diff table, pipeline diagram
              ├── AgentLog.jsx           ← timestamped agent entries
              └── HILPanel.jsx           ← only shown when status=AWAITING_HIL
                    └── POST /hil/decision  (approve / reject)
```

#### Key UI Components

| Component | What it shows |
|-----------|--------------|
| `PipelineStatus` | Health percentage, status badge (HEALTHY / AWAITING APPROVAL / HEALING), next scheduled run, Trigger Pipeline button |
| `IncidentList` | Scrollable sidebar — incident ID, priority badge (P0–P3), summary, status chip, relative time |
| `IncidentDetail` | Pipeline flow diagram (Source → ETL → Target with broken/ok indicators), schema diff table with color-coded column mismatches |
| `AgentLog` | Chronological list of agent log entries with color-coded agent name badges |
| `HILPanel` | Proposed fix type, dry-run result, rollback reference, step-by-step instructions, engineer email input, Approve/Reject buttons |

---

## Data Model — Incident Document

```json
{
  "id": "INC-1772542794491",
  "pipeline": "sales_etl",
  "status": "RESOLVED",
  "priority": "P0",
  "summary": "Critical schema mismatch: 'total_price' column missing in source",
  "created_at": "2026-03-03T12:59:54Z",
  "resolved_at": "2026-03-03T13:01:12Z",
  "raw_errors": ["...pyodbc error string..."],
  "schema_diff": {
    "source_columns": ["id", "product_name", "grand_total", "sale_date"],
    "target_columns": ["id", "product_name", "total_price", "sale_date"],
    "missing_in_source": ["total_price"],
    "new_in_source": ["grand_total"]
  },
  "rca": {
    "hypothesis": "Column renamed from total_price to grand_total in source",
    "confidence": 0.95,
    "evidence": ["..."]
  },
  "playbook": {
    "selected_fix": "schema_patch",
    "steps": ["..."],
    "dry_run_result": "PASS",
    "requires_hil": true,
    "rollback_ref": "INC-...-rollback"
  },
  "hil": {
    "decision": "approve",
    "decided_by": "engineer@company.com",
    "decided_at": "2026-03-03T13:00:51Z"
  },
  "agent_log": [
    { "timestamp": "...", "agent": "SignalFusion", "message": "..." },
    { "timestamp": "...", "agent": "RCA",          "message": "..." },
    { "timestamp": "...", "agent": "Playbook",     "message": "..." },
    { "timestamp": "...", "agent": "Manager",      "message": "..." }
  ]
}
```

---

## Incident State Machine

```
                 ┌──────────┐
    ETL fails ──▶│DETECTING │
                 └────┬─────┘
                      │ SignalFusion done
                 ┌────▼─────┐
                 │   RCA    │
                 └────┬─────┘
                      │ RCA done
                 ┌────▼──────────┐
                 │ AWAITING_HIL  │◀── Playbook done
                 └────┬──────────┘
                      │
           ┌──────────┴──────────┐
           │ approve             │ reject
      ┌────▼────┐           ┌────▼──────┐
      │APPLYING │           │ REJECTED  │
      └────┬────┘           └───────────┘
           │
    ┌──────┴──────┐
    │             │
┌───▼────┐  ┌────▼───┐
│RESOLVED│  │ FAILED │
└────────┘  └────────┘
```

---

## Key Design Decisions

| Decision | Rationale |
|----------|-----------|
| Human-in-the-loop is mandatory | The system never auto-applies fixes. Schema changes always need an engineer's sign-off. |
| JSON blob storage for incidents | Avoids complex relational schema for a document that evolves through multiple agent stages. A single `UPDATE` replaces the whole document. |
| Separate source and target DBs | Mirrors real ETL architecture. The schema drift is isolated to the source, while the target retains the old schema until the patch is applied. |
| Agent responses forced to JSON | `response_format={"type": "json_object"}` prevents free-text responses and makes parsing deterministic. |
| 3-second frontend polling | Keeps the UI live without WebSockets. Simple and reliable for a demo with low concurrent users. |
| APScheduler (in-process) | Avoids external task queues (Celery, etc.) for simplicity. Adequate for a single-pipeline demo. |
