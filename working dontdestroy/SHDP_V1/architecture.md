# Self-Healing Pipeline Monitor — Architecture

---

## Version History

| Version | Date | Summary |
|---------|------|---------|
| v1.0 | Initial release | ADF + Synapse adapters, polling-only ingestion, 4-agent healing loop, HIL approval, Azure SQL incident store, React dashboard |
| v2.0 | Current | +Airflow + Databricks + Generic adapters, event normalizer, adapter registry, webhook-driven ingestion, factory registration API (no `.env` required for ADF), real-time WebSocket agent log, Integrations page, `factory_name` on incidents |

---

## System Overview

```
┌───────────────────────────────────────────────────────────────────────┐
│                         Pipeline Platforms                            │
│                                                                       │
│  Azure Data Factory    Azure Synapse    Apache Airflow   Databricks   │
│  ├── Pipeline A        ├── Pipeline X   ├── DAG 1        ├── Job A   │
│  └── Pipeline N        └── Pipeline Y   └── DAG N        └── Job N   │
│       │                      │               │                │       │
│       └──────────────────────┴───────────────┴────────────────┘       │
│                              │  Polling API / Webhook POST            │
└──────────────────────────────┼────────────────────────────────────────┘
                               │
                               ▼
┌───────────────────────────────────────────────────────────────────────┐
│                        Backend  (FastAPI :9000)                       │
│                                                                       │
│  ┌──────────────────────────────────────────────────────────────┐     │
│  │  Ingestion Layer                                             │     │
│  │  PollingEngine (APScheduler)   WebhookHandler                │     │
│  │  POST /events/adf              POST /ingest/webhook/{platform}│     │
│  │         │                             │                      │     │
│  │         └──────── EventNormalizer ────┘                      │     │
│  │                   NormalizedEvent                            │     │
│  │                         │  factory_name validation           │     │
│  │                   FactoryStore (registered_factories)        │     │
│  └─────────────────────────┬────────────────────────────────────┘     │
│                            │  background thread (IncidentService)     │
│                            ▼                                          │
│  ┌──────────────────────────────────────────────────────────────┐     │
│  │  Manager Agent                                               │     │
│  │  SignalFusion → RCA → Playbook                               │     │
│  │          │  broadcast_sync() after each step                 │     │
│  │          ▼                                                   │     │
│  │  WebSocket Manager (ws_manager.py)                           │     │
│  │  per-incident subscriber lists, asyncio thread-safe          │     │
│  └──────────────────────────┬───────────────────────────────────┘     │
│                             │  AWAITING_HIL                           │
│                             ▼                                         │
│  ┌──────────────────────────────────────────────────────────────┐     │
│  │  Incident Store (Azure SQL)                                  │     │
│  │  pipeline_monitor_incidents  +  registered_factories         │     │
│  └──────────────────────────┬───────────────────────────────────┘     │
│                             │  after HIL approval                     │
│                             ▼                                         │
│  ┌──────────────────────────────────────────────────────────────┐     │
│  │  Fix Executor                                                │     │
│  │  retry  → trigger pipeline + poll every 30 s                │     │
│  │  other  → markdown instructions                             │     │
│  └──────────────────────────────────────────────────────────────┘     │
│                                                                       │
│  Notifier ──► Slack webhook  +  SMTP email                           │
└────────────────────────────┬──────────────────────────────────────────┘
                             │  REST API + WebSocket
                             ▼
┌───────────────────────────────────────────────────────────────────────┐
│              Frontend  (React + Tailwind :5173)                       │
│                                                                       │
│  PipelineDashboard   IncidentList   IncidentDetail   AgentLog (WS)   │
│  Integrations page — ADF factory registration form                   │
│                                                                       │
│  HILPanel ──► POST /hil/decision ──► Fix Executor                    │
└───────────────────────────────────────────────────────────────────────┘
```

---

## Agent Flow

```
NormalizedEvent  (from PollingEngine, WebhookHandler, or /events/adf)
         │
         ▼
SignalFusion Agent
  • Dedup: skip if active incident already exists for this pipeline
  • GPT-4o: assign priority P0–P3, write one-line incident summary
  • Creates incident  →  status = DETECTING
  • broadcast_sync() → WebSocket clients notified in real-time
  • Fires: notify_incident_created (Slack + email)
         │
         ▼
RCA Agent
  • Fetch activity-level run logs via platform client
  • Fetch pipeline JSON definition via platform client
  • GPT-4o: hypothesis, confidence (0–1), evidence[], error_category
  • Updates incident  →  status = RCA_IN_PROGRESS
  • broadcast_sync() on each update
         │
         ▼
Playbook Agent
  • GPT-4o: select fix strategy, generate ordered steps, dry-run safety check
  • Strategies: retry / schema_patch / backfill /
               credential_rotation / manual_intervention
  • Updates incident  →  status = AWAITING_HIL
  • broadcast_sync() on each update
  • Fires: notify_hil_required (Slack + email)
         │
         ▼  (engineer approves in dashboard)
Fix Executor
  • retry          → trigger new pipeline run, poll every 30 s (up to 10 min)
      Succeeded    → status = RESOLVED  +  notify_incident_resolved
      Failed/Timeout → status = FIX_FAILED  +  notify_fix_failed
  • other strategy → format markdown instructions
      →  status = AWAITING_MANUAL_FIX
  • FIX_MODE=manual → always AWAITING_MANUAL_FIX regardless of strategy
```

---

## Incident Status Lifecycle

```
DETECTING
  └─► RCA_IN_PROGRESS
        └─► PLAYBOOK_IN_PROGRESS
              └─► AWAITING_HIL
                    ├─► FIXING ──► RESOLVED
                    │         └──► FIX_FAILED
                    ├─► AWAITING_MANUAL_FIX
                    └─► REJECTED
              └─► FIX_FAILED  (if an agent throws an unhandled exception)
```

---

## Multi-Platform Design

```
                    PipelineClient  (ABC)
         ┌──────────┬──────────┬──────────┬──────────┐
    AdfClient  SynapseClient  AirflowClient  DatabricksClient  GenericWebhookAdapter
    adf        synapse        airflow        databricks         generic
    azure-mgmt azure-synapse  urllib.request urllib.request     no-op discovery
    -datafactory -artifacts   REST API v1    Jobs API 2.1

AdapterRegistry ← auto-registers all 5 at import time
  list_registered_platforms() → feeds GET /integrations

get_pipeline_clients()  ← factory; credential-gated, returns only configured clients
PollingEngine           ← accepts list[PipelineClient], iterates all platforms
EventNormalizer         ← normalize(platform, payload) → NormalizedEvent
incident_store          ← stores platform + factory_name on every incident
agents.rca_agent        ← routes to correct client by incident.platform
fix_executor            ← routes to correct client by incident.platform
```

---

## Webhook-Driven Ingestion

### ADF — factory-validated endpoint

```
Azure Monitor Alert / Event Grid
         │
         POST /events/adf
         │
         ▼
  EventNormalizer._normalize_adf()
  Extracts factory_name from resourceId path (/factories/<name>/)
         │
         ▼
  FactoryStore.find_factory_by_name(factory_name)
  ─── not registered → 403 Forbidden ──────────────────────►
         │
         ▼  registered
  IncidentService.trigger_incident(event)
  → threading.Thread → manager_agent(event)
```

**Factory registration** (no `.env` needed):
```
POST /integrations/adf   { subscription_id, resource_group, factory_name }
GET  /integrations/adf   → list all registered factories
DELETE /integrations/adf/{id}  → remove a factory
```

### Generic per-platform endpoint

```
POST /ingest/webhook/{platform}   platform ∈ {adf, synapse, airflow, databricks, generic}
         │
         ▼
  EventNormalizer.normalize(platform, payload) → NormalizedEvent
         │
         ▼
  BackgroundTask → manager_agent(event)
```

---

## Real-Time WebSocket

```
Frontend (AgentLog.jsx)
  useWebSocket(incidentId)
  ├── connects to ws://host/ws/incidents/{id}
  ├── exponential back-off reconnect (500 ms → 10 s cap)
  └── onMessage: appends live log entries
         │
         │  dedup by timestamp:agent key
         ▼
  allEntries = baseEntries (3s poll, authoritative)
             + liveEntries (WebSocket, real-time)

Backend (ws_manager.py)
  ConnectionManager
  ├── per-incident subscriber list
  ├── broadcast(incident_id, data)  ← async, called from event loop
  └── broadcast_sync(incident_id, data)  ← thread-safe via
        asyncio.run_coroutine_threadsafe(_loop)

  set_event_loop(loop) called once in FastAPI lifespan
```

---

## File Reference

```
backend/
  config.py              Pydantic Settings — all .env fields
  pipeline_client.py     PipelineClient ABC + get_pipeline_clients() factory
  adf_client.py          ADF adapter: list_pipelines, get_recent_runs,
                              get_run_logs, get_pipeline_definition,
                              trigger_pipeline, get_run_status
  synapse_client.py      Synapse adapter: same interface, ArtifactsClient SDK
  airflow_client.py      Airflow REST API v1 adapter (stdlib urllib, no SDK)
  databricks_client.py   Databricks Jobs API 2.1 adapter (stdlib urllib)
  generic_webhook_adapter.py  No-op discovery; passthrough normalization
  adapter_registry.py    Registry: register_adapter, get_adapter,
                              list_registered_platforms → feeds /integrations
  event_normalizer.py    NormalizedEvent Pydantic model
                              normalize(platform, payload) dispatcher
                              Per-platform normalizers: ADF (3 schemas),
                              Airflow, Databricks, Synapse, Generic
  adf_monitor.py         PipelineFailureEvent dataclass
                              PollingEngine — seen_run_ids dedup
                              WebhookHandler — ADF Monitor + Event Grid schemas
  factory_store.py       SQLAlchemy CRUD for registered_factories table
  incident_store.py      SQLAlchemy CRUD for pipeline_monitor_incidents
                              Auto-creates + migrates table on first start
  agents.py              signal_fusion_agent — dedup, priority, creation
                              rca_agent — run logs + pipeline def → GPT-4o
                              playbook_agent — fix strategy + GPT-4o
                              manager_agent — orchestrator, background thread
                              handle_adf_failure_event — normalize + run flow
  fix_executor.py        execute_fix — retry (auto) or markdown instructions
  notifier.py            Slack + SMTP notification dispatcher
  ws_manager.py          ConnectionManager — per-incident WS subscriptions
                              broadcast_sync() — thread-safe from agent threads
  services/
    incident_service.py  trigger_incident(event) — spawns healing thread
  main.py                FastAPI lifespan: _init_platforms, APScheduler,
                              set_event_loop for WS thread-safety
                         Routes: /health /pipelines /incidents
                                 /incidents/{id} /hil/decision
                                 /pipeline/trigger/{name}
                                 /ingest/alert /ingest/webhook/{platform}
                                 WS /ws/incidents/{id}
                                 /integrations
                                 /events/adf
                                 /integrations/adf (GET/POST/DELETE)

frontend/src/
  api.js                       fetch wrappers for all backend endpoints
                                    getIntegrations() → GET /integrations
  App.jsx                      global state, 3 s polling, nav tabs
                                    Dashboard | Integrations
  hooks/
    useWebSocket.js             native WebSocket hook, exponential back-off
  components/
    PipelineDashboard.jsx       pipeline cards: platform badge (5 platforms),
                                    status, trigger btn
    IncidentList.jsx            priority badge, platform badge (5 platforms),
                                    error, status, time
    IncidentDetail.jsx          error details, RCA confidence bar + evidence,
                                    playbook steps
    AgentLog.jsx                timeline + active-agent pulse
                                    WebSocket live entries merged with polling
    HILPanel.jsx                Approve & Auto-Execute / Reject
    Integrations.jsx            ADF factory registration form (live CRUD)
                                    Other platform cards (configured/not)
```

---

## Database Schema

### Table: `pipeline_monitor_incidents`

| Column | Type | Notes |
|--------|------|-------|
| id | NVARCHAR(36) | UUID, primary key |
| platform | NVARCHAR(50) | "adf", "synapse", "airflow", "databricks", "generic" |
| pipeline_name | NVARCHAR(255) | |
| run_id | NVARCHAR(255) | |
| status | NVARCHAR(50) | See lifecycle above |
| priority | NVARCHAR(10) | P0–P3 |
| error_message | NVARCHAR(MAX) | |
| error_code | NVARCHAR(100) | |
| failed_activity | NVARCHAR(255) | |
| rca_hypothesis | NVARCHAR(MAX) | GPT-4o output |
| rca_confidence | FLOAT | 0.0–1.0 |
| rca_evidence | NVARCHAR(MAX) | JSON array |
| rca_error_category | NVARCHAR(100) | schema_mismatch / connection_failure / etc. |
| fix_strategy | NVARCHAR(100) | retry / schema_patch / etc. |
| fix_steps | NVARCHAR(MAX) | JSON array |
| fix_mode | NVARCHAR(50) | "auto" or "manual" at incident creation time |
| fix_instructions | NVARCHAR(MAX) | Markdown (manual strategy only) |
| engineer_email | NVARCHAR(255) | Set at HIL decision |
| decision | NVARCHAR(50) | "approve" or "reject" |
| decided_at | NVARCHAR(50) | ISO timestamp |
| agent_log | NVARCHAR(MAX) | JSON array of log entries |
| **factory_name** | **NVARCHAR(255)** | **ADF: name of the registered factory** |
| created_at | NVARCHAR(50) | ISO timestamp |
| updated_at | NVARCHAR(50) | ISO timestamp |

Auto-migration adds `platform` and `factory_name` columns to existing tables on startup.

### Table: `registered_factories`

| Column | Type | Notes |
|--------|------|-------|
| id | NVARCHAR(36) | UUID, primary key |
| platform | NVARCHAR(50) | Default "adf" |
| subscription_id | NVARCHAR(255) | Azure subscription |
| resource_group | NVARCHAR(255) | Azure resource group |
| factory_name | NVARCHAR(255) | Validated against incoming webhook events |
| created_at | NVARCHAR(50) | ISO timestamp |

---

## API Reference

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/health` | Liveness check; reports connected platforms |
| GET | `/pipelines` | All discovered pipelines with health status |
| GET | `/incidents` | List incidents; filter with `?pipeline_name=` or `?status=` |
| GET | `/incidents/{id}` | Full incident detail |
| POST | `/ingest/alert` | Legacy: raw ADF Monitor / Event Grid webhook |
| POST | `/ingest/webhook/{platform}` | Generic normalised ingest (adf/synapse/airflow/databricks/generic) |
| POST | `/events/adf` | ADF webhook with factory validation |
| POST | `/hil/decision` | Submit approve/reject decision |
| POST | `/pipeline/trigger/{name}` | Manually trigger a pipeline run |
| WS | `/ws/incidents/{id}` | Real-time agent log stream |
| GET | `/integrations` | All registered platform adapters + config status |
| GET | `/integrations/adf` | List registered ADF factories |
| POST | `/integrations/adf` | Register an ADF factory |
| DELETE | `/integrations/adf/{id}` | Remove an ADF factory registration |

---

## Notification Events

| Event | When fired | Channels |
|-------|-----------|---------|
| `notify_incident_created` | SignalFusion creates incident | Slack + email |
| `notify_hil_required` | Playbook sets AWAITING_HIL | Slack + email |
| `notify_incident_resolved` | Fix executor sets RESOLVED | Slack + email |
| `notify_fix_failed` | Fix executor sets FIX_FAILED | Slack + email |

Notifications are fire-and-forget — failures are logged but never crash the healing flow.

---

## Error Categories

| Category | Meaning |
|----------|---------|
| `schema_mismatch` | Column added, renamed, or type changed |
| `connection_failure` | Linked service or network issue |
| `timeout` | Activity exceeded time limit |
| `data_quality` | Null values, constraint violations |
| `permission_error` | IAM or credential issue |
| `unknown` | Could not determine root cause |

---

## Fix Strategies

| Strategy | Auto-Executable | When Used |
|----------|-----------------|-----------|
| `retry` | Yes (auto mode) | Transient network / throttling failures |
| `schema_patch` | No — manual steps | Column rename / type mismatch |
| `backfill` | No — manual steps | Data gap / missed time window |
| `credential_rotation` | No — manual steps | Auth / permission failure |
| `manual_intervention` | No | Complex or unknown issues |

---

## Key Design Decisions

| Decision | Rationale |
|----------|-----------|
| Human-in-the-loop mandatory | No fix is ever auto-applied. Engineers always review RCA + fix plan. |
| Abstract PipelineClient | New platforms need only one class to add full monitoring. |
| Factory pattern for clients | `get_pipeline_clients()` inspects config and returns only clients with complete credentials. Graceful degraded mode when nothing is configured. |
| Flat SQL schema | Each field is a column for easy filtering. JSON arrays (agent_log, fix_steps, rca_evidence) stored as serialized strings. |
| `seen_run_ids` in-memory set | Simple dedup for the polling loop. Replace with a DB-backed set for multi-instance deployments. |
| All agent calls in try/except | A single agent failure (LLM timeout, API error) never crashes the full healing flow. |
| Background threads for agent flow | Polling and webhook ingestion return immediately; the multi-agent chain runs asynchronously. |
| Factory registration in DB, not `.env` | ADF factories are registered via API call — no server restart required when adding new factories. |
| WebSocket thread-safety via stored loop | Agents run in `threading.Thread`; WS runs in asyncio. `set_event_loop()` at startup + `asyncio.run_coroutine_threadsafe()` bridges the two without circular imports. |
| NormalizedEvent field-compatible with PipelineFailureEvent | Same attribute names as the existing dataclass so `incident_store.create_incident()` works with both old and new event sources unchanged. |
| Frontend polling stays as fallback | `AgentLog` merges base entries (3s poll, authoritative) with live entries (WS). Page refresh or WS reconnect never shows duplicates. |
| Table named `pipeline_monitor_incidents` | Avoids collision with any existing `incidents` table in shared Azure SQL databases. |
