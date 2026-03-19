"""
incident_store.py
-----------------
SQL-backed incident store.  Uses SQLAlchemy (mssql+pyodbc dialect) against
INCIDENTS_DB_CONN.  The incidents table is created automatically on first use.

Incident lifecycle:
  DETECTING -> RCA_IN_PROGRESS -> PLAYBOOK_IN_PROGRESS -> AWAITING_HIL
  -> FIXING -> RESOLVED | FIX_FAILED | REJECTED
  (or AWAITING_MANUAL_FIX if FIX_MODE=manual)
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import create_engine, text

from config import settings

# ---------------------------------------------------------------------------
# Engine (lazy, singleton)
# ---------------------------------------------------------------------------

_engine = None


def _get_engine():
    global _engine
    if _engine is None:
        _engine = create_engine(
            settings.INCIDENTS_DB_CONN,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=10,
        )
        _ensure_table()
    return _engine


def _ensure_table() -> None:
    ddl = """
    IF NOT EXISTS (
        SELECT 1 FROM INFORMATION_SCHEMA.TABLES
        WHERE TABLE_NAME = 'pipeline_monitor_incidents'
    )
    BEGIN
        CREATE TABLE pipeline_monitor_incidents (
            id                  NVARCHAR(36)   NOT NULL PRIMARY KEY,
            platform            NVARCHAR(50),
            pipeline_name       NVARCHAR(255),
            run_id              NVARCHAR(255),
            status              NVARCHAR(50),
            priority            NVARCHAR(10),
            error_message       NVARCHAR(MAX),
            error_code          NVARCHAR(100),
            failed_activity     NVARCHAR(255),
            rca_hypothesis      NVARCHAR(MAX),
            rca_confidence      FLOAT,
            rca_evidence        NVARCHAR(MAX),
            rca_error_category  NVARCHAR(100),
            fix_strategy        NVARCHAR(100),
            fix_steps           NVARCHAR(MAX),
            fix_mode            NVARCHAR(50),
            fix_instructions    NVARCHAR(MAX),
            engineer_email      NVARCHAR(255),
            decision            NVARCHAR(50),
            decided_at          NVARCHAR(50),
            agent_log           NVARCHAR(MAX),
            factory_name        NVARCHAR(255),
            created_at          NVARCHAR(50),
            updated_at          NVARCHAR(50)
        );
        CREATE INDEX ix_pmi_pipeline ON pipeline_monitor_incidents (pipeline_name);
        CREATE INDEX ix_pmi_status   ON pipeline_monitor_incidents (status);
        CREATE INDEX ix_pmi_created  ON pipeline_monitor_incidents (created_at DESC);
    END
    """
    migration = """
    IF NOT EXISTS (
        SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_NAME = 'pipeline_monitor_incidents' AND COLUMN_NAME = 'platform'
    )
    BEGIN
        ALTER TABLE pipeline_monitor_incidents ADD platform NVARCHAR(50);
    END

    IF NOT EXISTS (
        SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_NAME = 'pipeline_monitor_incidents' AND COLUMN_NAME = 'factory_name'
    )
    BEGIN
        ALTER TABLE pipeline_monitor_incidents ADD factory_name NVARCHAR(255);
    END
    """
    with _engine.connect() as con:
        con.execute(text(ddl))
        con.execute(text(migration))
        con.commit()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _serialize(value: Any) -> str | None:
    """Serialize a Python value to JSON string for storage."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value)


def _row_to_dict(row) -> dict[str, Any]:
    d = dict(row._mapping)
    for field_name in ("agent_log", "fix_steps", "rca_evidence"):
        raw = d.get(field_name)
        if raw and isinstance(raw, str):
            try:
                d[field_name] = json.loads(raw)
            except (json.JSONDecodeError, ValueError):
                pass
    return d


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def create_incident(event) -> dict[str, Any]:
    """
    Create a new incident from a PipelineFailureEvent.
    Returns the new incident dict.
    """
    incident_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()

    incident: dict[str, Any] = {
        "id": incident_id,
        "platform": getattr(event, "platform", "unknown"),
        "pipeline_name": event.pipeline_name,
        "run_id": event.run_id,
        "status": "DETECTING",
        "priority": None,
        "error_message": event.error_message,
        "error_code": event.error_code,
        "failed_activity": event.failed_activity,
        "rca_hypothesis": None,
        "rca_confidence": None,
        "rca_evidence": None,
        "rca_error_category": None,
        "fix_strategy": None,
        "fix_steps": None,
        "fix_mode": settings.FIX_MODE,
        "fix_instructions": None,
        "engineer_email": None,
        "decision": None,
        "decided_at": None,
        "agent_log": [],
        "factory_name": getattr(event, "factory_name", None),
        "created_at": now,
        "updated_at": now,
    }

    with _get_engine().connect() as con:
        con.execute(
            text(
                """
                INSERT INTO pipeline_monitor_incidents (
                    id, platform, pipeline_name, run_id, status, priority,
                    error_message, error_code, failed_activity,
                    rca_hypothesis, rca_confidence, rca_evidence, rca_error_category,
                    fix_strategy, fix_steps, fix_mode, fix_instructions,
                    engineer_email, decision, decided_at,
                    agent_log, factory_name, created_at, updated_at
                ) VALUES (
                    :id, :platform, :pipeline_name, :run_id, :status, :priority,
                    :error_message, :error_code, :failed_activity,
                    :rca_hypothesis, :rca_confidence, :rca_evidence, :rca_error_category,
                    :fix_strategy, :fix_steps, :fix_mode, :fix_instructions,
                    :engineer_email, :decision, :decided_at,
                    :agent_log, :factory_name, :created_at, :updated_at
                )
                """
            ),
            {
                **incident,
                "agent_log": json.dumps(incident["agent_log"]),
                "fix_steps": None,
                "rca_evidence": None,
            },
        )
        con.commit()

    return incident


def update_incident(incident_id: str, **fields) -> dict[str, Any]:
    """
    Merge `fields` into the existing incident and persist.
    Returns the fully updated incident dict.
    """
    incident = get_incident(incident_id)
    incident.update(fields)
    incident["updated_at"] = datetime.now(timezone.utc).isoformat()

    with _get_engine().connect() as con:
        con.execute(
            text(
                """
                UPDATE pipeline_monitor_incidents SET
                    platform           = :platform,
                    status             = :status,
                    priority           = :priority,
                    error_message      = :error_message,
                    error_code         = :error_code,
                    failed_activity    = :failed_activity,
                    rca_hypothesis     = :rca_hypothesis,
                    rca_confidence     = :rca_confidence,
                    rca_evidence       = :rca_evidence,
                    rca_error_category = :rca_error_category,
                    fix_strategy       = :fix_strategy,
                    fix_steps          = :fix_steps,
                    fix_mode           = :fix_mode,
                    fix_instructions   = :fix_instructions,
                    engineer_email     = :engineer_email,
                    decision           = :decision,
                    decided_at         = :decided_at,
                    agent_log          = :agent_log,
                    updated_at         = :updated_at
                WHERE id = :id
                """
            ),
            {
                "id": incident_id,
                "platform": incident.get("platform"),
                "status": incident.get("status"),
                "priority": incident.get("priority"),
                "error_message": incident.get("error_message"),
                "error_code": incident.get("error_code"),
                "failed_activity": incident.get("failed_activity"),
                "rca_hypothesis": incident.get("rca_hypothesis"),
                "rca_confidence": incident.get("rca_confidence"),
                "rca_evidence": _serialize(incident.get("rca_evidence")),
                "rca_error_category": incident.get("rca_error_category"),
                "fix_strategy": incident.get("fix_strategy"),
                "fix_steps": _serialize(incident.get("fix_steps")),
                "fix_mode": incident.get("fix_mode"),
                "fix_instructions": incident.get("fix_instructions"),
                "engineer_email": incident.get("engineer_email"),
                "decision": incident.get("decision"),
                "decided_at": incident.get("decided_at"),
                "agent_log": _serialize(incident.get("agent_log", [])),
                "updated_at": incident["updated_at"],
            },
        )
        con.commit()

    return incident


def get_incident(incident_id: str) -> dict[str, Any]:
    """Return a single incident by ID. Raises KeyError if not found."""
    with _get_engine().connect() as con:
        row = con.execute(
            text("SELECT * FROM pipeline_monitor_incidents WHERE id = :id"),
            {"id": incident_id},
        ).fetchone()
    if row is None:
        raise KeyError(f"Incident '{incident_id}' not found")
    return _row_to_dict(row)


def list_incidents(
    pipeline_name: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """
    Return all incidents ordered newest-first.
    Optionally filter by pipeline_name and/or status.
    """
    query = "SELECT * FROM pipeline_monitor_incidents WHERE 1=1"
    params: dict[str, Any] = {}

    if pipeline_name:
        query += " AND pipeline_name = :pipeline_name"
        params["pipeline_name"] = pipeline_name
    if status:
        query += " AND status = :status"
        params["status"] = status

    query += " ORDER BY created_at DESC"

    try:
        with _get_engine().connect() as con:
            rows = con.execute(text(query), params).fetchall()
        return [_row_to_dict(r) for r in rows]
    except BaseException as exc:
        print(f"[incident_store] DB unavailable: {type(exc).__name__}")
        return []
