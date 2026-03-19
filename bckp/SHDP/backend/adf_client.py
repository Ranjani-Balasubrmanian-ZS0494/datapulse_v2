"""
adf_client.py
-------------
Thin wrapper around azure-mgmt-datafactory.
All methods return plain dicts/lists — no SDK objects leak out.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from azure.identity import ClientSecretCredential
from azure.mgmt.datafactory import DataFactoryManagementClient
from azure.mgmt.datafactory.models import RunFilterParameters

from config import settings
from pipeline_client import PipelineClient


class AdfClient(PipelineClient):
    """Authenticated Azure Data Factory management client."""

    @property
    def platform(self) -> str:
        return "adf"

    def __init__(self) -> None:
        credential = ClientSecretCredential(
            tenant_id=settings.AZURE_TENANT_ID,
            client_id=settings.AZURE_CLIENT_ID,
            client_secret=settings.AZURE_CLIENT_SECRET,
        )
        self.client = DataFactoryManagementClient(
            credential, settings.AZURE_SUBSCRIPTION_ID
        )
        self.rg = settings.AZURE_RESOURCE_GROUP
        self.factory = settings.AZURE_FACTORY_NAME

    # ------------------------------------------------------------------
    # Pipeline discovery
    # ------------------------------------------------------------------

    def list_pipelines(self) -> list[dict[str, Any]]:
        """Return all pipelines in the factory as {name, id} dicts."""
        pipelines = self.client.pipelines.list_by_factory(self.rg, self.factory)
        return [{"name": p.name, "id": p.id} for p in pipelines]

    # ------------------------------------------------------------------
    # Run queries
    # ------------------------------------------------------------------

    def get_recent_runs(
        self, pipeline_name: str, hours: int = 2
    ) -> list[dict[str, Any]]:
        """
        Return runs for a specific pipeline within the last `hours` hours.
        Each item: run_id, status, start_time, end_time, duration (seconds).
        """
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
        response = self.client.pipeline_runs.query_by_factory(
            self.rg, self.factory, filter_params
        )
        results: list[dict[str, Any]] = []
        for run in response.value:
            duration_s: float | None = (
                run.duration_in_ms / 1000 if run.duration_in_ms else None
            )
            results.append(
                {
                    "run_id": run.run_id,
                    "status": run.status,
                    "start_time": (
                        run.run_start.isoformat() if run.run_start else None
                    ),
                    "end_time": (
                        run.run_end.isoformat() if run.run_end else None
                    ),
                    "duration": duration_s,
                    "pipeline_name": run.pipeline_name,
                }
            )
        return results

    # ------------------------------------------------------------------
    # Activity-level logs
    # ------------------------------------------------------------------

    def get_run_logs(self, run_id: str) -> list[dict[str, Any]]:
        """
        Return activity-level details for a pipeline run.
        Each item: activity_name, error_message, error_code, input, output, status.
        """
        now = datetime.now(timezone.utc)
        filter_params = RunFilterParameters(
            last_updated_after=now - timedelta(hours=48),
            last_updated_before=now,
        )
        response = self.client.activity_runs.query_by_pipeline_run(
            self.rg, self.factory, run_id, filter_params
        )
        results: list[dict[str, Any]] = []
        for act in response.value:
            error = act.error or {}
            if isinstance(error, dict):
                err_msg = error.get("message")
                err_code = error.get("errorCode")
            else:
                err_msg = str(error)
                err_code = None

            results.append(
                {
                    "activity_name": act.activity_name,
                    "error_message": err_msg,
                    "error_code": err_code,
                    "input": act.input,
                    "output": act.output,
                    "status": act.status,
                    "start_time": (
                        act.activity_run_start.isoformat()
                        if act.activity_run_start
                        else None
                    ),
                    "end_time": (
                        act.activity_run_end.isoformat()
                        if act.activity_run_end
                        else None
                    ),
                }
            )
        return results

    # ------------------------------------------------------------------
    # Pipeline definition
    # ------------------------------------------------------------------

    def get_pipeline_definition(self, pipeline_name: str) -> dict[str, Any]:
        """Return the full pipeline JSON definition as a plain dict."""
        pipeline = self.client.pipelines.get(self.rg, self.factory, pipeline_name)
        return pipeline.as_dict()

    # ------------------------------------------------------------------
    # Triggering
    # ------------------------------------------------------------------

    def trigger_pipeline(self, pipeline_name: str) -> str:
        """Create a new on-demand run. Returns the new run_id."""
        run = self.client.pipelines.create_run(
            self.rg, self.factory, pipeline_name
        )
        return run.run_id

    # ------------------------------------------------------------------
    # Single run status (used by fix_executor polling)
    # ------------------------------------------------------------------

    def get_run_status(self, run_id: str) -> str:
        """Return the current status string for a specific run_id."""
        run = self.client.pipeline_runs.get(self.rg, self.factory, run_id)
        return run.status or "Unknown"
