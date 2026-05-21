"""
incident_service.py
--------------------
Spawns the agent healing chain in a background thread.

trigger_incident() is called from the ingest router (via BackgroundTasks)
and runs Agents 1 -> 2 -> 3 in sequence. Every agent is already wrapped
in try/except inside agents.py, so failures are logged but never propagate.
"""
import logging
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


def trigger_incident(payload: dict):
    """Entry point called from the ingest router background task."""
    from database import SessionLocal
    if SessionLocal is None:
        logger.warning("Database not initialised — cannot trigger incident")
        return

    db = SessionLocal()
    try:
        _run_chain(payload, db)
    except Exception as exc:
        logger.exception(f"Unhandled error in healing chain: {exc}")
    finally:
        db.close()


def _run_chain(payload: dict, db):
    from agents import agent_signal_fusion, agent_rca, agent_playbook, agent_pre_validation
    from datetime import datetime, timezone

    # V3 — Cross-pipeline correlation: check if 3+ pipelines have same error in last 10 min
    _check_cross_pipeline_correlation(payload, db)

    # Agent 1 — Signal Fusion (create or dedup incident)
    incident = agent_signal_fusion(payload, db)
    if incident is None:
        logger.error("Signal Fusion returned None — aborting chain")
        return

    # V3 — Quarantine bad rows if present in payload
    bad_rows = payload.get("bad_rows", [])
    if bad_rows:
        _create_quarantine_records(incident, bad_rows, payload, db)
        incident.affected_row_count = payload.get("affected_row_count", len(bad_rows))
        db.commit()

    # V3 — Agent 0: Pre-Validation Agent (only for data_quality incidents)
    validation_summary = payload.get("validation_summary")
    if validation_summary and payload.get("error_category") == "data_quality":
        incident = agent_pre_validation(incident, db, validation_summary)

    # Agent 2 — Root Cause Analysis
    incident = agent_rca(incident, db, payload)

    # Agent 3 — Playbook Selection (ends at AWAITING_HIL — hard stop)
    incident = agent_playbook(incident, db)

    logger.info(f"Agent chain complete for incident {incident.id} — status={incident.status}")


def _create_quarantine_records(incident, bad_rows: list, payload: dict, db):
    """Store each bad row as a Quarantine record and link IDs to the incident."""
    import json
    try:
        from models import Quarantine
        quarantine_ids = []
        for row_data in bad_rows:
            q = Quarantine(
                incident_id=incident.id,
                pipeline_name=incident.pipeline_name,
                row_index=row_data.get("row_index"),
                raw_value=json.dumps(row_data.get("raw_row", row_data)),
                issue_type=row_data.get("issue_type"),
                field_name=row_data.get("field_name"),
                suggested_fix=row_data.get("detail"),
                status="pending",
            )
            db.add(q)
            db.flush()
            quarantine_ids.append(q.id)

        incident.quarantine_ids = quarantine_ids
        db.commit()
        logger.info(f"Created {len(quarantine_ids)} quarantine records for incident {incident.id}")
    except Exception as exc:
        logger.warning(f"_create_quarantine_records failed (non-fatal): {exc}")


def _check_cross_pipeline_correlation(payload: dict, db):
    """
    Detect source-level issues: same error pattern across 3+ active incidents
    within the last 10 minutes. If found, set source_level_issue=True on all.
    """
    try:
        from datetime import timedelta
        from models import Incident
        error_msg   = (payload.get("error_message") or "")[:100]
        error_code  = payload.get("error_code")
        if not error_code and not error_msg:
            return

        cutoff = datetime.now(timezone.utc) - timedelta(minutes=10)
        similar = (
            db.query(Incident)
            .filter(
                Incident.created_at >= cutoff,
                Incident.status.in_(["DETECTING", "RCA_IN_PROGRESS", "PLAYBOOK_IN_PROGRESS", "AWAITING_HIL"]),
            )
            .all()
        )

        matching = [
            i for i in similar
            if error_code and i.error_code == error_code
            or (error_msg and i.error_message and error_msg[:50] in (i.error_message or ""))
        ]

        if len(matching) >= 2:
            correlated_ids = [i.id for i in matching]
            for inc in matching:
                inc.source_level_issue      = True
                inc.correlated_incident_ids = correlated_ids
            db.commit()
            logger.warning(
                f"Source-level issue detected: {len(matching)+1} pipelines share the same error pattern."
            )
    except Exception as exc:
        logger.warning(f"_check_cross_pipeline_correlation failed (non-fatal): {exc}")
