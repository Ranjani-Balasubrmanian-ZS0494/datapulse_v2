"""
agents.py
---------
Four LLM-powered agents that detect, analyse, and plan remediation for
ADF pipeline failures.  All OpenAI calls are wrapped in try/except so a
single agent failure never crashes the entire healing flow.

Agent flow (orchestrated by manager_agent):
    signal_fusion_agent  →  rca_agent  →  playbook_agent
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from openai import OpenAI

from config import settings
import incident_store
from ws_manager import broadcast_sync

# ---------------------------------------------------------------------------
# OpenAI client (lazy singleton)
# ---------------------------------------------------------------------------

_client: OpenAI | None = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(api_key=settings.OPENAI_API_KEY)
    return _client


def _call_llm(system_prompt: str, user_message: str) -> dict[str, Any]:
    """Call OpenAI and parse JSON response. Raises ValueError on bad JSON."""
    response = _get_client().chat.completions.create(
        model=settings.OPENAI_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
        temperature=0.2,
        response_format={"type": "json_object"},
    )
    content = response.choices[0].message.content or "{}"
    try:
        return json.loads(content)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"LLM returned non-JSON: {exc}\nRaw content: {content}"
        ) from exc


def _log_entry(agent: str, action: str, detail: str) -> dict[str, str]:
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "agent": agent,
        "action": action,
        "detail": detail,
    }


# ---------------------------------------------------------------------------
# Agent 1 — Signal Fusion
# ---------------------------------------------------------------------------

def signal_fusion_agent(event) -> dict[str, Any]:
    """
    Creates (or deduplicates) an incident for the pipeline failure event.
    Assigns P0-P3 priority via GPT-4o.
    Returns the incident dict.
    """
    # --- Dedup: skip if an active incident already exists for this pipeline ---
    active = [
        i
        for i in incident_store.list_incidents(pipeline_name=event.pipeline_name)
        if i.get("status") not in ("RESOLVED", "REJECTED", "FIX_FAILED")
    ]
    if active:
        print(
            f"[SignalFusion] Active incident {active[0]['id']} already exists "
            f"for '{event.pipeline_name}' — skipping dedup."
        )
        return active[0]

    system_prompt = (
        "You are a signal fusion agent for pipeline monitoring across cloud platforms (ADF, Synapse, etc.). "
        "Given a pipeline failure event (error message, error code, failed activity), "
        "assign a priority and write a one-line incident summary.\n"
        "Priority scale:\n"
        "  P0 — data loss or data corruption risk\n"
        "  P1 — pipeline fully down, no data flowing\n"
        "  P2 — partial failure, some data may have loaded\n"
        "  P3 — warning-level, pipeline degraded but not failed\n"
        "Respond ONLY in valid JSON with keys: priority (str), summary (str)."
    )
    user_message = json.dumps(
        {
            "pipeline_name": event.pipeline_name,
            "error_message": event.error_message,
            "error_code": event.error_code,
            "failed_activity": event.failed_activity,
        }
    )

    try:
        result = _call_llm(system_prompt, user_message)
    except Exception as exc:
        print(f"[SignalFusion] LLM call failed: {exc}")
        result = {
            "priority": "P1",
            "summary": f"Pipeline failure in '{event.pipeline_name}': {str(event.error_message)[:120]}",
        }

    incident = incident_store.create_incident(event)
    log = _log_entry(
        "SignalFusion",
        "incident_created",
        f"Priority {result.get('priority', 'P1')}: {result.get('summary', '')}",
    )
    incident = incident_store.update_incident(
        incident["id"],
        status="DETECTING",
        priority=result.get("priority", "P1"),
        agent_log=incident.get("agent_log", []) + [log],
    )
    try:
        broadcast_sync(incident["id"], {
            "type": "incident_update",
            "incident_id": incident["id"],
            "status": incident.get("status"),
            "log_entry": log,
        })
    except Exception:
        pass
    try:
        import notifier
        notifier.notify_incident_created(incident)
    except Exception as exc:
        print(f"[SignalFusion] Notification failed: {exc}")
    return incident


# ---------------------------------------------------------------------------
# Agent 2 — Root Cause Analysis
# ---------------------------------------------------------------------------

def rca_agent(incident: dict[str, Any]) -> dict[str, Any]:
    """
    Fetches run logs and pipeline definition then asks GPT-4o for root cause.
    Updates incident with hypothesis, confidence, evidence, error_category.
    """
    incident = incident_store.update_incident(
        incident["id"],
        status="RCA_IN_PROGRESS",
        agent_log=incident.get("agent_log", [])
        + [_log_entry("RCA", "started", "Fetching pipeline run logs and definition.")],
    )

    # Fetch supporting context using the right platform client
    platform = incident.get("platform", "adf")
    try:
        from pipeline_client import get_pipeline_clients
        clients = get_pipeline_clients()
        platform_client = next((c for c in clients if c.platform == platform), None)
        if platform_client is None and clients:
            platform_client = clients[0]
    except Exception:
        platform_client = None

    try:
        run_logs = platform_client.get_run_logs(incident["run_id"]) if platform_client else []
    except Exception as exc:
        run_logs = [{"error": f"Could not fetch run logs: {exc}"}]

    try:
        pipeline_def = platform_client.get_pipeline_definition(incident["pipeline_name"]) if platform_client else {}
        # Trim to avoid exceeding context limits
        pipeline_def_str = json.dumps(pipeline_def)[:4000]
    except Exception as exc:
        pipeline_def_str = f"Could not fetch pipeline definition: {exc}"

    system_prompt = (
        "You are a root cause analysis agent for cloud pipeline orchestration platforms (ADF, Synapse, etc.). "
        "Given the error details, activity-level run logs, and pipeline definition, "
        "identify the single most likely root cause.\n"
        "Error categories: schema_mismatch, connection_failure, timeout, "
        "data_quality, permission_error, unknown.\n"
        "Respond ONLY in valid JSON with keys:\n"
        "  hypothesis (str) — concise root cause statement\n"
        "  confidence (float 0-1) — your confidence level\n"
        "  evidence (list of str) — supporting observations\n"
        "  error_category (str) — one of the categories above"
    )
    user_message = json.dumps(
        {
            "incident_id": incident["id"],
            "pipeline_name": incident["pipeline_name"],
            "error_message": incident["error_message"],
            "error_code": incident["error_code"],
            "failed_activity": incident["failed_activity"],
            "run_logs": run_logs[:10],
            "pipeline_definition": pipeline_def_str,
        }
    )

    try:
        result = _call_llm(system_prompt, user_message)
    except Exception as exc:
        print(f"[RCA] LLM call failed: {exc}")
        result = {
            "hypothesis": f"Unable to determine root cause automatically: {exc}",
            "confidence": 0.2,
            "evidence": [incident.get("error_message", "")],
            "error_category": "unknown",
        }

    confidence = float(result.get("confidence", 0.0))
    low_conf_flag = " [LOW CONFIDENCE — manual review recommended]" if confidence < 0.6 else ""

    log = _log_entry(
        "RCA",
        "completed",
        (
            f"Hypothesis: {result.get('hypothesis', 'Unknown')}. "
            f"Confidence: {confidence:.0%}. "
            f"Category: {result.get('error_category', 'unknown')}.{low_conf_flag}"
        ),
    )

    incident = incident_store.update_incident(
        incident["id"],
        status="RCA_IN_PROGRESS",
        rca_hypothesis=result.get("hypothesis"),
        rca_confidence=confidence,
        rca_evidence=result.get("evidence", []),
        rca_error_category=result.get("error_category", "unknown"),
        agent_log=incident.get("agent_log", []) + [log],
    )
    try:
        broadcast_sync(incident["id"], {
            "type": "incident_update",
            "incident_id": incident["id"],
            "status": incident.get("status"),
            "log_entry": log,
        })
    except Exception:
        pass
    return incident


# ---------------------------------------------------------------------------
# Agent 3 — Playbook Selection
# ---------------------------------------------------------------------------

def playbook_agent(incident: dict[str, Any]) -> dict[str, Any]:
    """
    Selects a fix strategy and step-by-step instructions.
    Also performs a dry-run safety check via LLM reasoning.
    Sets incident status to AWAITING_HIL.
    """
    incident = incident_store.update_incident(
        incident["id"],
        status="PLAYBOOK_IN_PROGRESS",
        agent_log=incident.get("agent_log", [])
        + [_log_entry("Playbook", "started", "Selecting fix strategy.")],
    )

    system_prompt = (
        "You are a playbook selection agent for cloud pipeline self-healing. "
        "Given the RCA result, select the best fix strategy and provide step-by-step instructions.\n"
        "Fix strategies:\n"
        "  retry              — for transient failures (network blips, throttling)\n"
        "  schema_patch       — for column rename or schema mismatch issues\n"
        "  backfill           — for data gaps or missed time windows\n"
        "  credential_rotation — for authentication or permission failures\n"
        "  manual_intervention — for complex or unknown issues\n\n"
        "Also perform a dry-run check: reason through whether your fix steps are safe, "
        "complete, and won't cause data loss. Set dry_run_result to PASS or FAIL accordingly.\n"
        "Respond ONLY in valid JSON with keys:\n"
        "  fix_strategy (str)\n"
        "  fix_steps (list of str) — ordered, actionable steps\n"
        "  dry_run_result (str) — PASS or FAIL\n"
        "  dry_run_reasoning (str) — why the fix is safe/unsafe\n"
        "  requires_hil (bool) — always true for schema_patch, credential_rotation, manual_intervention"
    )
    user_message = json.dumps(
        {
            "incident_id": incident["id"],
            "pipeline_name": incident["pipeline_name"],
            "error_message": incident["error_message"],
            "error_category": incident.get("rca_error_category", "unknown"),
            "rca_hypothesis": incident.get("rca_hypothesis"),
            "rca_confidence": incident.get("rca_confidence"),
            "rca_evidence": incident.get("rca_evidence", []),
            "fix_mode": incident.get("fix_mode", settings.FIX_MODE),
        }
    )

    try:
        result = _call_llm(system_prompt, user_message)
    except Exception as exc:
        print(f"[Playbook] LLM call failed: {exc}")
        result = {
            "fix_strategy": "manual_intervention",
            "fix_steps": [
                "Investigate the pipeline failure manually in ADF Monitor.",
                "Check activity run logs for detailed error context.",
                f"Error: {exc}",
            ],
            "dry_run_result": "FAIL",
            "dry_run_reasoning": "Could not generate automated playbook — manual review required.",
            "requires_hil": True,
        }

    log = _log_entry(
        "Playbook",
        "completed",
        (
            f"Strategy: {result.get('fix_strategy', 'manual_intervention')}. "
            f"Dry run: {result.get('dry_run_result', 'FAIL')}. "
            f"HIL required: {result.get('requires_hil', True)}. "
            "Awaiting human approval."
        ),
    )

    incident = incident_store.update_incident(
        incident["id"],
        status="AWAITING_HIL",
        fix_strategy=result.get("fix_strategy", "manual_intervention"),
        fix_steps=result.get("fix_steps", []),
        agent_log=incident.get("agent_log", []) + [log],
    )
    try:
        broadcast_sync(incident["id"], {
            "type": "incident_update",
            "incident_id": incident["id"],
            "status": incident.get("status"),
            "log_entry": log,
        })
    except Exception:
        pass
    try:
        import notifier
        notifier.notify_hil_required(incident)
    except Exception as exc:
        print(f"[Playbook] HIL notification failed: {exc}")
    return incident


# ---------------------------------------------------------------------------
# Agent 4 — Manager (orchestrator)
# ---------------------------------------------------------------------------

def manager_agent(event) -> None:
    """
    Orchestrates the full healing flow: signal_fusion → rca → playbook.
    Runs in a background thread. Each agent failure is caught and logged.
    """
    print(
        f"[Manager] Starting healing flow for '{event.pipeline_name}' run {event.run_id}"
    )

    # --- Signal Fusion ---
    try:
        incident = signal_fusion_agent(event)
    except Exception as exc:
        print(f"[Manager] SignalFusion agent failed: {exc}")
        return

    # If deduped (returned existing incident with advanced status), skip re-running agents
    if incident.get("status") not in ("DETECTING", None):
        print(
            f"[Manager] Incident {incident['id']} already in status "
            f"'{incident.get('status')}' — skipping agent re-run."
        )
        return

    # --- RCA ---
    try:
        incident = rca_agent(incident)
    except Exception as exc:
        print(f"[Manager] RCA agent failed: {exc}")
        _fail_incident(incident, "RCA", exc)
        return

    # --- Playbook ---
    try:
        incident = playbook_agent(incident)
    except Exception as exc:
        print(f"[Manager] Playbook agent failed: {exc}")
        _fail_incident(incident, "Playbook", exc)
        return

    # --- Final orchestration log ---
    try:
        final_log = _log_entry(
            "Manager",
            "orchestration_complete",
            f"All agents finished. Incident {incident['id']} is AWAITING_HIL — no fix applied yet.",
        )
        incident_store.update_incident(
            incident["id"],
            agent_log=incident.get("agent_log", []) + [final_log],
        )
        try:
            broadcast_sync(incident["id"], {
                "type": "incident_update",
                "incident_id": incident["id"],
                "status": "AWAITING_HIL",
                "log_entry": final_log,
            })
        except Exception:
            pass
    except Exception as exc:
        print(f"[Manager] Could not write final log entry: {exc}")

    print(f"[Manager] Healing flow complete for incident {incident['id']}")


def handle_adf_failure_event(raw_payload: dict[str, Any]) -> None:
    """
    Convenience entry-point for ADF events.
    Normalises the raw payload to a NormalizedEvent and runs the full healing
    flow in the *current* thread (caller is responsible for threading).
    """
    from event_normalizer import normalize
    event = normalize("adf", raw_payload)
    manager_agent(event)


def _fail_incident(incident: dict[str, Any], agent_name: str, exc: Exception) -> None:
    """Mark an incident as FIX_FAILED with an error log entry."""
    try:
        incident_store.update_incident(
            incident["id"],
            status="FIX_FAILED",
            agent_log=incident.get("agent_log", [])
            + [_log_entry("Manager", "agent_error", f"{agent_name} agent failed: {exc}")],
        )
    except Exception as inner:
        print(f"[Manager] Could not update incident to FIX_FAILED: {inner}")
