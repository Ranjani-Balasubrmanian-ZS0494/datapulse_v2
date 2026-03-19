"""
Human-in-the-Loop (HIL) gate via Microsoft Teams incoming webhook.

Flow:
    1. POST adaptive card to Teams incoming webhook with incident summary,
       evidence, dry-run results, and two URLs:
       /hil/approve/{hil_id} and /hil/reject/{hil_id}
    2. Write pending HIL record to ADLS /hil/{hil_id}.json with status="pending"
    3. Poll ADLS every 30s for up to 30 minutes
    4. Azure Function at /hil/{approve|reject}/{hil_id} writes decision back
    5. Return HILDecision to calling agent

For simulation / testing, set bypass_hil=True to auto-approve instantly.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime
from typing import Any

import aiohttp

import config
from core.state import HILDecision

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Internal: write and read HIL state in ADLS
# ---------------------------------------------------------------------------

_adls = None


def _get_adls():
    global _adls
    if _adls is None:
        from core.adls_client import ADLSClient
        _adls = ADLSClient()
    return _adls


async def _write_hil_pending(hil_id: str, payload: dict[str, Any]) -> None:
    adls = _get_adls()
    path = f"{config.ADLS_HIL_PREFIX}/{hil_id}.json"
    await adls.write_json(path, payload)


async def _read_hil_state(hil_id: str) -> dict[str, Any]:
    adls = _get_adls()
    path = f"{config.ADLS_HIL_PREFIX}/{hil_id}.json"
    return await adls.read_json(path)


# ---------------------------------------------------------------------------
# Internal: Teams card POST
# ---------------------------------------------------------------------------

async def _post_teams_card(
    webhook_url: str,
    hil_id: str,
    hil_type: str,
    incident_id: str,
    reason: str,
    evidence: dict[str, Any],
    dry_run_result: dict[str, Any] | None = None,
) -> None:
    """Post an Adaptive Card to Teams with approve/reject action buttons."""

    approve_url = f"{config.HIL_BASE_URL}/hil/approve/{hil_id}"
    reject_url = f"{config.HIL_BASE_URL}/hil/reject/{hil_id}"

    evidence_text = json.dumps(evidence, indent=2, default=str)[:1500]
    dry_run_text = json.dumps(dry_run_result, indent=2, default=str)[:800] if dry_run_result else "N/A"

    card = {
        "@type": "MessageCard",
        "@context": "http://schema.org/extensions",
        "themeColor": "FF0000" if hil_type == "HIL-1" else "FFA500",
        "summary": f"[{hil_type}] Self-Healing Pipeline - Human Review Required",
        "sections": [
            {
                "activityTitle": f"🚨 {hil_type} — Human Review Required",
                "activitySubtitle": f"Incident: {incident_id}",
                "activityText": reason,
                "facts": [
                    {"name": "HIL ID", "value": hil_id},
                    {"name": "Type", "value": hil_type},
                    {"name": "Incident", "value": incident_id},
                    {"name": "Reason", "value": reason},
                ],
            },
            {
                "title": "Evidence",
                "text": f"```\n{evidence_text}\n```",
            },
            {
                "title": "Dry-Run Result",
                "text": f"```\n{dry_run_text}\n```",
            },
        ],
        "potentialAction": [
            {
                "@type": "HttpPOST",
                "name": "✅ Approve",
                "target": approve_url,
                "body": json.dumps({"hil_id": hil_id, "decision": "approve", "decided_by": "teams_user"}),
            },
            {
                "@type": "HttpPOST",
                "name": "❌ Reject",
                "target": reject_url,
                "body": json.dumps({"hil_id": hil_id, "decision": "reject", "decided_by": "teams_user"}),
            },
        ],
    }

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(webhook_url, json=card) as resp:
                if resp.status not in (200, 202):
                    body = await resp.text()
                    logger.warning(
                        "Teams webhook returned %d: %s", resp.status, body[:200]
                    )
                else:
                    logger.info("Teams card posted for HIL %s", hil_id)
    except Exception as exc:
        # Non-fatal: HIL poll can still succeed if someone writes directly
        logger.error("Failed to post Teams card: %s", exc)


# ---------------------------------------------------------------------------
# Public: post HIL request
# ---------------------------------------------------------------------------

async def post_hil_request(
    incident_id: str,
    hil_type: str,
    reason: str,
    evidence: dict[str, Any],
    dry_run_result: dict[str, Any] | None = None,
    bypass_hil: bool = False,
) -> str:
    """
    Send a HIL request to Teams and write the pending record to ADLS.

    Args:
        incident_id:    Incident UUID.
        hil_type:       "HIL-1" (RCA review) or "HIL-2" (playbook approval).
        reason:         Why human review is needed.
        evidence:       Supporting evidence dict.
        dry_run_result: Dry-run output (for HIL-2 playbook approval).
        bypass_hil:     If True, auto-approve immediately (for testing).

    Returns:
        hil_id string.
    """
    hil_id = str(uuid.uuid4())
    pending_record = {
        "hil_id": hil_id,
        "hil_type": hil_type,
        "incident_id": incident_id,
        "reason": reason,
        "evidence": evidence,
        "dry_run_result": dry_run_result,
        "status": "pending",
        "created_at": datetime.utcnow().isoformat(),
    }

    await _write_hil_pending(hil_id, pending_record)

    if bypass_hil:
        logger.info("[HIL] bypass_hil=True — auto-approving HIL %s", hil_id)
        pending_record["status"] = "approved"
        pending_record["decision"] = "approve"
        pending_record["decided_by"] = "bypass_hil"
        pending_record["decided_at"] = datetime.utcnow().isoformat()
        await _write_hil_pending(hil_id, pending_record)
        return hil_id

    # Post Teams card
    await _post_teams_card(
        webhook_url=config.TEAMS_WEBHOOK_URL,
        hil_id=hil_id,
        hil_type=hil_type,
        incident_id=incident_id,
        reason=reason,
        evidence=evidence,
        dry_run_result=dry_run_result,
    )

    return hil_id


# ---------------------------------------------------------------------------
# Public: poll for HIL decision
# ---------------------------------------------------------------------------

async def poll_hil_decision(
    hil_id: str,
    timeout_seconds: int = 1800,
    poll_interval_seconds: int = 30,
    bypass_hil: bool = False,
) -> HILDecision:
    """
    Poll ADLS every *poll_interval_seconds* until a decision is recorded
    or *timeout_seconds* is reached.

    Args:
        hil_id:                HIL record UUID.
        timeout_seconds:       Maximum wait time (default 30 minutes).
        poll_interval_seconds: Poll interval (default 30 seconds).
        bypass_hil:            If True, return immediate approval.

    Returns:
        HILDecision object.

    Raises:
        TimeoutError: If no decision arrives within the timeout.
    """
    if bypass_hil:
        return HILDecision(
            hil_id=hil_id,
            hil_type="BYPASS",
            decision="approve",
            decided_by="bypass_hil",
            decided_at=datetime.utcnow(),
            notes="Auto-approved by bypass_hil flag",
        )

    elapsed = 0
    while elapsed < timeout_seconds:
        state = await _read_hil_state(hil_id)
        if state.get("status") in ("approved", "rejected"):
            return HILDecision(
                hil_id=hil_id,
                hil_type=state.get("hil_type", "HIL"),
                decision=state.get("decision", "reject"),
                decided_by=state.get("decided_by", "unknown"),
                decided_at=datetime.fromisoformat(
                    state.get("decided_at", datetime.utcnow().isoformat())
                ),
                notes=state.get("notes"),
            )

        logger.info(
            "[HIL] %s still pending — elapsed %ds / %ds",
            hil_id,
            elapsed,
            timeout_seconds,
        )
        await asyncio.sleep(poll_interval_seconds)
        elapsed += poll_interval_seconds

    raise TimeoutError(
        f"HIL {hil_id} timed out after {timeout_seconds}s with no decision"
    )


# ---------------------------------------------------------------------------
# Convenience: full HIL gate (post + poll) used by agents
# ---------------------------------------------------------------------------

async def hil_gate(
    incident_id: str,
    hil_type: str,
    reason: str,
    evidence: dict[str, Any],
    dry_run_result: dict[str, Any] | None = None,
    bypass_hil: bool = False,
    timeout_seconds: int = 1800,
) -> HILDecision:
    """
    Post a HIL request and poll until a decision is received.

    Args:
        incident_id:    Incident UUID.
        hil_type:       "HIL-1" or "HIL-2".
        reason:         Human-readable rationale.
        evidence:       Supporting evidence.
        dry_run_result: Dry-run output for playbook approval.
        bypass_hil:     Auto-approve without Teams (for testing).
        timeout_seconds: Polling timeout.

    Returns:
        HILDecision with approve/reject verdict.
    """
    hil_id = await post_hil_request(
        incident_id=incident_id,
        hil_type=hil_type,
        reason=reason,
        evidence=evidence,
        dry_run_result=dry_run_result,
        bypass_hil=bypass_hil,
    )
    return await poll_hil_decision(
        hil_id=hil_id,
        timeout_seconds=timeout_seconds,
        bypass_hil=bypass_hil,
    )
