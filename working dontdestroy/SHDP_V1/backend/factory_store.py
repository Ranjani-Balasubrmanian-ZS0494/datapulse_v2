"""
factory_store.py
----------------
SQL-backed store for registered ADF factories.

Follows the same raw-SQL pattern as incident_store.py.
Table is created automatically on first use.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import create_engine, text

from config import settings

# ---------------------------------------------------------------------------
# Engine (lazy, singleton — separate from incident engine)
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
        WHERE TABLE_NAME = 'registered_factories'
    )
    BEGIN
        CREATE TABLE registered_factories (
            id                NVARCHAR(36)   NOT NULL PRIMARY KEY,
            platform          NVARCHAR(50)   NOT NULL DEFAULT 'adf',
            subscription_id   NVARCHAR(255)  NOT NULL,
            resource_group    NVARCHAR(255)  NOT NULL,
            factory_name      NVARCHAR(255)  NOT NULL,
            created_at        NVARCHAR(50)   NOT NULL
        );
        CREATE INDEX ix_rf_factory_name ON registered_factories (factory_name);
        CREATE INDEX ix_rf_platform     ON registered_factories (platform);
    END
    """
    with _engine.connect() as con:
        con.execute(text(ddl))
        con.commit()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _row_to_dict(row) -> dict[str, Any]:
    return dict(row._mapping)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def register_factory(platform: str, subscription_id: str, resource_group: str, factory_name: str) -> dict[str, Any]:
    """Insert a new factory registration. Returns the created record."""
    factory_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()

    sql = text("""
        INSERT INTO registered_factories (id, platform, subscription_id, resource_group, factory_name, created_at)
        VALUES (:id, :platform, :subscription_id, :resource_group, :factory_name, :created_at)
    """)

    with _get_engine().connect() as con:
        con.execute(sql, {
            "id": factory_id,
            "platform": platform,
            "subscription_id": subscription_id,
            "resource_group": resource_group,
            "factory_name": factory_name,
            "created_at": now,
        })
        con.commit()

    return {
        "id": factory_id,
        "platform": platform,
        "subscription_id": subscription_id,
        "resource_group": resource_group,
        "factory_name": factory_name,
        "created_at": now,
    }


def list_factories(platform: str | None = None) -> list[dict[str, Any]]:
    """Return all registered factories, optionally filtered by platform."""
    if platform:
        sql = text("SELECT * FROM registered_factories WHERE platform = :platform ORDER BY created_at DESC")
        params = {"platform": platform}
    else:
        sql = text("SELECT * FROM registered_factories ORDER BY created_at DESC")
        params = {}

    try:
        with _get_engine().connect() as con:
            rows = con.execute(sql, params).fetchall()
        return [_row_to_dict(r) for r in rows]
    except BaseException as exc:
        print(f"[factory_store] DB unavailable: {type(exc).__name__}")
        return []


def find_factory_by_name(factory_name: str, platform: str = "adf") -> dict[str, Any] | None:
    """Look up a factory by name. Returns None if not registered."""
    sql = text("""
        SELECT * FROM registered_factories
        WHERE factory_name = :factory_name AND platform = :platform
    """)
    with _get_engine().connect() as con:
        row = con.execute(sql, {"factory_name": factory_name, "platform": platform}).fetchone()
    return _row_to_dict(row) if row else None


def delete_factory(factory_id: str) -> bool:
    """Delete a factory registration by id. Returns True if deleted."""
    sql = text("DELETE FROM registered_factories WHERE id = :id")
    with _get_engine().connect() as con:
        result = con.execute(sql, {"id": factory_id})
        con.commit()
    return result.rowcount > 0
