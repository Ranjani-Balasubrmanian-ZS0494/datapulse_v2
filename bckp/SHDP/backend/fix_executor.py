"""
fix_executor.py
---------------
Executes approved fixes after HIL approval.

FIX_MODE=auto   — retries are automated; schema_patch / credential_rotation /
                  manual_intervention produce formatted instructions (require
                  human steps even in auto mode).
FIX_MODE=manual — all fixes produce formatted markdown instructions and set
                  status to AWAITING_MANUAL_FIX.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from config import settings
import incident_store


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def execute_fix(incident: dict[str, Any]) -> None:
    """
    Apply the approved fix.  Call this in a background thread/task.
    Updates incident status throughout.
    """
    from agents import _log_entry  # reuse the log helper

    # Use the right platform client based on the incident
    platform = incident.get("platform", "adf")
    try:
        from pipeline_client import get_pipeline_clients
        clients = get_pipeline_clients()
        adf = next((c for c in clients if c.platform == platform), None)
        if adf is None and clients:
            adf = clients[0]
    except Exception as exc:
        print(f"[FixExecutor] Could not get platform client: {exc}")
        adf = None
    fix_strategy: str = incident.get("fix_strategy") or "manual_intervention"
    incident_id: str = incident["id"]

    _append_log(
        incident_id,
        _log_entry(
            "FixExecutor", "started", f"Applying strategy: {fix_strategy}"
        ),
    )
    incident_store.update_incident(incident_id, status="FIXING")

    # In manual mode, always produce instructions regardless of strategy
    if settings.FIX_MODE == "manual":
        _produce_manual_instructions(incident, fix_strategy, _log_entry)
        return

    # Auto mode — branch on strategy
    if fix_strategy == "retry":
        _execute_retry(incident, adf, _log_entry)
    elif fix_strategy in ("schema_patch", "backfill", "credential_rotation", "manual_intervention"):
        # These require real-world human steps even in auto mode
        _produce_manual_instructions(incident, fix_strategy, _log_entry)
    else:
        _append_log(
            incident_id,
            _log_entry(
                "FixExecutor",
                "unknown_strategy",
                f"Unknown strategy '{fix_strategy}' — marking FIX_FAILED.",
            ),
        )
        incident_store.update_incident(incident_id, status="FIX_FAILED")


# ---------------------------------------------------------------------------
# Strategy implementations
# ---------------------------------------------------------------------------

def _execute_retry(incident: dict[str, Any], adf, _log_entry) -> None:
    """Trigger a new pipeline run and poll until completion or timeout."""
    incident_id = incident["id"]
    pipeline_name = incident["pipeline_name"]

    try:
        new_run_id = adf.trigger_pipeline(pipeline_name)
    except Exception as exc:
        _append_log(
            incident_id,
            _log_entry("FixExecutor", "trigger_failed", f"Could not trigger pipeline: {exc}"),
        )
        incident_store.update_incident(incident_id, status="FIX_FAILED")
        return

    _append_log(
        incident_id,
        _log_entry(
            "FixExecutor",
            "pipeline_triggered",
            f"New run started: {new_run_id}. Polling for completion (up to 10 min)...",
        ),
    )

    final_status = _poll_run(adf, new_run_id, timeout_seconds=600, poll_interval=30)

    if final_status == "Succeeded":
        _append_log(
            incident_id,
            _log_entry(
                "FixExecutor",
                "fix_succeeded",
                f"Pipeline retry succeeded. Run {new_run_id} completed successfully.",
            ),
        )
        incident_store.update_incident(incident_id, status="RESOLVED")
        try:
            import notifier
            notifier.notify_incident_resolved(incident_store.get_incident(incident_id))
        except Exception as exc:
            print(f"[FixExecutor] Resolved notification failed: {exc}")
    else:
        _append_log(
            incident_id,
            _log_entry(
                "FixExecutor",
                "fix_failed",
                f"Pipeline retry did not succeed. Run {new_run_id} final status: {final_status}.",
            ),
        )
        incident_store.update_incident(incident_id, status="FIX_FAILED")
        try:
            import notifier
            notifier.notify_fix_failed(incident_store.get_incident(incident_id))
        except Exception as exc:
            print(f"[FixExecutor] FIX_FAILED notification failed: {exc}")


def _produce_manual_instructions(
    incident: dict[str, Any], fix_strategy: str, _log_entry
) -> None:
    """Format fix_steps as a markdown instruction block and set AWAITING_MANUAL_FIX."""
    incident_id = incident["id"]
    steps: list[str] = incident.get("fix_steps") or []

    numbered_steps = "\n".join(f"{i + 1}. {step}" for i, step in enumerate(steps))
    fix_instructions = (
        f"## Manual Fix Instructions — `{fix_strategy}`\n\n"
        f"**Pipeline:** `{incident['pipeline_name']}`  \n"
        f"**Incident:** `{incident_id}`  \n"
        f"**Run ID:** `{incident.get('run_id', 'N/A')}`\n\n"
        + (
            "> **Note:** This fix strategy requires manual steps even in auto mode.\n\n"
            if settings.FIX_MODE == "auto"
            else ""
        )
        + f"### Steps\n\n{numbered_steps}\n\n"
        f"### After Applying\n\n"
        f"Click **'I've Applied the Fix'** in the monitor dashboard to close this incident."
    )

    _append_log(
        incident_id,
        _log_entry(
            "FixExecutor",
            "manual_instructions_prepared",
            f"Fix instructions formatted for strategy '{fix_strategy}'. "
            "Awaiting manual application by engineer.",
        ),
    )
    incident_store.update_incident(
        incident_id,
        status="AWAITING_MANUAL_FIX",
        fix_instructions=fix_instructions,
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _poll_run(
    adf, run_id: str, timeout_seconds: int = 600, poll_interval: int = 30
) -> str:
    """Poll a specific ADF run until it reaches a terminal state or times out."""
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            status = adf.get_run_status(run_id)
            print(f"[FixExecutor] Run {run_id}: {status}")
            if status in ("Succeeded", "Failed", "Cancelled"):
                return status
        except Exception as exc:
            print(f"[FixExecutor] Error polling run {run_id}: {exc}")
        time.sleep(poll_interval)
    return "Timeout"


def _append_log(incident_id: str, log_entry: dict) -> None:
    """Safely append a log entry to an incident without overwriting other fields."""
    try:
        current = incident_store.get_incident(incident_id)
        existing_log: list = current.get("agent_log") or []
        incident_store.update_incident(
            incident_id, agent_log=existing_log + [log_entry]
        )
    except Exception as exc:
        print(f"[FixExecutor] Could not append log to {incident_id}: {exc}")
