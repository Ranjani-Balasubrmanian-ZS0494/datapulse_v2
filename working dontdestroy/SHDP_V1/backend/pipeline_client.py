"""
pipeline_client.py
------------------
Abstract base class for pipeline platform clients.
Concrete implementations: AdfClient (adf_client.py), SynapseClient (synapse_client.py).

Factory: get_pipeline_clients() reads config and returns all configured clients.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class PipelineClient(ABC):
    """Common interface for any pipeline orchestration platform."""

    @property
    @abstractmethod
    def platform(self) -> str:
        """Short platform identifier, e.g. 'adf' or 'synapse'."""

    @abstractmethod
    def list_pipelines(self) -> list[dict[str, Any]]:
        """Return all pipelines as list of {name, id} dicts."""

    @abstractmethod
    def get_recent_runs(self, pipeline_name: str, hours: int = 2) -> list[dict[str, Any]]:
        """Return recent runs for a pipeline. Each item must include run_id and status."""

    @abstractmethod
    def get_run_logs(self, run_id: str) -> list[dict[str, Any]]:
        """Return activity-level logs for a run."""

    @abstractmethod
    def get_pipeline_definition(self, pipeline_name: str) -> dict[str, Any]:
        """Return the full pipeline definition as a plain dict."""

    @abstractmethod
    def trigger_pipeline(self, pipeline_name: str) -> str:
        """Trigger a new pipeline run. Returns new run_id."""

    @abstractmethod
    def get_run_status(self, run_id: str) -> str:
        """Return the current status string for a specific run_id."""


def get_pipeline_clients() -> list[PipelineClient]:
    """
    Factory: inspect config and return all configured platform clients.
    Only instantiates clients for which credentials are present.
    Safe to call even if no credentials are configured (returns empty list).
    """
    from config import settings

    clients: list[PipelineClient] = []

    # Azure Data Factory
    if all([
        settings.AZURE_SUBSCRIPTION_ID,
        settings.AZURE_RESOURCE_GROUP,
        settings.AZURE_FACTORY_NAME,
        settings.AZURE_CLIENT_ID,
        settings.AZURE_CLIENT_SECRET,
        settings.AZURE_TENANT_ID,
    ]):
        try:
            from adf_client import AdfClient
            clients.append(AdfClient())
            print("[ClientFactory] ADF client initialised.")
        except Exception as exc:
            print(f"[ClientFactory] WARNING: Could not init ADF client: {exc}")

    # Azure Synapse Analytics
    if all([
        settings.SYNAPSE_WORKSPACE_NAME,
        settings.AZURE_CLIENT_ID,
        settings.AZURE_CLIENT_SECRET,
        settings.AZURE_TENANT_ID,
    ]):
        try:
            from synapse_client import SynapseClient
            clients.append(SynapseClient())
            print("[ClientFactory] Synapse client initialised.")
        except Exception as exc:
            print(f"[ClientFactory] WARNING: Could not init Synapse client: {exc}")

    # Apache Airflow
    if all([
        settings.AIRFLOW_BASE_URL,
        settings.AIRFLOW_USERNAME,
        settings.AIRFLOW_PASSWORD,
    ]):
        try:
            from airflow_client import AirflowClient
            clients.append(AirflowClient())
            print("[ClientFactory] Airflow client initialised.")
        except Exception as exc:
            print(f"[ClientFactory] WARNING: Could not init Airflow client: {exc}")

    # Databricks
    if all([
        settings.DATABRICKS_HOST,
        settings.DATABRICKS_TOKEN,
    ]):
        try:
            from databricks_client import DatabricksClient
            clients.append(DatabricksClient())
            print("[ClientFactory] Databricks client initialised.")
        except Exception as exc:
            print(f"[ClientFactory] WARNING: Could not init Databricks client: {exc}")

    if not clients:
        print("[ClientFactory] No platform credentials found — running in degraded mode.")

    return clients
