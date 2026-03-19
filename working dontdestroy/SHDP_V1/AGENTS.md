# Self-Healing Pipeline Monitor — Agentic System

## Overview

When a pipeline fails (detected by polling or webhook), the system launches a chain of four LLM-powered agents that automatically diagnose the failure and prepare a remediation plan. No fix is ever applied without explicit **human-in-the-loop (HIL) approval**. All agents run in a background thread and stream their progress in real time via WebSocket.

The model used for all agents is **GPT-4o** (configured via `OPENAI_MODEL` in `.env`). Every LLM call uses `temperature=0.2` and forces `json_object` output format for deterministic, parseable responses.

---

## Agent Flow

```
Pipeline Failure Event
        │
        ▼
┌─────────────────────┐
│  Manager Agent      │  Orchestrates the full healing chain.
│  (orchestrator)     │  Catches failures at each step.
└────────┬────────────┘
         │
         ▼
┌─────────────────────┐
│  1. Signal Fusion   │  Deduplicates events, assigns priority (P0–P3),
│     Agent           │  creates the incident record.
└────────┬────────────┘
         │  incident → status: DETECTING
         ▼
┌─────────────────────┐
│  2. Root Cause      │  Fetches run logs + pipeline definition,
│     Analysis (RCA)  │  asks GPT-4o for the single most likely root cause.
│     Agent           │
└────────┬────────────┘
         │  incident → status: RCA_IN_PROGRESS
         ▼
┌─────────────────────┐
│  3. Playbook        │  Selects a fix strategy, generates step-by-step
│     Selection       │  instructions, performs a dry-run safety check.
│     Agent           │
└────────┬────────────┘
         │  incident → status: AWAITING_HIL
         ▼
   ┌─────────────┐
   │ HIL Decision │  Engineer reviews RCA + plan in the dashboard.
   │  (human)    │
   └──────┬──────┘
          │
   ┌──────┴──────┐
   │             │
approve        reject
   │             │
   ▼             ▼
┌──────────┐  REJECTED
│ Fix      │
│ Executor │  Executes the approved strategy automatically
└──────────┘  (or produces manual instructions for the engineer).
```

---

## Agent 1 — Signal Fusion

**File:** `backend/agents.py` → `signal_fusion_agent(event)`

### What it does
1. **Deduplication** — checks if an active (non-resolved) incident already exists for the same pipeline. If yes, returns the existing incident and the chain stops.
2. **Priority assignment** — calls GPT-4o with the error message, error code, and failed activity name. The LLM assigns a priority and writes a one-line summary.
3. **Incident creation** — writes the new incident to the database with status `DETECTING`.
4. **Notifications** — fires a Slack/email alert via `notifier.notify_incident_created()`.

### LLM prompt (system role)
> You are a signal fusion agent for pipeline monitoring across cloud platforms (ADF, Synapse, etc.). Given a pipeline failure event (error message, error code, failed activity), assign a priority and write a one-line incident summary.

### LLM response schema
```json
{
  "priority": "P0 | P1 | P2 | P3",
  "summary": "one-line description of the incident"
}
```

### Priority scale
| Priority | Meaning |
|----------|---------|
| P0 | Data loss or data corruption risk |
| P1 | Pipeline fully down, no data flowing |
| P2 | Partial failure, some data may have loaded |
| P3 | Warning-level, pipeline degraded but not failed |

### Fallback (if LLM fails)
Defaults to `P1` with the raw error message as the summary. The incident is still created.

### Status after completion
`DETECTING`

---

## Agent 2 — Root Cause Analysis (RCA)

**File:** `backend/agents.py` → `rca_agent(incident)`

### What it does
1. **Context gathering** — fetches up to 10 activity-level run log entries and the full pipeline definition from the platform client (ADF, Synapse, Airflow, Databricks, etc.). The pipeline definition is truncated to 4,000 characters to stay within the context window.
2. **LLM analysis** — sends the error details + logs + definition to GPT-4o and asks for a root cause hypothesis, confidence score, supporting evidence, and an error category.
3. **Low confidence flag** — if `confidence < 0.6`, the log entry is tagged with `[LOW CONFIDENCE — manual review recommended]`.
4. **Incident update** — writes hypothesis, confidence, evidence, and error category back to the incident.

### LLM prompt (system role)
> You are a root cause analysis agent for cloud pipeline orchestration platforms (ADF, Synapse, etc.). Given the error details, activity-level run logs, and pipeline definition, identify the single most likely root cause.

### LLM response schema
```json
{
  "hypothesis": "concise root cause statement",
  "confidence": 0.85,
  "evidence": ["observation 1", "observation 2"],
  "error_category": "connection_failure"
}
```

### Error categories
| Category | Description |
|----------|-------------|
| `schema_mismatch` | Column rename, type change, or incompatible schema |
| `connection_failure` | Network timeout, DNS failure, firewall block |
| `timeout` | Activity exceeded its time limit |
| `data_quality` | Null values, constraint violations, bad source data |
| `permission_error` | Missing IAM role, revoked credential, RBAC issue |
| `unknown` | Could not determine root cause |

### Fallback (if LLM fails)
Defaults to `unknown` category, confidence `0.2`, and the raw error message as evidence.

### Status after completion
`RCA_IN_PROGRESS` (remains until Playbook agent advances it)

---

## Agent 3 — Playbook Selection

**File:** `backend/agents.py` → `playbook_agent(incident)`

### What it does
1. **Strategy selection** — asks GPT-4o to pick the best fix strategy given the RCA result and to generate ordered, actionable steps.
2. **Dry-run safety check** — the LLM reasons through whether the proposed steps are safe and complete, returning `PASS` or `FAIL`.
3. **HIL gate** — always sets status to `AWAITING_HIL` regardless of strategy. No fix is applied automatically at this stage.
4. **Notifications** — fires a Slack/email alert via `notifier.notify_hil_required()` to prompt the engineer to review.

### LLM prompt (system role)
> You are a playbook selection agent for cloud pipeline self-healing. Given the RCA result, select the best fix strategy and provide step-by-step instructions. Also perform a dry-run check: reason through whether your fix steps are safe, complete, and won't cause data loss.

### LLM response schema
```json
{
  "fix_strategy": "retry",
  "fix_steps": ["Step 1 ...", "Step 2 ..."],
  "dry_run_result": "PASS",
  "dry_run_reasoning": "Retry is idempotent; no data loss risk.",
  "requires_hil": true
}
```

### Fix strategies
| Strategy | When selected | Automated in `auto` mode? |
|----------|--------------|--------------------------|
| `retry` | Transient failures (network blips, throttling) | Yes — pipeline re-triggered automatically |
| `schema_patch` | Column rename or schema mismatch | No — human must apply SQL changes |
| `backfill` | Data gaps or missed time windows | No — human must configure backfill run |
| `credential_rotation` | Auth or permission failures | No — human must rotate secrets |
| `manual_intervention` | Complex or unknown issues | No — step-by-step instructions presented |

### Status after completion
`AWAITING_HIL`

---

## Agent 4 — Manager (Orchestrator)

**File:** `backend/agents.py` → `manager_agent(event)`

### What it does
The Manager is not an LLM agent itself — it is the **orchestration layer** that sequences the three specialist agents and handles failures between them.

1. Runs `signal_fusion_agent(event)` → if deduped (incident already exists in a non-`DETECTING` state), exits immediately.
2. Runs `rca_agent(incident)` → if this throws, calls `_fail_incident()` to set status `FIX_FAILED` and exits.
3. Runs `playbook_agent(incident)` → same failure handling.
4. Writes a final `orchestration_complete` log entry to the incident.

The manager runs in a **background thread** (spawned by `incident_service.trigger_incident()` or FastAPI's `BackgroundTasks`). Each agent failure is caught independently so one bad LLM call cannot crash the entire chain.

### Deduplication guard
If `signal_fusion_agent` returns an incident whose status is not `DETECTING` or `None`, the manager assumes agents have already run for this incident and skips re-running them. This prevents duplicate healing flows when the same failure event is received more than once.

---

## Fix Executor

**File:** `backend/fix_executor.py` → `execute_fix(incident)`

The Fix Executor runs **after** an engineer clicks Approve in the dashboard. It is called by the `POST /hil/decision` endpoint as a `BackgroundTask`.

### Execution flow
```
HIL Approve received
        │
        ▼
  Read fix_strategy from incident
        │
        ├── FIX_MODE=manual ──────────────────► produce markdown instructions
        │                                        status → AWAITING_MANUAL_FIX
        │
        └── FIX_MODE=auto
                │
                ├── strategy=retry ───────────► trigger new pipeline run
                │                               poll every 30 s (up to 10 min)
                │                               status → RESOLVED or FIX_FAILED
                │
                └── strategy=schema_patch      ► produce markdown instructions
                    strategy=backfill             status → AWAITING_MANUAL_FIX
                    strategy=credential_rotation
                    strategy=manual_intervention
```

### Retry execution detail
1. Calls `platform_client.trigger_pipeline(pipeline_name)` to start a new run.
2. Polls `platform_client.get_run_status(run_id)` every 30 seconds with a 10-minute timeout.
3. Terminal states: `Succeeded` → `RESOLVED`; `Failed` / `Cancelled` / `Timeout` → `FIX_FAILED`.
4. Fires `notifier.notify_incident_resolved()` or `notifier.notify_fix_failed()` on completion.

### Manual instructions output
For strategies that require human action, the Fix Executor formats the LLM-generated `fix_steps` into a numbered markdown block:

```markdown
## Manual Fix Instructions — `schema_patch`

**Pipeline:** `ingest_sales`
**Incident:** `<uuid>`
**Run ID:** `<run-id>`

> **Note:** This fix strategy requires manual steps even in auto mode.

### Steps

1. Identify the column that was renamed in the source...
2. Update the mapping in the ADF Copy Activity...

### After Applying

Click **'I've Applied the Fix'** in the monitor dashboard to close this incident.
```

---

## Incident Lifecycle

```
                        ┌──────────────────────────────┐
                        │         DETECTING             │  SignalFusion created incident
                        └──────────────┬───────────────┘
                                       │
                        ┌──────────────▼───────────────┐
                        │       RCA_IN_PROGRESS         │  RCA agent running
                        └──────────────┬───────────────┘
                                       │
                        ┌──────────────▼───────────────┐
                        │    PLAYBOOK_IN_PROGRESS       │  Playbook agent running
                        └──────────────┬───────────────┘
                                       │
                        ┌──────────────▼───────────────┐
                        │        AWAITING_HIL           │  Waiting for engineer decision
                        └──────┬───────────────┬───────┘
                               │               │
                           approve           reject
                               │               │
               ┌───────────────▼──┐         ┌──▼──────┐
               │      FIXING      │         │ REJECTED│
               └──────┬───────┬───┘         └─────────┘
                      │       │
                  success   failure
                      │       │
               ┌──────▼─┐  ┌──▼────────┐
               │RESOLVED│  │FIX_FAILED │
               └────────┘  └───────────┘
                                   │
                        ┌──────────▼──────────────┐
                        │   AWAITING_MANUAL_FIX    │  Manual-mode or complex strategy
                        └─────────────────────────┘
```

### Status descriptions
| Status | Set by | Meaning |
|--------|--------|---------|
| `DETECTING` | SignalFusion | Incident created, agents starting |
| `RCA_IN_PROGRESS` | RCA agent | Analysing run logs and pipeline definition |
| `PLAYBOOK_IN_PROGRESS` | Playbook agent | Selecting fix strategy |
| `AWAITING_HIL` | Playbook agent | Plan ready; waiting for engineer approve/reject |
| `FIXING` | Fix Executor | Automated fix in progress (retry strategy) |
| `RESOLVED` | Fix Executor | Retry succeeded; pipeline is healthy again |
| `FIX_FAILED` | Fix Executor / Manager | Fix attempt failed or agent error |
| `REJECTED` | HIL decision | Engineer chose not to apply the fix |
| `AWAITING_MANUAL_FIX` | Fix Executor | Step-by-step instructions presented; awaiting human action |

---

## Real-Time Streaming

Every status transition and agent log entry is broadcast over WebSocket (`/ws/incidents/{incident_id}`) using `ws_manager.broadcast_sync()`. The frontend's `AgentLog` component consumes these events to render a live timeline. Each message has the shape:

```json
{
  "type": "incident_update",
  "incident_id": "<uuid>",
  "status": "RCA_IN_PROGRESS",
  "log_entry": {
    "timestamp": "2026-03-10T08:00:00Z",
    "agent": "RCA",
    "action": "started",
    "detail": "Fetching pipeline run logs and definition."
  }
}
```

---

## Notification Events

| Event | Trigger | Channel |
|-------|---------|---------|
| Incident created | SignalFusion completes | Slack + Email |
| HIL required | Playbook completes | Slack + Email |
| Incident resolved | Retry succeeds | Slack + Email |
| Fix failed | Retry fails or times out | Slack + Email |

Notifications are sent by `backend/notifier.py` and are fire-and-forget (failures are caught and logged, not re-raised).
