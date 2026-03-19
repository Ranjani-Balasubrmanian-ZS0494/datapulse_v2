"""
databricks_client.py
--------------------
Databricks Jobs REST API 2.1 adapter.
Implements the PipelineClient ABC using urllib (stdlib) — no new dependencies.

Required .env settings:
    DATABRICKS_HOST    e.g. "https://adb-123456789.azuredatabricks.net"
    DATABRICKS_TOKEN   Personal Access Token
"""

from __future__ import annotations

import json
import urllib.request
import urllib.error
from datetime import datetime, timedelta, timezone
from typing import Any

from config import settings
from pipeline_client import PipelineClient


class DatabricksClient(PipelineClient):
    """Thin wrapper around the Databricks REST API 2.1."""

    @property
    def platform(self) -> str:
        return "databricks"

    def __init__(self) -> None:
        self.base_url = settings.DATABRICKS_HOST.rstrip("/")
        self._auth_header = f"Bearer {settings.DATABRICKS_TOKEN}"

    # ------------------------------------------------------------------
    # Internal HTTP helpers
    # ------------------------------------------------------------------

    def _get(self, path: str, params: dict | None = None) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        if params:
            qs = "&".join(f"{k}={v}" for k, v in params.items())
            url = f"{url}?{qs}"
        req = urllib.request.Request(
            url,
            headers={"Authorization": self._auth_header},
        )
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
    # Internal: job name → job_id cache
    # ------------------------------------------------------------------

    def _get_job_id(self, job_name: str) -> int | None:
        """Resolve a job name to its integer job_id."""
        try:
            data = self._get("/api/2.1/jobs/list")
            for job in data.get("jobs", []):
                if job.get("settings", {}).get("name") == job_name:
                    return job["job_id"]
        except Exception as exc:
            print(f"[DatabricksClient] Could not resolve job_id for '{job_name}': {exc}")
        return None

    # ------------------------------------------------------------------
    # Pipeline discovery
    # ------------------------------------------------------------------

    def list_pipelines(self) -> list[dict[str, Any]]:
        """Return all Databricks Jobs as {name, id} dicts."""
        try:
            data = self._get("/api/2.1/jobs/list")
            return [
                {
                    "name": job.get("settings", {}).get("name", f"job_{job['job_id']}"),
                    "id": str(job["job_id"]),
                }
                for job in data.get("jobs", [])
            ]
        except Exception as exc:
            print(f"[DatabricksClient] list_pipelines failed: {exc}")
            return []

    # ------------------------------------------------------------------
    # Run queries
    # ------------------------------------------------------------------

    def get_recent_runs(
        self, pipeline_name: str, hours: int = 2
    ) -> list[dict[str, Any]]:
        """Return recent runs for a job, normalised to the common run dict shape."""
        try:
            job_id = self._get_job_id(pipeline_name)
            params: dict = {"limit": "20"}
            if job_id is not None:
                params["job_id"] = str(job_id)

            data = self._get("/api/2.1/jobs/runs/list", params)
            cutoff_ms = int(
                (datetime.now(timezone.utc) - timedelta(hours=hours)).timestamp() * 1000
            )
            results = []
            for run in data.get("runs", []):
                if run.get("start_time", 0) < cutoff_ms:
                    continue
                results.append(
                    {
                        "run_id": str(run["run_id"]),
                        "status": self._normalise_status(run),
                        "start_time": self._ms_to_iso(run.get("start_time")),
                        "end_time": self._ms_to_iso(run.get("end_time")),
                        "duration": (
                            (run["end_time"] - run["start_time"]) / 1000
                            if run.get("end_time") and run.get("start_time")
                            else None
                        ),
                        "pipeline_name": pipeline_name,
                    }
                )
            return results
        except Exception as exc:
            print(f"[DatabricksClient] get_recent_runs failed for '{pipeline_name}': {exc}")
            return []

    # ------------------------------------------------------------------
    # Activity-level logs
    # ------------------------------------------------------------------

    def get_run_logs(self, run_id: str) -> list[dict[str, Any]]:
        """Fetch run output / error for a run_id."""
        try:
            data = self._get(f"/api/2.1/jobs/runs/get-output", {"run_id": run_id})
            error_msg = data.get("error", "") or data.get("logs", "") or "No log output available."
            run_state = data.get("metadata", {}).get("state", {})
            return [
                {
                    "activity_name": f"run_{run_id}",
                    "error_message": error_msg[:4000],
                    "error_code": run_state.get("state_message", None),
                    "status": self._normalise_status({"state": run_state}),
                    "start_time": None,
                    "end_time": None,
                }
            ]
        except Exception as exc:
            print(f"[DatabricksClient] get_run_logs failed for run '{run_id}': {exc}")
            return [{"activity_name": "unknown", "error_message": str(exc)}]

    # ------------------------------------------------------------------
    # Pipeline definition
    # ------------------------------------------------------------------

    def get_pipeline_definition(self, pipeline_name: str) -> dict[str, Any]:
        """Return full job settings as a plain dict."""
        try:
            job_id = self._get_job_id(pipeline_name)
            if job_id is None:
                return {"name": pipeline_name, "error": "Job not found"}
            return self._get(f"/api/2.1/jobs/get", {"job_id": str(job_id)})
        except Exception as exc:
            print(f"[DatabricksClient] get_pipeline_definition failed for '{pipeline_name}': {exc}")
            return {}

    # ------------------------------------------------------------------
    # Triggering
    # ------------------------------------------------------------------

    def trigger_pipeline(self, pipeline_name: str) -> str:
        """Trigger a new job run. Returns run_id as string."""
        try:
            job_id = self._get_job_id(pipeline_name)
            if job_id is None:
                raise ValueError(f"Job '{pipeline_name}' not found in Databricks workspace.")
            resp = self._post("/api/2.1/jobs/run-now", {"job_id": job_id})
            return str(resp["run_id"])
        except Exception as exc:
            print(f"[DatabricksClient] trigger_pipeline failed for '{pipeline_name}': {exc}")
            raise

    # ------------------------------------------------------------------
    # Single run status
    # ------------------------------------------------------------------

    def get_run_status(self, run_id: str) -> str:
        """Return normalised status string for a run_id."""
        try:
            data = self._get("/api/2.1/jobs/runs/get", {"run_id": run_id})
            return self._normalise_status(data)
        except Exception as exc:
            print(f"[DatabricksClient] get_run_status failed for run '{run_id}': {exc}")
            return "Unknown"

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _normalise_status(run: dict) -> str:
        """Map Databricks life_cycle_state + result_state to common title-case values."""
        state = run.get("state", {})
        lc = state.get("life_cycle_state", "").upper()
        result = state.get("result_state", "").upper()

        if lc == "RUNNING":
            return "InProgress"
        if lc in ("PENDING", "BLOCKED", "WAITING_FOR_RETRY"):
            return "InProgress"
        if lc == "TERMINATED":
            return "Succeeded" if result == "SUCCESS" else "Failed"
        if lc in ("SKIPPED", "INTERNAL_ERROR"):
            return "Failed"
        return "Unknown"

    @staticmethod
    def _ms_to_iso(ms: int | None) -> str | None:
        if ms is None:
            return None
        return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat()
