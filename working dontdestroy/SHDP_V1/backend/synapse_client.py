"""
synapse_client.py
-----------------
PipelineClient implementation for Azure Synapse Analytics.
Uses azure-synapse-artifacts SDK.

Requires config:
  SYNAPSE_WORKSPACE_NAME  — e.g. "my-workspace"
  AZURE_CLIENT_ID / AZURE_CLIENT_SECRET / AZURE_TENANT_ID  — shared service principal
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from azure.identity import ClientSecretCredential
from azure.synapse.artifacts import ArtifactsClient

from config import settings
from pipeline_client import PipelineClient


class SynapseClient(PipelineClient):
    """Authenticated Azure Synapse Analytics pipeline client."""

    def __init__(self) -> None:
        credential = ClientSecretCredential(
            tenant_id=settings.AZURE_TENANT_ID,
            client_id=settings.AZURE_CLIENT_ID,
            client_secret=settings.AZURE_CLIENT_SECRET,
        )
        endpoint = (
            settings.SYNAPSE_ENDPOINT
            or f"https://{settings.SYNAPSE_WORKSPACE_NAME}.dev.azuresynapse.net"
        )
        self._client = ArtifactsClient(credential=credential, endpoint=endpoint)
        self._workspace = settings.SYNAPSE_WORKSPACE_NAME

    @property
    def platform(self) -> str:
        return "synapse"

    # ------------------------------------------------------------------
    # Pipeline discovery
    # ------------------------------------------------------------------

    def list_pipelines(self) -> list[dict[str, Any]]:
        """Return all Synapse pipelines as {name, id} dicts."""
        result = []
        for p in self._client.pipeline.get_pipelines_by_workspace():
            result.append({
                "name": p.name,
                "id": getattr(p, "id", None),
            })
        return result

    # ------------------------------------------------------------------
    # Run queries
    # ------------------------------------------------------------------

    def get_recent_runs(self, pipeline_name: str, hours: int = 2) -> list[dict[str, Any]]:
        """
        Return recent pipeline runs.
        Synapse uses pipeline_run_client.query_pipeline_runs_by_workspace().
        """
        from azure.synapse.artifacts.models import RunFilterParameters

        now = datetime.now(timezone.utc)
        filter_params = RunFilterParameters(
            last_updated_after=now - timedelta(hours=hours),
            last_updated_before=now,
            filters=[
                {
                    "operand": "PipelineName",
                    "operator": "Equals",
                    "values": [pipeline_name],
                }
            ],
        )
        try:
            response = self._client.pipeline_run.query_pipeline_runs_by_workspace(filter_params)
            runs = response.value or []
        except Exception as exc:
            print(f"[SynapseClient] Could not query runs for '{pipeline_name}': {exc}")
            return []

        results = []
        for run in runs:
            duration_s = run.duration_in_ms / 1000 if getattr(run, "duration_in_ms", None) else None
            results.append({
                "run_id": run.run_id,
                "status": run.status,
                "start_time": run.run_start.isoformat() if getattr(run, "run_start", None) else None,
                "end_time": run.run_end.isoformat() if getattr(run, "run_end", None) else None,
                "duration": duration_s,
                "pipeline_name": run.pipeline_name,
            })
        return results

    # ------------------------------------------------------------------
    # Activity-level logs
    # ------------------------------------------------------------------

    def get_run_logs(self, run_id: str) -> list[dict[str, Any]]:
        """Return activity-level details for a Synapse pipeline run."""
        from azure.synapse.artifacts.models import RunFilterParameters

        now = datetime.now(timezone.utc)
        filter_params = RunFilterParameters(
            last_updated_after=now - timedelta(hours=48),
            last_updated_before=now,
        )
        try:
            response = self._client.pipeline_run.query_activity_runs(
                run_id, filter_params
            )
            activities = response.value or []
        except Exception as exc:
            print(f"[SynapseClient] Could not fetch activity logs for run {run_id}: {exc}")
            return []

        results = []
        for act in activities:
            error = getattr(act, "error", None) or {}
            if isinstance(error, dict):
                err_msg = error.get("message")
                err_code = error.get("errorCode")
            else:
                err_msg = str(error)
                err_code = None

            results.append({
                "activity_name": act.activity_name,
                "error_message": err_msg,
                "error_code": err_code,
                "input": getattr(act, "input", None),
                "output": getattr(act, "output", None),
                "status": act.status,
                "start_time": act.activity_run_start.isoformat() if getattr(act, "activity_run_start", None) else None,
                "end_time": act.activity_run_end.isoformat() if getattr(act, "activity_run_end", None) else None,
            })
        return results

    # ------------------------------------------------------------------
    # Pipeline definition
    # ------------------------------------------------------------------

    def get_pipeline_definition(self, pipeline_name: str) -> dict[str, Any]:
        """Return the Synapse pipeline definition as a plain dict."""
        pipeline = self._client.pipeline.get_pipeline(pipeline_name)
        if hasattr(pipeline, "as_dict"):
            return pipeline.as_dict()
        return {"name": pipeline_name, "note": "Definition not available"}

    # ------------------------------------------------------------------
    # Triggering
    # ------------------------------------------------------------------

    def trigger_pipeline(self, pipeline_name: str) -> str:
        """Create a new on-demand Synapse pipeline run. Returns run_id."""
        response = self._client.pipeline.create_pipeline_run(pipeline_name)
        return response.run_id

    # ------------------------------------------------------------------
    # Single run status
    # ------------------------------------------------------------------

    def get_run_status(self, run_id: str) -> str:
        """Return current status for a Synapse run_id."""
        run = self._client.pipeline_run.get_pipeline_run(run_id)
        return run.status or "Unknown"
