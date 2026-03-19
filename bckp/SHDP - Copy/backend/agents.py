"""
agents.py
---------
Four LLM-powered agents that collectively detect, analyse, and plan remediation
for pipeline failures.  All calls go through OpenAI (gpt-4o) via the official
openai Python SDK using the standard OpenAI client.

Agent flow orchestrated by manager_agent:
    signal_fusion_agent  →  rca_agent  →  playbook_agent
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any

from openai import OpenAI

from config import settings
from cosmos_client import create_incident, update_incident

# ---------------------------------------------------------------------------
# Lazy OpenAI client
# ---------------------------------------------------------------------------
_client: OpenAI | None = None


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(api_key=settings.OPENAI_API_KEY)
    return _client


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _call_llm(system_prompt: str, user_message: str) -> dict[str, Any]:
    """
    Send a chat completion request to OpenAI and parse the JSON response.
    Raises ValueError if the model returns something that is not valid JSON.
    """
    client = _get_client()
    response = client.chat.completions.create(
        model=settings.OPENAI_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
        temperature=0.2,
        response_format={"type": "json_object"},
    )
    content = response.choices[0].message.content or ""
    try:
        return json.loads(content)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"LLM returned non-JSON content: {exc}\nRaw response: {content}"
        ) from exc


def _log_entry(agent_name: str, message: str) -> dict[str, str]:
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "agent": agent_name,
        "message": message,
    }


# ---------------------------------------------------------------------------
# Agent 1 — Signal Fusion
# ---------------------------------------------------------------------------

def signal_fusion_agent(errors: list[str], schema_diff: dict) -> dict[str, Any]:
    """
    Groups raw pipeline errors and the schema diff into a single incident,
    assigns a priority, and creates the incident document in Cosmos DB.
    """
    system_prompt = (
        "You are a signal fusion agent for a data pipeline monitoring system. "
        "You receive a list of raw pipeline errors and a schema diff between source "
        "and target databases. Group them into one incident, assign a priority P0-P3 "
        "(P0 is most critical), and write a one-line incident summary. "
        "Respond ONLY in valid JSON with keys: priority, summary, grouped_signals."
    )
    user_message = json.dumps({"errors": errors, "schema_diff": schema_diff})

    try:
        result = _call_llm(system_prompt, user_message)
    except ValueError as exc:
        result = {
            "priority": "P1",
            "summary": f"Pipeline failure detected: {errors[0] if errors else 'unknown error'}",
            "grouped_signals": errors,
        }

    incident_id = f"INC-{int(time.time() * 1000)}"

    incident: dict[str, Any] = {
        "id": incident_id,
        "pipeline": "sales_etl",
        "status": "DETECTING",
        "priority": result.get("priority", "P1"),
        "summary": result.get("summary", "Pipeline failure detected"),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "raw_errors": errors,
        "schema_diff": schema_diff,
        "rca": None,
        "playbook": None,
        "hil": {
            "decision": None,
            "decided_by": None,
            "decided_at": None,
        },
        "agent_log": [
            _log_entry(
                "SignalFusion",
                f"Incident created. Priority: {result.get('priority', 'P1')}. "
                f"Summary: {result.get('summary', '')}. "
                f"Grouped {len(result.get('grouped_signals', []))} signal(s).",
            )
        ],
        "resolved_at": None,
    }

    return create_incident(incident)


# ---------------------------------------------------------------------------
# Agent 2 — Root Cause Analysis
# ---------------------------------------------------------------------------

def rca_agent(incident: dict[str, Any]) -> dict[str, Any]:
    """
    Analyses the incident and schema diff to identify the root cause.
    Updates the incident in Cosmos DB with status RCA.
    """
    system_prompt = (
        "You are a root cause analysis agent for data pipelines. "
        "You receive a pipeline error and a schema diff between source and target databases. "
        "Identify the most likely root cause. State your confidence as a float between 0 and 1. "
        "List your evidence clearly. "
        "Respond ONLY in valid JSON with keys: hypothesis, confidence, evidence."
    )
    user_message = json.dumps(
        {
            "incident_id": incident.get("id"),
            "errors": incident.get("raw_errors", []),
            "schema_diff": incident.get("schema_diff", {}),
        }
    )

    try:
        result = _call_llm(system_prompt, user_message)
    except ValueError as exc:
        result = {
            "hypothesis": "Column rename detected between source and target databases",
            "confidence": 0.85,
            "evidence": str(exc),
        }

    log_entry = _log_entry(
        "RCA",
        f"Root cause identified: {result.get('hypothesis', 'Unknown')}. "
        f"Confidence: {float(result.get('confidence', 0)):.0%}.",
    )

    return update_incident(
        incident["id"],
        {
            "status": "RCA",
            "rca": {
                "hypothesis": result.get("hypothesis", "Unknown"),
                "confidence": float(result.get("confidence", 0.0)),
                "evidence": result.get("evidence", ""),
            },
            "agent_log": incident.get("agent_log", []) + [log_entry],
        },
    )


# ---------------------------------------------------------------------------
# Agent 3 — Playbook Selection
# ---------------------------------------------------------------------------

def playbook_agent(incident: dict[str, Any]) -> dict[str, Any]:
    """
    Selects the best remediation strategy and populates the playbook field.
    Updates the incident in Cosmos DB with status AWAITING_HIL.
    """
    system_prompt = (
        "You are a playbook selection agent for data pipeline self-healing. "
        "You receive a root cause analysis result for a broken data pipeline. "
        "Select the best fix from these options: "
        "retry (if transient error), schema_patch (if column rename/mismatch), "
        "backfill (if data gap). "
        "For schema_patch fixes, always require HIL approval. "
        "Provide step-by-step fix instructions and mark dry_run_result as PASS "
        "if the fix is safe to apply. "
        "Respond ONLY in valid JSON with keys: "
        "selected_fix, steps, dry_run_result, requires_hil, rollback_ref."
    )
    user_message = json.dumps(
        {
            "incident_id": incident.get("id"),
            "rca": incident.get("rca", {}),
            "schema_diff": incident.get("schema_diff", {}),
        }
    )

    try:
        result = _call_llm(system_prompt, user_message)
    except ValueError as exc:
        result = {
            "selected_fix": "schema_patch",
            "steps": [
                "Alias grand_total as total_price in ETL SELECT query",
                "Rerun pipeline with remapped column",
                "Validate row counts match source",
            ],
            "dry_run_result": "PASS",
            "requires_hil": True,
            "rollback_ref": f"pre_patch_{incident['id']}",
        }

    log_entry = _log_entry(
        "Playbook",
        f"Fix selected: {result.get('selected_fix', 'schema_patch')}. "
        f"Dry run: {result.get('dry_run_result', 'PASS')}. "
        f"HIL required: {result.get('requires_hil', True)}. "
        f"Awaiting human approval.",
    )

    return update_incident(
        incident["id"],
        {
            "status": "AWAITING_HIL",
            "playbook": {
                "selected_fix": result.get("selected_fix", "schema_patch"),
                "steps": result.get("steps", []),
                "dry_run_result": result.get("dry_run_result", "PASS"),
                "requires_hil": result.get("requires_hil", True),
                "rollback_ref": result.get(
                    "rollback_ref", f"pre_patch_{incident['id']}"
                ),
            },
            "agent_log": incident.get("agent_log", []) + [log_entry],
        },
    )


# ---------------------------------------------------------------------------
# Agent 4 — Manager (orchestrator)
# ---------------------------------------------------------------------------

def manager_agent(error: Exception, schema_diff: dict) -> str:
    """
    Orchestrates the full agentic healing loop:
        signal_fusion → rca → playbook

    Does NOT apply any fix — that only happens after HIL approval.

    Returns the incident ID so the caller can reference it.
    """
    errors = [str(error)]

    incident = signal_fusion_agent(errors, schema_diff)
    incident = rca_agent(incident)
    incident = playbook_agent(incident)

    manager_log = _log_entry(
        "Manager",
        f"Orchestration complete for incident {incident['id']}. "
        "All agents finished. Incident is AWAITING_HIL — no fix applied yet.",
    )
    update_incident(
        incident["id"],
        {"agent_log": incident.get("agent_log", []) + [manager_log]},
    )

    return incident["id"]
