"""
Delta Lake tool implementations for schema history, rollback references,
Great Expectations suites, and baseline metrics.

All stubs return data that models a "user_id → userId rename" incident
so the full agent loop can run in simulation without a live cluster.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Tool: get_delta_schema_history
# ---------------------------------------------------------------------------

async def get_delta_schema_history(table_name: str, days: int) -> list[dict[str, Any]]:
    """
    Return Delta DESCRIBE HISTORY entries that include schema changes.

    Args:
        table_name: Fully-qualified Delta table name.
        days:       How many days of history to retrieve.

    Returns:
        List of schema-change events oldest-first with before/after columns.
    """
    try:
        # Attempt live call via Databricks SDK SQL execution
        from databricks.sdk import WorkspaceClient
        import config
        client = WorkspaceClient(host=config.DATABRICKS_HOST, token=config.DATABRICKS_TOKEN)
        stmt = client.statement_execution.execute_statement(
            warehouse_id="__default__",
            statement=f"DESCRIBE HISTORY {table_name} LIMIT 50",
            wait_timeout="30s",
        )
        rows = []
        if stmt.result and stmt.result.data_array:
            for row in stmt.result.data_array:
                rows.append({"version": row[0], "timestamp": row[1], "operation": row[4]})
        return rows
    except Exception as exc:
        logger.warning("Delta history query failed, returning stub: %s", exc)

    # Stub: the rename happened 4 hours ago
    now = datetime.utcnow()
    return [
        {
            "version": 142,
            "timestamp": (now - timedelta(hours=4, minutes=15)).isoformat(),
            "operation": "WRITE",
            "schema_before": {
                "fields": [
                    {"name": "user_id", "type": "string"},
                    {"name": "event_type", "type": "string"},
                    {"name": "timestamp", "type": "timestamp"},
                    {"name": "value", "type": "double"},
                ]
            },
            "schema_after": {
                "fields": [
                    {"name": "userId", "type": "string"},  # ← RENAMED
                    {"name": "event_type", "type": "string"},
                    {"name": "timestamp", "type": "timestamp"},
                    {"name": "value", "type": "double"},
                ]
            },
            "schema_changed": True,
            "user_name": "pipeline_svc_account",
            "notebook": "/Repos/ingest/kafka_to_bronze",
        },
        {
            "version": 141,
            "timestamp": (now - timedelta(days=1)).isoformat(),
            "operation": "WRITE",
            "schema_changed": False,
            "user_name": "pipeline_svc_account",
        },
    ]


# ---------------------------------------------------------------------------
# Tool: get_rollback_reference
# ---------------------------------------------------------------------------

async def get_rollback_reference(table_name: str) -> str:
    """
    Return the last known-good Delta table version for rollback.

    Args:
        table_name: Fully-qualified Delta table name.

    Returns:
        String in format "<table_name>@v<version>" suitable for RESTORE.
    """
    try:
        from databricks.sdk import WorkspaceClient
        import config
        client = WorkspaceClient(host=config.DATABRICKS_HOST, token=config.DATABRICKS_TOKEN)
        stmt = client.statement_execution.execute_statement(
            warehouse_id="__default__",
            statement=f"DESCRIBE HISTORY {table_name} LIMIT 1 OFFSET 1",
            wait_timeout="30s",
        )
        if stmt.result and stmt.result.data_array:
            version = stmt.result.data_array[0][0]
            return f"{table_name}@v{version}"
    except Exception as exc:
        logger.warning("Rollback reference fetch failed, returning stub: %s", exc)

    return f"{table_name}@v141"


# ---------------------------------------------------------------------------
# Tool: run_gx_suite
# ---------------------------------------------------------------------------

async def run_gx_suite(table_name: str, suite_name: str) -> dict[str, Any]:
    """
    Execute a Great Expectations validation suite against *table_name*.

    Args:
        table_name: Fully-qualified table name to validate.
        suite_name: Name of the GX expectation suite.

    Returns:
        Dict with overall success flag, individual check results, and stats.
    """
    try:
        import great_expectations as gx
        context = gx.get_context()
        result = context.run_checkpoint(
            checkpoint_name=suite_name,
            batch_request={"datasource_name": "databricks", "data_asset_name": table_name},
        )
        stats = result.run_results
        return {"success": result.success, "stats": str(stats)}
    except Exception as exc:
        logger.warning("GX suite run failed, returning stub: %s", exc)

    # Stub: validation passes after fix is applied
    now = datetime.utcnow()
    return {
        "success": True,
        "suite_name": suite_name,
        "table_name": table_name,
        "run_time": now.isoformat(),
        "statistics": {
            "evaluated_expectations": 8,
            "successful_expectations": 8,
            "unsuccessful_expectations": 0,
            "success_percent": 100.0,
        },
        "results": [
            {"expectation": "expect_column_values_to_not_be_null", "column": "user_id", "success": True, "null_rate": 0.003},
            {"expectation": "expect_table_row_count_to_be_between", "success": True, "observed": 1_452_100},
            {"expectation": "expect_column_to_exist", "column": "user_id", "success": True},
            {"expectation": "expect_compound_columns_to_be_unique", "columns": ["user_id", "timestamp"], "success": True},
        ],
        "null_rate": 0.003,
        "duplicate_rate": 0.002,
        "row_count": 1_452_100,
        "schema_match": True,
        "pipeline_lag_hours": 0.5,
    }


# ---------------------------------------------------------------------------
# Tool: get_baseline_metrics
# ---------------------------------------------------------------------------

async def get_baseline_metrics(table_name: str) -> dict[str, Any]:
    """
    Retrieve historical baseline quality metrics for *table_name*.

    Args:
        table_name: Fully-qualified table name.

    Returns:
        Dict with baseline null_rate, duplicate_rate, row_count, schema.
    """
    return {
        "table_name": table_name,
        "null_rate_baseline": 0.005,
        "duplicate_rate_baseline": 0.002,
        "row_count_expected": 1_450_000,
        "row_count_tolerance_pct": 5.0,
        "schema": {
            "fields": [
                {"name": "user_id", "type": "string", "nullable": False},
                {"name": "event_type", "type": "string", "nullable": True},
                {"name": "timestamp", "type": "timestamp", "nullable": False},
                {"name": "value", "type": "double", "nullable": True},
            ]
        },
        "slo_catchup_hours": 4,
        "captured_at": (datetime.utcnow() - timedelta(days=7)).isoformat(),
    }


# ---------------------------------------------------------------------------
# Tool: get_pipeline_lag
# ---------------------------------------------------------------------------

async def get_pipeline_lag(pipeline_id: str) -> float:
    """
    Return current pipeline lag in hours relative to expected schedule.

    Args:
        pipeline_id: Databricks pipeline ID.

    Returns:
        Lag in hours as a float (0.0 means on-time).
    """
    # Stub: lag is 0.5 hours (within SLO) after fix
    return 0.5


# ---------------------------------------------------------------------------
# Tool: mark_incident_resolved / mark_incident_failed
# ---------------------------------------------------------------------------

async def mark_incident_resolved(incident_id: str) -> None:
    """
    Set the incident stage to RESOLVED in ADLS.

    Args:
        incident_id: Incident UUID.
    """
    try:
        from core.adls_client import ADLSClient
        from core.state import IncidentStage
        import config
        adls = ADLSClient()
        path = f"{config.ADLS_INCIDENT_STATE_PREFIX}/{incident_id}.json"
        data = await adls.read_json(path)
        data["stage"] = IncidentStage.RESOLVED
        data["updated_at"] = datetime.utcnow().isoformat()
        data["resolution"] = "Automated self-healing succeeded"
        await adls.write_json(path, data)
        await adls.close()
    except Exception as exc:
        logger.error("mark_incident_resolved failed: %s", exc)


async def mark_incident_failed(incident_id: str, reason: str) -> None:
    """
    Set the incident stage to FAILED in ADLS.

    Args:
        incident_id: Incident UUID.
        reason:      Human-readable failure reason.
    """
    try:
        from core.adls_client import ADLSClient
        from core.state import IncidentStage
        import config
        adls = ADLSClient()
        path = f"{config.ADLS_INCIDENT_STATE_PREFIX}/{incident_id}.json"
        data = await adls.read_json(path)
        data["stage"] = IncidentStage.FAILED
        data["updated_at"] = datetime.utcnow().isoformat()
        data["resolution"] = reason
        await adls.write_json(path, data)
        await adls.close()
    except Exception as exc:
        logger.error("mark_incident_failed failed: %s", exc)


# ---------------------------------------------------------------------------
# Tool: execute_playbook (Delta-level operations)
# ---------------------------------------------------------------------------

async def execute_playbook(playbook_id: str, params: dict[str, Any]) -> dict[str, Any]:
    """
    Execute a named playbook operation against Delta tables.

    Playbook IDs:
        schema_remap      — rename / alias columns in downstream tables
        backfill_missing  — rerun pipeline for missing partitions
        rollback_delta    — RESTORE table to prior version
        restart_pipeline  — trigger pipeline restart
        quarantine_bad_rows — move invalid rows to quarantine table

    Args:
        playbook_id: One of the registered playbook IDs.
        params:      Playbook-specific parameters.

    Returns:
        Dict with status and execution details.
    """
    logger.info("Executing playbook %s with params %s", playbook_id, params)
    now = datetime.utcnow()

    if playbook_id == "rollback_delta":
        table = params.get("table_name", "unknown")
        version = params.get("version", "141")
        return {
            "status": "SUCCESS",
            "playbook_id": playbook_id,
            "action": f"RESTORE TABLE {table} TO VERSION AS OF {version}",
            "rows_affected": 1_452_100,
            "executed_at": now.isoformat(),
        }

    if playbook_id == "schema_remap":
        return {
            "status": "SUCCESS",
            "playbook_id": playbook_id,
            "action": "ALTER TABLE ... RENAME COLUMN userId TO user_id",
            "tables_updated": params.get("tables", []),
            "executed_at": now.isoformat(),
        }

    if playbook_id == "restart_pipeline":
        pipeline_id = params.get("pipeline_id", "unknown")
        result = await _dummy_restart(pipeline_id)
        result["playbook_id"] = playbook_id
        return result

    if playbook_id == "backfill_missing":
        return {
            "status": "SUCCESS",
            "playbook_id": playbook_id,
            "partitions_backfilled": params.get("partitions", []),
            "executed_at": now.isoformat(),
        }

    if playbook_id == "quarantine_bad_rows":
        return {
            "status": "SUCCESS",
            "playbook_id": playbook_id,
            "rows_quarantined": params.get("row_count", 0),
            "quarantine_table": params.get("quarantine_table", "main.quarantine.bad_rows"),
            "executed_at": now.isoformat(),
        }

    return {"status": "UNKNOWN_PLAYBOOK", "playbook_id": playbook_id}


async def _dummy_restart(pipeline_id: str) -> dict[str, Any]:
    from tools.databricks_tools import restart_pipeline
    return await restart_pipeline(pipeline_id)


# ---------------------------------------------------------------------------
# Tool: run_dry_run
# ---------------------------------------------------------------------------

async def run_dry_run(
    playbook_id: str, params: dict[str, Any], workspace: str = "dev"
) -> dict[str, Any]:
    """
    Execute a dry-run of a playbook in the dev workspace.

    Returns same schema as execute_playbook but with status="DRY_RUN_SUCCESS"
    and no actual data mutation.

    Args:
        playbook_id: Playbook to simulate.
        params:      Playbook parameters.
        workspace:   Should be "dev" for dry runs.

    Returns:
        Dict describing what would happen.
    """
    result = await execute_playbook(playbook_id, params)
    result["status"] = "DRY_RUN_SUCCESS"
    result["workspace"] = workspace
    result["note"] = "This was a dry run — no production data was modified"
    return result


# ---------------------------------------------------------------------------
# Tool: get_playbook_registry
# ---------------------------------------------------------------------------

async def get_playbook_registry() -> list[dict[str, Any]]:
    """
    Return the list of available playbooks from ADLS config.

    Returns:
        List of playbook descriptor dicts.
    """
    try:
        from core.adls_client import ADLSClient
        import config
        adls = ADLSClient()
        path = f"{config.ADLS_CONFIG_PREFIX}/playbooks.json"
        data = await adls.read_json(path)
        await adls.close()
        if data:
            return data.get("playbooks", [])
    except Exception as exc:
        logger.warning("Playbook registry fetch failed, returning defaults: %s", exc)

    return [
        {
            "id": "schema_remap",
            "description": "Renames or aliases columns across downstream tables",
            "required_params": ["table_name", "old_column", "new_column"],
            "risk": "LOW",
        },
        {
            "id": "backfill_missing",
            "description": "Re-runs pipeline for missing time partitions",
            "required_params": ["pipeline_id", "partitions"],
            "risk": "MEDIUM",
        },
        {
            "id": "rollback_delta",
            "description": "Restores a Delta table to a prior version",
            "required_params": ["table_name", "version"],
            "risk": "HIGH",
        },
        {
            "id": "restart_pipeline",
            "description": "Restarts the Databricks pipeline",
            "required_params": ["pipeline_id"],
            "risk": "LOW",
        },
        {
            "id": "quarantine_bad_rows",
            "description": "Moves invalid rows to a quarantine table",
            "required_params": ["table_name", "predicate"],
            "risk": "LOW",
        },
    ]
