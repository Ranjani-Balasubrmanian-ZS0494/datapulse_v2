"""
Playbook Execution Agent

Role:
    Selects the best-fit remediation playbook based on RCA output,
    executes a dry-run in the dev workspace, sends a HIL-2 approval
    request, and on approval executes the playbook in production.

Inputs:
    Incident + RCAResult (incident must be at RCA_COMPLETE stage)

Outputs:
    - PlaybookRun with dry-run result, HIL decision, and execution result
    - Incident stage advanced to FIX_APPLIED on success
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
            "name": "get_playbook_registry",
            "description": "Retrieve the list of available remediation playbooks",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_rollback_reference",
            "description": "Return the last known-good Delta version for a table (for rollback playbook)",
            "parameters": {
                "type": "object",
                "properties": {
                    "table_name": {
                        "type": "string",
                        "description": "Fully-qualified Delta table name",
                    }
                },
                "required": ["table_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_dry_run",
            "description": "Execute a playbook dry-run in the dev workspace (no prod data changed)",
            "parameters": {
                "type": "object",
                "properties": {
                    "playbook_id": {
                        "type": "string",
                        "description": "Playbook identifier from registry",
                    },
                    "params": {
                        "type": "object",
                        "description": "Playbook-specific parameters",
                    },
                    "workspace": {
                        "type": "string",
                        "description": "Target workspace — must be 'dev' for dry runs",
                        "default": "dev",
                    },
                },
                "required": ["playbook_id", "params"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "trigger_hil_approval",
            "description": "Send HIL-2 approval request to Teams and wait for human decision",
            "parameters": {
                "type": "object",
                "properties": {
                    "incident_id": {
                        "type": "string",
                        "description": "Incident UUID",
                    },
                    "plan": {
                        "type": "object",
                        "description": "The proposed fix plan (playbook + params)",
                    },
                    "dry_run_result": {
                        "type": "object",
                        "description": "Result of the dry-run execution",
                    },
                },
                "required": ["incident_id", "plan", "dry_run_result"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "execute_playbook",
            "description": "Execute the approved playbook in production",
            "parameters": {
                "type": "object",
                "properties": {
                    "playbook_id": {
                        "type": "string",
                        "description": "Playbook identifier",
                    },
                    "params": {
                        "type": "object",
                        "description": "Playbook-specific parameters",
                    },
                },
                "required": ["playbook_id", "params"],
            },
        },
    },
]

# ---------------------------------------------------------------------------
# Tool registry
# ---------------------------------------------------------------------------

from tools.delta_tools import (
    get_playbook_registry,
    get_rollback_reference,
    run_dry_run,
    execute_playbook,
)


async def _trigger_hil_approval(
    incident_id: str,
    plan: dict[str, Any],
    dry_run_result: dict[str, Any],
) -> dict[str, Any]:
    """Bridge to the HIL gate; bypass_hil is injected at runtime."""
    from hil.teams_webhook import hil_gate
    # bypass_hil injected via module-level flag set by manager
    bypass = _bypass_hil_flag.get(incident_id, False)
    decision = await hil_gate(
        incident_id=incident_id,
        hil_type="HIL-2",
        reason="Playbook approval required before production execution",
        evidence=plan,
        dry_run_result=dry_run_result,
        bypass_hil=bypass,
    )
    return decision.model_dump(mode="json")


# Module-level bypass registry keyed by incident_id
_bypass_hil_flag: dict[str, bool] = {}


def set_bypass_hil(incident_id: str, bypass: bool) -> None:
    """Allow manager / tests to inject bypass_hil flag per incident."""
    _bypass_hil_flag[incident_id] = bypass


TOOL_REGISTRY = {
    "get_playbook_registry": get_playbook_registry,
    "get_rollback_reference": get_rollback_reference,
    "run_dry_run": run_dry_run,
    "trigger_hil_approval": _trigger_hil_approval,
    "execute_playbook": execute_playbook,
}

# ---------------------------------------------------------------------------
# Agent entry point
# ---------------------------------------------------------------------------


def _load_prompt() -> str:
    path = os.path.join(config.PROMPTS_DIR, "playbook.txt")
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


async def run(
    incident: Incident,
    bypass_hil: bool = False,
    model: str | None = None,
) -> AgentResult:
    """
    Run the Playbook Execution Agent.

    Args:
        incident:    Incident at RCA_COMPLETE stage.
        bypass_hil:  Auto-approve HIL gate (for testing).
        model:       Override GPT model.

    Returns:
        AgentResult with execution summary and tool call log.
    """
    # Inject bypass flag so the tool bridge can read it
    set_bypass_hil(incident.incident_id, bypass_hil)

    system_prompt = _load_prompt()

    rca_summary = ""
    if incident.rca:
        rca_summary = (
            f"Hypothesis: {incident.rca.hypothesis}\n"
            f"Root cause table: {incident.rca.root_cause_table}\n"
            f"Lineage path: {' → '.join(incident.rca.lineage_path)}\n"
            f"Confidence: {incident.rca.confidence:.2f}\n"
            f"Evidence:\n" + "\n".join(f"  - {e}" for e in incident.rca.evidence)
        )

    user_message = (
        f"Incident ID: {incident.incident_id}\n\n"
        f"RCA Summary:\n{rca_summary}\n\n"
        f"Affected tables: {', '.join(incident.affected_tables)}\n"
        f"Affected pipelines: {', '.join(incident.affected_pipelines)}\n\n"
        f"Select, dry-run, get approval, then execute the best playbook. "
        f"Follow the sequence in your instructions exactly."
    )

    result = await run_agent(
        system_prompt=system_prompt,
        user_message=user_message,
        tools=TOOLS,
        tool_registry=TOOL_REGISTRY,
        incident_id=incident.incident_id,
        agent_name="playbook",
        model=model,
    )

    logger.info(
        "[playbook] completed for incident %s — %d tool calls",
        incident.incident_id,
        len(result.tool_calls_made),
    )
    return result
