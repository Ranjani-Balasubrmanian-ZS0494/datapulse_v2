"""
Root Cause Analysis (RCA) Agent

Role:
    Traverses Unity Catalog lineage upstream from the failing table,
    detects schema changes in Delta history, correlates the timeline,
    and produces a scored RCAResult with evidence.

Inputs:
    Incident object (must be at TRIAGED stage)

Outputs:
    - RCAResult with hypothesis, evidence list, confidence score
    - rca_summary.md written to ADLS /incident-docs/{incident_id}/
    - If confidence < 0.75: triggers HIL-1 for human review
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

import config
from core.adls_client import ADLSClient
from core.openai_client import run_agent
from core.state import AgentResult, Incident, RCAResult

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# OpenAI tool schemas
# ---------------------------------------------------------------------------

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_lineage_graph",
            "description": "Traverse Unity Catalog lineage upstream from a failing table",
            "parameters": {
                "type": "object",
                "properties": {
                    "table_name": {
                        "type": "string",
                        "description": "Full table name e.g. catalog.schema.table",
                    },
                    "depth": {
                        "type": "integer",
                        "description": "How many hops upstream to traverse (1–5)",
                    },
                },
                "required": ["table_name", "depth"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_delta_schema_history",
            "description": "Return Delta DESCRIBE HISTORY entries with schema changes",
            "parameters": {
                "type": "object",
                "properties": {
                    "table_name": {
                        "type": "string",
                        "description": "Fully-qualified Delta table name",
                    },
                    "days": {
                        "type": "integer",
                        "description": "Days of history to retrieve",
                    },
                },
                "required": ["table_name", "days"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_pipeline_run_history",
            "description": "Retrieve recent pipeline run statuses from Databricks",
            "parameters": {
                "type": "object",
                "properties": {
                    "pipeline_id": {
                        "type": "string",
                        "description": "Databricks pipeline ID",
                    },
                    "hours": {
                        "type": "integer",
                        "description": "Hours of run history to fetch",
                    },
                },
                "required": ["pipeline_id", "hours"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_null_rate_trend",
            "description": "Fetch hourly null-rate trend for a column in a table",
            "parameters": {
                "type": "object",
                "properties": {
                    "table_name": {
                        "type": "string",
                        "description": "Fully-qualified table name",
                    },
                    "column": {
                        "type": "string",
                        "description": "Column name to profile",
                    },
                    "hours": {
                        "type": "integer",
                        "description": "How many hourly samples to return",
                    },
                },
                "required": ["table_name", "column", "hours"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "trigger_hil",
            "description": "Trigger a Human-in-the-Loop review when RCA confidence is low",
            "parameters": {
                "type": "object",
                "properties": {
                    "incident_id": {
                        "type": "string",
                        "description": "Incident UUID",
                    },
                    "reason": {
                        "type": "string",
                        "description": "Why human review is needed",
                    },
                    "evidence": {
                        "type": "object",
                        "description": "Evidence dict to share with reviewer",
                    },
                },
                "required": ["incident_id", "reason", "evidence"],
            },
        },
    },
]

# ---------------------------------------------------------------------------
# Tool registry
# ---------------------------------------------------------------------------

from tools.unity_catalog_tools import get_lineage_graph, get_null_rate_trend
from tools.delta_tools import get_delta_schema_history
from tools.databricks_tools import get_pipeline_run_history


async def _trigger_hil(incident_id: str, reason: str, evidence: dict) -> str:
    """HIL trigger stub — real implementation in hil/teams_webhook.py."""
    from hil.teams_webhook import post_hil_request
    hil_id = await post_hil_request(
        incident_id=incident_id,
        hil_type="HIL-1",
        reason=reason,
        evidence=evidence,
    )
    return hil_id


TOOL_REGISTRY = {
    "get_lineage_graph": get_lineage_graph,
    "get_delta_schema_history": get_delta_schema_history,
    "get_pipeline_run_history": get_pipeline_run_history,
    "get_null_rate_trend": get_null_rate_trend,
    "trigger_hil": _trigger_hil,
}

# ---------------------------------------------------------------------------
# Agent entry point
# ---------------------------------------------------------------------------


def _load_prompt() -> str:
    path = os.path.join(config.PROMPTS_DIR, "rca.txt")
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


async def run(
    incident: Incident,
    model: str | None = None,
) -> AgentResult:
    """
    Run the Root Cause Analysis Agent.

    Args:
        incident: The Incident at TRIAGED stage.
        model:    Override GPT model.

    Returns:
        AgentResult with RCA findings and tool call log.
        The agent writes rca_summary.md to ADLS directly via tool calls.
    """
    system_prompt = _load_prompt()

    incident_json = incident.model_dump_json(indent=2)
    user_message = (
        f"Perform root cause analysis for the following incident:\n\n"
        f"{incident_json}\n\n"
        f"Affected tables: {', '.join(incident.affected_tables)}\n"
        f"Affected pipelines: {', '.join(incident.affected_pipelines)}\n\n"
        f"Follow the investigation methodology in your instructions. "
        f"Use all available tools to gather evidence before forming your hypothesis."
    )

    result = await run_agent(
        system_prompt=system_prompt,
        user_message=user_message,
        tools=TOOLS,
        tool_registry=TOOL_REGISTRY,
        incident_id=incident.incident_id,
        agent_name="rca",
        model=model,
    )

    logger.info(
        "[rca] completed for incident %s — %d tool calls",
        incident.incident_id,
        len(result.tool_calls_made),
    )
    return result
