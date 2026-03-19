"""
Signal Fusion Agent

Role:
    Consumes raw monitoring alerts, clusters them by pipeline and time window,
    deduplicates, assigns a unified severity, and creates a single Incident
    record in ADLS.

Inputs:
    list[Alert] — raw alert objects from the monitoring queue

Outputs:
    - Incident object written to ADLS /incident-state/{incident_id}.json
    - alerts_catalog.csv written to ADLS /incident-docs/{incident_id}/
    - triage_trace.md started in ADLS /incident-docs/{incident_id}/
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

import config
from core.adls_client import ADLSClient
from core.openai_client import run_agent
from core.state import Alert, AgentResult

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# OpenAI tool schemas
# ---------------------------------------------------------------------------

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_recent_alerts",
            "description": "Pull recent data quality alerts from the monitoring system",
            "parameters": {
                "type": "object",
                "properties": {
                    "hours": {
                        "type": "integer",
                        "description": "How many hours of alert history to retrieve",
                    }
                },
                "required": ["hours"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_pipeline_metadata",
            "description": "Retrieve pipeline configuration and target table info from Databricks",
            "parameters": {
                "type": "object",
                "properties": {
                    "pipeline_id": {
                        "type": "string",
                        "description": "The Databricks pipeline ID",
                    }
                },
                "required": ["pipeline_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_incident",
            "description": "Persist the synthesized Incident record to ADLS and return incident_id",
            "parameters": {
                "type": "object",
                "properties": {
                    "incident": {
                        "type": "object",
                        "description": "Full Incident dict matching the Incident Pydantic model",
                    }
                },
                "required": ["incident"],
            },
        },
    },
]

# ---------------------------------------------------------------------------
# Tool registry
# ---------------------------------------------------------------------------

from tools.unity_catalog_tools import get_recent_alerts, create_incident
from tools.databricks_tools import get_pipeline_metadata

TOOL_REGISTRY = {
    "get_recent_alerts": get_recent_alerts,
    "get_pipeline_metadata": get_pipeline_metadata,
    "create_incident": create_incident,
}

# ---------------------------------------------------------------------------
# Agent entry point
# ---------------------------------------------------------------------------


def _load_prompt() -> str:
    path = os.path.join(config.PROMPTS_DIR, "fusion.txt")
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


async def run(
    alerts: list[Alert],
    incident_id: str,
    model: str | None = None,
) -> AgentResult:
    """
    Run the Signal Fusion Agent.

    Args:
        alerts:      Raw Alert objects to fuse.
        incident_id: Pre-assigned incident UUID (used for state scoping).
        model:       Override GPT model (defaults to config.OPENAI_MODEL).

    Returns:
        AgentResult with the fusion response and tool call log.
    """
    system_prompt = _load_prompt()

    alerts_json = json.dumps(
        [a.model_dump(mode="json") for a in alerts],
        default=str,
        indent=2,
    )
    user_message = (
        f"Incident ID: {incident_id}\n\n"
        f"You have been given the following raw alerts to fuse into a single incident:\n\n"
        f"{alerts_json}\n\n"
        f"Use the tools provided. Do NOT call get_recent_alerts if alerts are already supplied above. "
        f"Cluster them, deduplicate, assign severity, and create the incident now."
    )

    result = await run_agent(
        system_prompt=system_prompt,
        user_message=user_message,
        tools=TOOLS,
        tool_registry=TOOL_REGISTRY,
        incident_id=incident_id,
        agent_name="fusion",
        model=model,
    )

    logger.info(
        "[fusion] completed for incident %s — %d tool calls",
        incident_id,
        len(result.tool_calls_made),
    )
    return result
