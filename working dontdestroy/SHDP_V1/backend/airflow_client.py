"""
airflow_client.py
-----------------
Apache Airflow REST API v1 adapter.
Implements the PipelineClient ABC using urllib (stdlib) — no new dependencies.

Required .env settings:
    AIRFLOW_BASE_URL    e.g. "http://airflow.myco.com:8080"
    AIRFLOW_USERNAME
    AIRFLOW_PASSWORD
"""

from __future__ import annotations

import base64
import json
import urllib.request
import urllib.error
from datetime import datetime, timedelta, timezone
from typing import Any

from config import settings
from pipeline_client import PipelineClient


class AirflowClient(PipelineClient):
    """Thin wrapper around the Airflow REST API v1."""

    @property
    def platform(self) -> str:
        return "airflow"

    def __init__(self) -> None:
        self.base_url = settings.AIRFLOW_BASE_URL.rstrip("/")
        token = base64.b64encode(
            f"{settings.AIRFLOW_USERNAME}:{settings.AIRFLOW_PASSWORD}".encode()
        ).decode()
        self._auth_header = f"Basic {token}"

    # ------------------------------------------------------------------
    # Internal HTTP helpers
    # ------------------------------------------------------------------

    def _get(self, path: str, params: dict | None = None) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        if params:
            qs = "&".join(f"{k}={v}" for k, v in params.items())
            url = f"{url}?{qs}"
        req = urllib.request.Request(url, headers={"Authorization": self._auth_header})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode())

    def _post(self, path: str, body: dict) -> dict[str, Any]:
        data = json.dumps(body).encode()
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers={
                "Authorization": self._auth_header,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode())

    # ------------------------------------------------------------------
    # Pipeline discovery
    # ------------------------------------------------------------------

    def list_pipelines(self) -> list[dict[str, Any]]:
        """Return all DAGs as {name, id} dicts."""
        try:
            data = self._get("/api/v1/dags")
            return [{"name": d["dag_id"], "id": d["dag_id"]} for d in data.get("dags", [])]
        except Exception as exc:
            print(f"[AirflowClient] list_pipelines failed: {exc}")
            return []

    # ------------------------------------------------------------------
    # Run queries
    # ------------------------------------------------------------------

    def get_recent_runs(
        self, pipeline_name: str, hours: int = 2
    ) -> list[dict[str, Any]]:
        """Return recent DAG runs, normalised to the common run dict shape."""
        try:
            cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            data = self._get(
                f"/api/v1/dags/{pipeline_name}/dagRuns",
                params={"limit": "20", "start_date_gte": cutoff},
            )
            results = []
            for run in data.get("dag_runs", []):
                # Normalise Airflow state → common title-case values
                state_map = {
                    "success": "Succeeded",
                    "failed": "Failed",
                    "running": "InProgress",
                    "queued": "InProgress",
                }
                status = state_map.get(run.get("state", ""), run.get("state", "Unknown"))
                results.append(
                    {
                        "run_id": run["dag_run_id"],
                        "status": status,
                        "start_time": run.get("start_date"),
                        "end_time": run.get("end_date"),
                        "duration": None,
                        "pipeline_name": pipeline_name,
                    }
                )
            return results
        except Exception as exc:
            print(f"[AirflowClient] get_recent_runs failed for '{pipeline_name}': {exc}")
            return []

    # ------------------------------------------------------------------
    # Activity-level logs
    # ------------------------------------------------------------------

    def get_run_logs(self, run_id: str) -> list[dict[str, Any]]:
        """
        run_id format expected: "<dag_id>::<dag_run_id>"
        Fetches failed task instances and their log text.
        """
        try:
            dag_id, dag_run_id = run_id.split("::", 1)
        except ValueError:
            return [{"activity_name": "unknown", "error_message": f"Invalid run_id format: {run_id}"}]

        try:
            tasks = self._get(
                f"/api/v1/dags/{dag_id}/dagRuns/{dag_run_id}/taskInstances"
            )
            results = []
            for task in tasks.get("task_instances", []):
                if task.get("state") == "failed":
                    tid = task["task_id"]
                    try:
                        log_data = self._get(
                            f"/api/v1/dags/{dag_id}/dagRuns/{dag_run_id}"
                            f"/taskInstances/{tid}/logs/1"
                        )
                        log_text = log_data.get("content", "")
                    except Exception:
                        log_text = "Could not fetch task log."
                    results.append(
                        {
                            "activity_name": tid,
                            "error_message": log_text[:2000],
                            "error_code": None,
                            "status": "Failed",
                            "start_time": task.get("start_date"),
                            "end_time": task.get("end_date"),
                        }
                    )
            return results
        except Exception as exc:
            print(f"[AirflowClient] get_run_logs failed for '{run_id}': {exc}")
            return [{"activity_name": "unknown", "error_message": str(exc)}]

    # ------------------------------------------------------------------
    # Pipeline definition
    # ------------------------------------------------------------------

    def get_pipeline_definition(self, pipeline_name: str) -> dict[str, Any]:
        """Return DAG details as a plain dict."""
        try:
            return self._get(f"/api/v1/dags/{pipeline_name}/details")
        except Exception as exc:
            print(f"[AirflowClient] get_pipeline_definition failed for '{pipeline_name}': {exc}")
            return {}

    # ------------------------------------------------------------------
    # Triggering
    # ------------------------------------------------------------------

    def trigger_pipeline(self, pipeline_name: str) -> str:
        """Trigger a new DAG run. Returns dag_run_id."""
        try:
            resp = self._post(
                f"/api/v1/dags/{pipeline_name}/dagRuns",
                {"conf": {}},
            )
            return f"{pipeline_name}::{resp['dag_run_id']}"
        except Exception as exc:
            print(f"[AirflowClient] trigger_pipeline failed for '{pipeline_name}': {exc}")
            raise

    # ------------------------------------------------------------------
    # Single run status
    # ------------------------------------------------------------------

    def get_run_status(self, run_id: str) -> str:
        """Return normalised status string for a run_id."""
        try:
            dag_id, dag_run_id = run_id.split("::", 1)
            data = self._get(f"/api/v1/dags/{dag_id}/dagRuns/{dag_run_id}")
            state_map = {
                "success": "Succeeded",
                "failed": "Failed",
                "running": "InProgress",
                "queued": "InProgress",
            }
            return state_map.get(data.get("state", ""), "Unknown")
        except Exception as exc:
            print(f"[AirflowClient] get_run_status failed for '{run_id}': {exc}")
            return "Unknown"
