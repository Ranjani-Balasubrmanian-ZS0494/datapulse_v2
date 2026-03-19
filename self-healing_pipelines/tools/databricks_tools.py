"""
Databricks tool implementations for agent use.

Each function is an async callable registered in an agent's tool_registry.
Stubs return realistic mock data so the full agentic loop can be exercised
without a live Databricks workspace. Replace stub bodies with real SDK calls
once environment credentials are available.
"""

from __future__ import annotations

import logging
import random
from datetime import datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Shared Databricks SDK client (lazy init)
# ---------------------------------------------------------------------------

_db_client = None


def _get_databricks_client():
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
            logger.warning("Databricks SDK not available, using stubs: %s", exc)
            _db_client = None
    return _db_client


# ---------------------------------------------------------------------------
# Tool: get_pipeline_run_history
# ---------------------------------------------------------------------------

async def get_pipeline_run_history(pipeline_id: str, hours: int) -> list[dict[str, Any]]:
    """
    Retrieve recent pipeline run history from Databricks.

    Args:
        pipeline_id: Databricks pipeline / job ID.
        hours:       How many hours of history to fetch.

    Returns:
        List of run records with status, start_time, end_time, error_message.
    """
    client = _get_databricks_client()

    if client is not None:
        try:
            from databricks.sdk.service.pipelines import ListUpdatesResponse
            updates = client.pipelines.list_updates(pipeline_id=pipeline_id, max_results=20)
            runs = []
            cutoff = datetime.utcnow() - timedelta(hours=hours)
            for update in (updates.updates or []):
                start = datetime.utcfromtimestamp(update.creation_time / 1000) if update.creation_time else datetime.utcnow()
                if start < cutoff:
                    continue
                runs.append({
                    "run_id": update.update_id,
                    "status": str(update.state),
                    "start_time": start.isoformat(),
                    "end_time": None,
                    "error_message": getattr(update, "cause", None),
                })
            return runs
        except Exception as exc:
            logger.warning("Live Databricks call failed, returning stub: %s", exc)

    # Stub: simulate a failed run followed by earlier successes
    now = datetime.utcnow()
    runs = []
    for i in range(6):
        start = now - timedelta(hours=i * (hours / 6))
        status = "FAILED" if i == 0 else "SUCCEEDED"
        runs.append({
            "run_id": f"run_{pipeline_id}_{i}",
            "status": status,
            "start_time": start.isoformat(),
            "end_time": (start + timedelta(minutes=15)).isoformat(),
            "error_message": "NullPointerException: column 'user_id' not found" if i == 0 else None,
        })
    return runs


# ---------------------------------------------------------------------------
# Tool: restart_pipeline
# ---------------------------------------------------------------------------

async def restart_pipeline(pipeline_id: str, workspace: str = "prod") -> dict[str, Any]:
    """
    Trigger a pipeline restart in the specified workspace.

    Args:
        pipeline_id: Databricks pipeline ID.
        workspace:   "prod" or "dev".

    Returns:
        Dict with run_id and status.
    """
    client = _get_databricks_client()

    if client is not None and workspace == "prod":
        try:
            response = client.pipelines.start_update(pipeline_id=pipeline_id)
            return {
                "run_id": response.update_id,
                "status": "STARTED",
                "pipeline_id": pipeline_id,
                "workspace": workspace,
            }
        except Exception as exc:
            logger.warning("Live restart failed, returning stub: %s", exc)

    # Stub
    return {
        "run_id": f"run_{pipeline_id}_new",
        "status": "STARTED",
        "pipeline_id": pipeline_id,
        "workspace": workspace,
        "started_at": datetime.utcnow().isoformat(),
    }


# ---------------------------------------------------------------------------
# Tool: run_notebook
# ---------------------------------------------------------------------------

async def run_notebook(
    notebook_path: str,
    cluster_id: str,
    params: dict[str, Any],
    workspace: str = "prod",
) -> dict[str, Any]:
    """
    Execute a Databricks notebook and wait for completion.

    Args:
        notebook_path: Absolute path in the workspace, e.g. /Repos/fixes/fix.py.
        cluster_id:    Target cluster ID.
        params:        Key/value notebook parameters.
        workspace:     "prod" or "dev".

    Returns:
        Dict with run_id, status, output.
    """
    client = _get_databricks_client()

    if client is not None:
        try:
            from databricks.sdk.service.jobs import NotebookTask, RunNow
            run = client.jobs.submit(
                tasks=[{
                    "task_key": "self_healing",
                    "notebook_task": {
                        "notebook_path": notebook_path,
                        "base_parameters": params,
                    },
                    "existing_cluster_id": cluster_id,
                }]
            )
            return {
                "run_id": str(run.run_id),
                "status": "SUBMITTED",
                "notebook_path": notebook_path,
            }
        except Exception as exc:
            logger.warning("Notebook run failed, returning stub: %s", exc)

    # Stub
    return {
        "run_id": f"nb_{notebook_path.replace('/', '_')}",
        "status": "SUCCEEDED",
        "output": "Notebook completed successfully",
        "duration_seconds": 45,
    }


# ---------------------------------------------------------------------------
# Tool: get_pipeline_metadata
# ---------------------------------------------------------------------------

async def get_pipeline_metadata(pipeline_id: str) -> dict[str, Any]:
    """
    Retrieve pipeline configuration and target table metadata.

    Args:
        pipeline_id: Databricks pipeline ID.

    Returns:
        Dict with pipeline name, target tables, cluster config, schedule.
    """
    client = _get_databricks_client()

    if client is not None:
        try:
            pipeline = client.pipelines.get(pipeline_id=pipeline_id)
            return {
                "pipeline_id": pipeline_id,
                "name": pipeline.name,
                "state": str(pipeline.state),
                "target": pipeline.target,
                "catalog": pipeline.catalog,
            }
        except Exception as exc:
            logger.warning("Pipeline metadata fetch failed, returning stub: %s", exc)

    # Stub
    return {
        "pipeline_id": pipeline_id,
        "name": f"pipeline_{pipeline_id}",
        "state": "IDLE",
        "target": "gold",
        "catalog": "main",
        "tables": [
            "main.gold.customer_orders",
            "main.gold.daily_revenue",
        ],
        "schedule": "0 * * * *",
        "cluster_id": "abc-123-cluster",
    }
