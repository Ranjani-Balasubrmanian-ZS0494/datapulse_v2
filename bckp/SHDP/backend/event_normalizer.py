"""
event_normalizer.py
-------------------
Converts raw platform webhook payloads into a NormalizedEvent Pydantic model.

NormalizedEvent is field-compatible with the existing PipelineFailureEvent
dataclass (same attribute names), so incident_store.create_incident() works
without any changes.

Usage:
    from event_normalizer import normalize
    event = normalize("airflow", raw_payload_dict)
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Normalised event schema
# ---------------------------------------------------------------------------

class NormalizedEvent(BaseModel):
    """
    Common pipeline failure event.  All adapters produce this shape.
    Field names match PipelineFailureEvent so incident_store is unchanged.
    """
    pipeline_name: str
    platform: str
    run_id: str
    error_message: str = ""
    failed_activity: str | None = None
    error_code: str | None = None
    factory_name: str | None = None   # ADF: factory that raised the event
    timestamp: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    raw_payload: dict = Field(default_factory=dict)
    source_schema: str = "webhook"   # traceability: which normaliser was used


# ---------------------------------------------------------------------------
# Per-platform normaliser functions
# ---------------------------------------------------------------------------

def _extract_factory_name(resource_id: str) -> str | None:
    """Extract factory name from an Azure resource ID path."""
    parts = resource_id.lower().split("/")
    try:
        idx = parts.index("factories")
        return resource_id.split("/")[idx + 1]  # preserve original casing
    except (ValueError, IndexError):
        return None


def _normalize_adf(payload: dict[str, Any]) -> NormalizedEvent:
    """
    Handles both Azure Monitor Alert schema and Azure Event Grid schema.
    Falls back gracefully to extracting top-level fields.
    """
    # Azure Monitor Alert schema
    if "data" in payload and "context" in payload.get("data", {}):
        ctx = payload["data"]["context"]
        props = payload["data"].get("properties", {})
        # resourceId pattern: .../factories/<factoryName>/...
        resource_id = ctx.get("resourceId", "")
        factory_name = _extract_factory_name(resource_id) or props.get("factoryName")
        return NormalizedEvent(
            pipeline_name=props.get("pipelineName") or ctx.get("resourceName", "unknown"),
            platform="adf",
            run_id=props.get("runId", ""),
            error_message=props.get("ErrorMessage") or props.get("errorMessage", ""),
            failed_activity=props.get("failedActivityName") or props.get("activityName"),
            error_code=props.get("ErrorCode") or props.get("errorCode"),
            factory_name=factory_name,
            timestamp=ctx.get("timestamp", datetime.now(timezone.utc).isoformat()),
            raw_payload=payload,
            source_schema="adf_monitor_alert",
        )

    # Azure Event Grid schema
    if payload.get("eventType") == "Microsoft.DataFactory.PipelineRunFailed":
        detail = payload.get("data", {})
        resource_id = payload.get("subject", "")
        factory_name = _extract_factory_name(resource_id) or detail.get("factoryName")
        return NormalizedEvent(
            pipeline_name=detail.get("pipelineName", "unknown"),
            platform="adf",
            run_id=detail.get("runId", ""),
            error_message=detail.get("message", ""),
            failed_activity=detail.get("failedActivityName"),
            error_code=detail.get("errorCode"),
            factory_name=factory_name,
            timestamp=payload.get("eventTime", datetime.now(timezone.utc).isoformat()),
            raw_payload=payload,
            source_schema="adf_event_grid",
        )

    # Generic fallback for direct API posts
    return NormalizedEvent(
        pipeline_name=payload.get("pipelineName") or payload.get("pipeline_name", "unknown"),
        platform="adf",
        run_id=payload.get("runId") or payload.get("run_id", ""),
        error_message=payload.get("errorMessage") or payload.get("error_message", ""),
        failed_activity=payload.get("failedActivity") or payload.get("failed_activity"),
        error_code=payload.get("errorCode") or payload.get("error_code"),
        factory_name=payload.get("factoryName") or payload.get("factory_name"),
        raw_payload=payload,
        source_schema="adf_generic",
    )


def _normalize_airflow(payload: dict[str, Any]) -> NormalizedEvent:
    """
    Handles Airflow callback / webhook payloads.
    Typical shape from on_failure_callback or Airflow Notifier plugins.
    """
    dag_id = payload.get("dag_id") or payload.get("dag", {}).get("dag_id", "unknown")
    run_id = payload.get("run_id") or payload.get("dag_run_id", "")
    task_id = payload.get("task_id") or payload.get("failed_task")
    exception = payload.get("exception") or payload.get("error_message", "")

    # Compose run_id in the format AirflowClient.get_run_logs() expects
    composite_run_id = f"{dag_id}::{run_id}" if "::" not in run_id else run_id

    return NormalizedEvent(
        pipeline_name=dag_id,
        platform="airflow",
        run_id=composite_run_id,
        error_message=str(exception)[:2000],
        failed_activity=task_id,
        error_code=payload.get("error_code"),
        timestamp=payload.get("execution_date") or payload.get("timestamp",
                  datetime.now(timezone.utc).isoformat()),
        raw_payload=payload,
        source_schema="airflow_callback",
    )


def _normalize_databricks(payload: dict[str, Any]) -> NormalizedEvent:
    """
    Handles Databricks webhook / notification payloads.
    Compatible with the Databricks Notifications webhook format.
    """
    job_name = (
        payload.get("job_name")
        or payload.get("pipeline_name")
        or str(payload.get("job_id", "unknown"))
    )
    run_id = str(payload.get("run_id") or payload.get("runId", ""))
    error = (
        payload.get("error_message")
        or payload.get("message")
        or payload.get("state", {}).get("state_message", "")
    )

    return NormalizedEvent(
        pipeline_name=job_name,
        platform="databricks",
        run_id=run_id,
        error_message=str(error)[:2000],
        failed_activity=payload.get("task_key") or payload.get("failed_task"),
        error_code=payload.get("error_code"),
        timestamp=payload.get("timestamp", datetime.now(timezone.utc).isoformat()),
        raw_payload=payload,
        source_schema="databricks_webhook",
    )


def _normalize_synapse(payload: dict[str, Any]) -> NormalizedEvent:
    """
    Handles Azure Synapse Analytics alert / webhook payloads.
    Schema is similar to ADF but uses workspaceName instead of factoryName.
    """
    data = payload.get("data", payload)
    props = data.get("properties", data)
    return NormalizedEvent(
        pipeline_name=props.get("pipelineName") or data.get("pipelineName", "unknown"),
        platform="synapse",
        run_id=props.get("runId") or data.get("runId", ""),
        error_message=props.get("errorMessage") or props.get("message", ""),
        failed_activity=props.get("failedActivityName") or props.get("activityName"),
        error_code=props.get("errorCode"),
        timestamp=payload.get("eventTime") or data.get("timestamp",
                  datetime.now(timezone.utc).isoformat()),
        raw_payload=payload,
        source_schema="synapse_webhook",
    )


def _normalize_generic(payload: dict[str, Any]) -> NormalizedEvent:
    """
    Best-effort normalisation for any unknown platform.
    Attempts to extract common field name patterns.
    """
    pipeline_name = (
        payload.get("pipeline_name")
        or payload.get("pipelineName")
        or payload.get("dag_id")
        or payload.get("job_name")
        or "unknown"
    )
    run_id = (
        str(payload.get("run_id") or payload.get("runId") or
            payload.get("dag_run_id") or payload.get("execution_id") or "")
    )
    error = (
        payload.get("error_message")
        or payload.get("errorMessage")
        or payload.get("message")
        or payload.get("exception")
        or ""
    )
    return NormalizedEvent(
        pipeline_name=pipeline_name,
        platform=payload.get("platform", "generic"),
        run_id=run_id,
        error_message=str(error)[:2000],
        failed_activity=payload.get("failed_activity") or payload.get("failedActivity"),
        error_code=payload.get("error_code") or payload.get("errorCode"),
        timestamp=payload.get("timestamp", datetime.now(timezone.utc).isoformat()),
        raw_payload=payload,
        source_schema="generic",
    )


# ---------------------------------------------------------------------------
# Normaliser registry
# ---------------------------------------------------------------------------

_NORMALIZERS: dict[str, Callable[[dict], NormalizedEvent]] = {
    "adf":        _normalize_adf,
    "synapse":    _normalize_synapse,
    "airflow":    _normalize_airflow,
    "databricks": _normalize_databricks,
    "generic":    _normalize_generic,
}


def normalize(platform: str, payload: dict[str, Any]) -> NormalizedEvent:
    """
    Convert a raw webhook payload to a NormalizedEvent.
    Falls back to the generic normaliser for unrecognised platforms.
    """
    normaliser = _NORMALIZERS.get(platform, _normalize_generic)
    event = normaliser(payload)
    # Ensure platform field always reflects the route parameter
    if event.platform == "generic" and platform != "generic":
        event = event.model_copy(update={"platform": platform})
    return event


def register_normalizer(platform: str, fn: Callable[[dict], NormalizedEvent]) -> None:
    """Register a custom normaliser for a new platform at runtime."""
    _NORMALIZERS[platform] = fn
