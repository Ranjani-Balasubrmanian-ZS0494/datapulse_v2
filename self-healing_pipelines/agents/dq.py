"""
Data Quality Validation Agent

Role:
    Runs Great Expectations suites against the fixed tables, compares
    metrics to baselines, checks SLO compliance, and marks the incident
    RESOLVED or FAILED.

Inputs:
    Incident + ExecutionResult (incident must be at FIX_APPLIED stage)

Outputs:
    - DQResult written to incident state in ADLS
    - Incident stage advanced to VALIDATED (then RESOLVED) or FAILED
"""

from __future__ import annotations

import logging
import os
from typing import Any

import config
from core.openai_client import run_agent
from core.state import AgentResult, Incident

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# OpenAI tool schemas
# ---------------------------------------------------------------------------

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "run_gx_suite",
            "description": "Execute a Great Expectations validation suite against a table",
            "parameters": {
                "type": "object",
                "properties": {
                    "table_name": {
                        "type": "string",
                        "description": "Fully-qualified table name to validate",
                    },
                    "suite_name": {
                        "type": "string",
                        "description": "Name of the GX expectation suite",
                    },
                },
                "required": ["table_name", "suite_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_baseline_metrics",
            "description": "Retrieve historical baseline quality metrics for a table",
            "parameters": {
                "type": "object",
                "properties": {
                    "table_name": {
                        "type": "string",
                        "description": "Fully-qualified table name",
                    }
                },
                "required": ["table_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_pipeline_lag",
            "description": "Return current pipeline lag in hours relative to expected schedule",
            "parameters": {
                "type": "object",
                "properties": {
                    "pipeline_id": {
                        "type": "string",
                        "description": "Databricks pipeline ID",
                    }
                },
                "required": ["pipeline_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mark_incident_resolved",
            "description": "Set the incident stage to RESOLVED in ADLS — call only when ALL DQ checks pass",
            "parameters": {
                "type": "object",
                "properties": {
                    "incident_id": {
                        "type": "string",
                        "description": "Incident UUID",
                    }
                },
                "required": ["incident_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mark_incident_failed",
            "description": "Set the incident stage to FAILED in ADLS — call when any DQ check fails",
            "parameters": {
                "type": "object",
                "properties": {
                    "incident_id": {
                        "type": "string",
                        "description": "Incident UUID",
                    },
                    "reason": {
                        "type": "string",
                        "description": "Specific check that failed with observed vs expected values",
                    },
                },
                "required": ["incident_id", "reason"],
            },
        },
    },
]

# ---------------------------------------------------------------------------
# Tool registry
# ---------------------------------------------------------------------------

from tools.delta_tools import (
    run_gx_suite,
    get_baseline_metrics,
    get_pipeline_lag,
    mark_incident_resolved,
    mark_incident_failed,
)

TOOL_REGISTRY = {
    "run_gx_suite": run_gx_suite,
    "get_baseline_metrics": get_baseline_metrics,
    "get_pipeline_lag": get_pipeline_lag,
    "mark_incident_resolved": mark_incident_resolved,
    "mark_incident_failed": mark_incident_failed,
}

# ---------------------------------------------------------------------------
# Agent entry point
# ---------------------------------------------------------------------------


def _load_prompt() -> str:
    path = os.path.join(config.PROMPTS_DIR, "dq.txt")
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


async def run(
    incident: Incident,
    model: str | None = None,
) -> AgentResult:
    """
    Run the Data Quality Validation Agent.

    Args:
        incident: Incident at FIX_APPLIED stage.
        model:    Override GPT model.

    Returns:
        AgentResult with validation verdict and tool call log.
    """
    system_prompt = _load_prompt()

    playbook_summary = "No playbook applied"
    if incident.playbook_run:
        playbook_summary = (
            f"Playbook: {incident.playbook_run.playbook_id}\n"
            f"Status: {incident.playbook_run.status}\n"
            f"Execution result: {incident.playbook_run.execution_result}"
        )

    slo_hours = config.SLO_CATCHUP_HOURS

    user_message = (
        f"Incident ID: {incident.incident_id}\n\n"
        f"Fix applied:\n{playbook_summary}\n\n"
        f"Affected tables: {', '.join(incident.affected_tables)}\n"
        f"Affected pipelines: {', '.join(incident.affected_pipelines)}\n"
        f"SLO catchup window: {slo_hours} hours\n\n"
        f"Run all DQ validation checks for each affected table. "
        f"Compare results against baselines. "
        f"Check pipeline lag is within {slo_hours}h SLO. "
        f"Then call mark_incident_resolved or mark_incident_failed. "
        f"Use suite_name='self_healing_validation' for all tables."
    )

    result = await run_agent(
        system_prompt=system_prompt,
        user_message=user_message,
        tools=TOOLS,
        tool_registry=TOOL_REGISTRY,
        incident_id=incident.incident_id,
        agent_name="dq",
        model=model,
    )

    logger.info(
        "[dq] completed for incident %s — %d tool calls",
        incident.incident_id,
        len(result.tool_calls_made),
    )
    return result
