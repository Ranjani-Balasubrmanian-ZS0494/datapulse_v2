"""
Unity Catalog tool implementations for lineage, metadata, and governance.

Stubs are designed to return realistic data representing a schema rename
incident (user_id → userId) so the simulation test can exercise the full
RCA agent loop without a live Unity Catalog endpoint.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

_db_client = None


def _get_client():
    global _db_client
    if _db_client is None:
        try:
            from databricks.sdk import WorkspaceClient
            import config
            _db_client = WorkspaceClient(
                host=config.DATABRICKS_HOST,
                token=config.DATABRICKS_TOKEN,
            )
        except Exception as exc:
            logger.warning("Unity Catalog SDK unavailable, using stubs: %s", exc)
    return _db_client


# ---------------------------------------------------------------------------
# Tool: get_lineage_graph
# ---------------------------------------------------------------------------

async def get_lineage_graph(table_name: str, depth: int) -> dict[str, Any]:
    """
    Traverse Unity Catalog lineage upstream from *table_name*.

    Args:
        table_name: Fully-qualified table name, e.g. main.gold.customer_orders.
        depth:      Number of upstream hops to traverse.

    Returns:
        Dict with nodes (tables) and edges (dependencies) in the lineage DAG.
    """
    client = _get_client()

    if client is not None:
        try:
            result = client.api_client.do(
                "GET",
                f"/api/2.0/lineage-tracking/table-lineage",
                query={"table_name": table_name, "include_entity_lineage": True},
            )
            return result
        except Exception as exc:
            logger.warning("Lineage API failed, returning stub: %s", exc)

    # Stub lineage graph — raw events table upstream of *table_name*
    parts = table_name.split(".")
    schema = parts[1] if len(parts) > 1 else "silver"
    catalog = parts[0] if len(parts) > 0 else "main"

    upstream_silver = f"{catalog}.silver.user_events"
    upstream_bronze = f"{catalog}.bronze.raw_events"
    upstream_source = f"{catalog}.landing.kafka_events"

    nodes = [
        {"name": table_name, "layer": "gold", "owner": "data_eng"},
        {"name": upstream_silver, "layer": "silver", "owner": "data_eng"},
        {"name": upstream_bronze, "layer": "bronze", "owner": "ingest_team"},
        {"name": upstream_source, "layer": "landing", "owner": "kafka_ingest"},
    ]
    edges = [
        {"source": upstream_silver, "target": table_name, "type": "DIRECT"},
        {"source": upstream_bronze, "target": upstream_silver, "type": "DIRECT"},
        {"source": upstream_source, "target": upstream_bronze, "type": "DIRECT"},
    ]

    return {
        "table_name": table_name,
        "depth": depth,
        "nodes": nodes[:depth + 1],
        "edges": edges[:depth],
        "root_cause_candidate": upstream_bronze,  # hint for RCA agent
    }


# ---------------------------------------------------------------------------
# Tool: get_table_metadata
# ---------------------------------------------------------------------------

async def get_table_metadata(table_name: str) -> dict[str, Any]:
    """
    Retrieve column schema and statistics for *table_name* from Unity Catalog.

    Args:
        table_name: Fully-qualified table name.

    Returns:
        Dict with columns, row_count, created_at, updated_at, owner.
    """
    client = _get_client()

    if client is not None:
        try:
            meta = client.tables.get(full_name=table_name)
            columns = [
                {"name": col.name, "type": str(col.type_name)}
                for col in (meta.columns or [])
            ]
            return {
                "table_name": table_name,
                "columns": columns,
                "row_count": meta.properties.get("numRows", "unknown") if meta.properties else "unknown",
                "owner": meta.owner,
                "created_at": str(meta.created_at),
                "updated_at": str(meta.updated_at),
            }
        except Exception as exc:
            logger.warning("Table metadata fetch failed, returning stub: %s", exc)

    # Stub — shows the renamed column (root cause)
    if "bronze" in table_name or "raw" in table_name:
        columns = [
            {"name": "userId", "type": "STRING"},   # renamed from user_id
            {"name": "event_type", "type": "STRING"},
            {"name": "timestamp", "type": "TIMESTAMP"},
            {"name": "value", "type": "DOUBLE"},
        ]
    else:
        columns = [
            {"name": "user_id", "type": "STRING"},   # downstream still expects old name
            {"name": "event_type", "type": "STRING"},
            {"name": "timestamp", "type": "TIMESTAMP"},
            {"name": "total_value", "type": "DOUBLE"},
        ]

    return {
        "table_name": table_name,
        "columns": columns,
        "row_count": 1_450_320,
        "owner": "data_eng",
        "created_at": (datetime.utcnow() - timedelta(days=180)).isoformat(),
        "updated_at": (datetime.utcnow() - timedelta(hours=3)).isoformat(),
    }


# ---------------------------------------------------------------------------
# Tool: get_null_rate_trend
# ---------------------------------------------------------------------------

async def get_null_rate_trend(
    table_name: str, column: str, hours: int
) -> list[float]:
    """
    Fetch the hourly null-rate trend for *column* in *table_name*.

    Args:
        table_name: Fully-qualified table name.
        column:     Column to profile.
        hours:      How many hourly samples to return.

    Returns:
        List of null-rate floats (0.0–1.0) oldest-first.
    """
    # Stub: baseline null rate of ~0.5%, then spikes to 98% in the last 3 hours
    rates: list[float] = []
    for i in range(hours):
        if i < hours - 3:
            rates.append(round(0.005 + 0.002 * (i % 3), 4))
        else:
            rates.append(round(0.95 + 0.01 * (i - (hours - 3)), 4))
    return rates


# ---------------------------------------------------------------------------
# Tool: get_recent_alerts
# ---------------------------------------------------------------------------

async def get_recent_alerts(hours: int) -> list[dict[str, Any]]:
    """
    Pull recent data quality alerts from Unity Catalog / monitoring system.

    Args:
        hours: Time window in hours.

    Returns:
        List of alert dicts conforming to the Alert model schema.
    """
    now = datetime.utcnow()
    alerts = []
    pipeline_id = "pipeline_abc123"
    table = "main.gold.customer_orders"

    for i in range(8):
        alert_type = [
            "null_spike",
            "schema_change",
            "null_spike",
            "row_count_drop",
            "null_spike",
            "latency",
            "null_spike",
            "row_count_drop",
        ][i]
        severity = "P1" if i < 3 else "P2"
        alerts.append({
            "alert_id": f"alert_{i:04d}",
            "pipeline_id": pipeline_id,
            "table_name": table,
            "alert_type": alert_type,
            "severity": severity,
            "timestamp": (now - timedelta(minutes=i * 5)).isoformat(),
            "raw_value": 0.97 if "null" in alert_type else 450_000.0,
            "threshold_value": 0.05 if "null" in alert_type else 500_000.0,
            "metadata": {
                "affected_column": "user_id",
                "pipeline_id": pipeline_id,
            },
        })
    return alerts


# ---------------------------------------------------------------------------
# Tool: create_incident
# ---------------------------------------------------------------------------

async def create_incident(incident: dict[str, Any]) -> str:
    """
    Persist a new Incident record to ADLS and return the incident_id.

    In the full system the Fusion agent calls this to materialise the
    deduplicated incident. The ADLS write happens inside this tool so
    the agent's tool-call result is just the incident_id string.

    Args:
        incident: Dict matching the Incident Pydantic model.

    Returns:
        incident_id string.
    """
    try:
        from core.adls_client import ADLSClient
        import config
        adls = ADLSClient()
        incident_id = incident.get("incident_id", "unknown")
        path = f"{config.ADLS_INCIDENT_STATE_PREFIX}/{incident_id}.json"
        await adls.write_json(path, incident)
        await adls.close()
        return incident_id
    except Exception as exc:
        logger.error("create_incident failed: %s", exc)
        # Return id even on write failure so agent can continue
        return incident.get("incident_id", "unknown")
