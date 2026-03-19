"""
services/incident_service.py
-----------------------------
High-level service layer that creates an incident from a NormalizedEvent
and fires the healing agent pipeline in a background thread.

Usage:
    from services.incident_service import trigger_incident
    trigger_incident(event)
"""

from __future__ import annotations

import threading

from event_normalizer import NormalizedEvent


def trigger_incident(event: NormalizedEvent) -> None:
    """
    Fire-and-forget: spawn a background thread that runs the full
    manager_agent healing flow for the given event.
    """
    # Import here to avoid circular-import at module load
    from agents import manager_agent

    t = threading.Thread(
        target=manager_agent,
        args=(event,),
        daemon=True,
        name=f"heal-{event.platform}-{event.pipeline_name[:30]}",
    )
    t.start()
    print(
        f"[IncidentService] Healing thread started for "
        f"'{event.pipeline_name}' ({event.platform})"
    )
