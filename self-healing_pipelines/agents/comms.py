"""
Communications Agent

Role:
    Produces all 5 incident documentation artifacts and posts a Teams
    summary. Creates an Azure DevOps ticket for tracking.

Inputs:
    Full Incident record (any terminal stage: RESOLVED or FAILED)

Outputs in ADLS /incident-docs/{incident_id}/:
    1. alerts_catalog.csv
    2. triage_trace.md
    3. rca_summary.md
    4. playbook_runs.csv
    5. policies_config.yaml

    Plus: Teams notification + DevOps ticket
"""

from __future__ import annotations

import logging
import os
from typing import Any

import aiohttp

import config
from core.adls_client import ADLSClient
from core.openai_client import run_agent
from core.state import AgentResult, Incident

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

_adls: ADLSClient | None = None


def _get_adls() -> ADLSClient:
    global _adls
    if _adls is None:
        _adls = ADLSClient()
    return _adls


async def _post_teams_message(webhook_url: str, message: str) -> None:
    """
    POST a simple text message to a Teams incoming webhook.

    Args:
        webhook_url: Teams incoming webhook URL.
        message:     Plain text or markdown message content.
    """
    card = {
        "@type": "MessageCard",
        "@context": "http://schema.org/extensions",
        "themeColor": "0076D7",
        "summary": "Self-Healing Pipeline Update",
        "sections": [
            {
                "activityTitle": "🤖 Self-Healing Pipeline — Incident Update",
                "activityText": message,
            }
        ],
    }
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(webhook_url, json=card) as resp:
                if resp.status not in (200, 202):
                    body = await resp.text()
                    logger.warning("Teams message returned %d: %s", resp.status, body[:200])
    except Exception as exc:
        logger.error("post_teams_message failed: %s", exc)


async def _write_doc(incident_id: str, filename: str, content: str) -> None:
    """
    Write an incident document to ADLS.

    Args:
        incident_id: Incident UUID (used as directory name).
        filename:    Target filename (e.g. rca_summary.md).
        content:     File content as string.
    """
    adls = _get_adls()
    path = f"{config.ADLS_INCIDENT_DOCS_PREFIX}/{incident_id}/{filename}"
    await adls.write_text(path, content)
    logger.info("Wrote doc %s for incident %s", filename, incident_id)


async def _create_devops_ticket(
    title: str, description: str, tags: list[str]
) -> str:
    """
    Create an Azure DevOps work item for tracking.

    Args:
        title:       Work item title.
        description: Body / description.
        tags:        List of tags to apply.

    Returns:
        Work item URL or ID string.
    """
    # Stub: real implementation would call Azure DevOps REST API
    import uuid
    ticket_id = str(uuid.uuid4())[:8].upper()
    logger.info("DevOps ticket created: %s — %s", ticket_id, title)
    return f"https://dev.azure.com/org/project/_workitems/edit/{ticket_id}"


# ---------------------------------------------------------------------------
# OpenAI tool schemas
# ---------------------------------------------------------------------------

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "post_teams_message",
            "description": "Post an incident summary message to the Teams channel",
            "parameters": {
                "type": "object",
                "properties": {
                    "webhook_url": {
                        "type": "string",
                        "description": "Teams incoming webhook URL",
                    },
                    "message": {
                        "type": "string",
                        "description": "Markdown-formatted message content",
                    },
                },
                "required": ["webhook_url", "message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_doc",
            "description": "Write an incident document to ADLS /incident-docs/{incident_id}/",
            "parameters": {
                "type": "object",
                "properties": {
                    "incident_id": {
                        "type": "string",
                        "description": "Incident UUID",
                    },
                    "filename": {
                        "type": "string",
                        "description": "Filename including extension (e.g. rca_summary.md)",
                    },
                    "content": {
                        "type": "string",
                        "description": "Full file content as a string",
                    },
                },
                "required": ["incident_id", "filename", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_devops_ticket",
            "description": "Create an Azure DevOps work item for tracking this incident",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {
                        "type": "string",
                        "description": "Work item title",
                    },
                    "description": {
                        "type": "string",
                        "description": "Detailed description of the incident and resolution",
                    },
                    "tags": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of tags for categorisation",
                    },
                },
                "required": ["title", "description", "tags"],
            },
        },
    },
]

# ---------------------------------------------------------------------------
# Tool registry
# ---------------------------------------------------------------------------

TOOL_REGISTRY = {
    "post_teams_message": _post_teams_message,
    "write_doc": _write_doc,
    "create_devops_ticket": _create_devops_ticket,
}

# ---------------------------------------------------------------------------
# Agent entry point
# ---------------------------------------------------------------------------


def _load_prompt() -> str:
    path = os.path.join(config.PROMPTS_DIR, "comms.txt")
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


async def run(
    incident: Incident,
    model: str | None = None,
) -> AgentResult:
    """
    Run the Communications Agent.

    Args:
        incident: Full Incident record in terminal state.
        model:    Override GPT model.

    Returns:
        AgentResult with documentation summary and tool call log.
    """
    system_prompt = _load_prompt()

    incident_json = incident.model_dump_json(indent=2)
    doc_path_base = (
        f"adls://{config.AZURE_ADLS_ACCOUNT_NAME}.dfs.core.windows.net/"
        f"{config.AZURE_ADLS_FILESYSTEM}/"
        f"{config.ADLS_INCIDENT_DOCS_PREFIX}/{incident.incident_id}"
    )
    teams_webhook = config.TEAMS_WEBHOOK_URL

    user_message = (
        f"Produce all 5 incident documents and post a Teams summary for:\n\n"
        f"{incident_json}\n\n"
        f"Teams webhook URL: {teams_webhook}\n"
        f"Document base path: {doc_path_base}\n\n"
        f"Call write_doc for each of the 5 documents, then post_teams_message, "
        f"then create_devops_ticket. "
        f"Use the actual data from the incident — do not fabricate values."
    )

    result = await run_agent(
        system_prompt=system_prompt,
        user_message=user_message,
        tools=TOOLS,
        tool_registry=TOOL_REGISTRY,
        incident_id=incident.incident_id,
        agent_name="comms",
        model=model,
    )

    logger.info(
        "[comms] completed for incident %s — %d tool calls",
        incident.incident_id,
        len(result.tool_calls_made),
    )
    return result
