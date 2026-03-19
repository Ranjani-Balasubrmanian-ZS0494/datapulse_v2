"""
adf_monitor.py
--------------
PollingEngine  -- periodically scans all configured pipeline platforms for
                 failed runs and fires off the self-healing agent flow.
WebhookHandler -- normalises raw ADF / Event Grid alert payloads.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class PipelineFailureEvent:
    pipeline_name: str
    run_id: str
    error_message: str
    failed_activity: str | None
    error_code: str | None
    timestamp: str
    platform: str = "unknown"
    raw_payload: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Polling engine
# ---------------------------------------------------------------------------

class PollingEngine:
    """
    Polls all registered pipeline platform clients for recent failed runs.
    Uses seen_run_ids to avoid reprocessing the same failed run.
    """

    def __init__(self, clients: list) -> None:
        self.clients = clients
        self.seen_run_ids: set[str] = set()
        # {platform -> [pipeline_name, ...]}
        self.pipeline_names: dict[str, list[str]] = {}

    def set_pipelines(self, platform: str, pipeline_names: list[str]) -> None:
        self.pipeline_names[platform] = pipeline_names

    def poll(self) -> None:
        """Called by APScheduler every POLL_INTERVAL_MINUTES."""
        from agents import manager_agent  # deferred to avoid circular import

        for client in self.clients:
            names = self.pipeline_names.get(client.platform, [])
            for pipeline_name in names:
                try:
                    self._poll_pipeline(client, pipeline_name, manager_agent)
                except Exception as exc:
                    print(f"[PollingEngine] Error polling '{pipeline_name}' on {client.platform}: {exc}")

    def _poll_pipeline(self, client, pipeline_name: str, manager_agent) -> None:
        runs = client.get_recent_runs(pipeline_name, hours=2)
        for run in runs:
            if run["status"] != "Failed":
                continue
            run_id = run["run_id"]
            if run_id in self.seen_run_ids:
                continue

            self.seen_run_ids.add(run_id)

            # Fetch activity-level details for richer context
            try:
                logs = client.get_run_logs(run_id)
            except Exception as exc:
                print(f"[PollingEngine] Could not fetch logs for run {run_id}: {exc}")
                logs = []

            failed_activity: str | None = None
            error_message: str = "Pipeline run failed"
            error_code: str | None = None

            for log in logs:
                if log.get("error_message"):
                    failed_activity = log.get("activity_name")
                    error_message = log["error_message"]
                    error_code = log.get("error_code")
                    break

            event = PipelineFailureEvent(
                pipeline_name=pipeline_name,
                run_id=run_id,
                error_message=error_message,
                failed_activity=failed_activity,
                error_code=error_code,
                timestamp=datetime.now(timezone.utc).isoformat(),
                platform=client.platform,
                raw_payload=run,
            )

            # Fire agent flow in background thread -- don't block the scheduler
            t = threading.Thread(
                target=manager_agent, args=(event,), daemon=True
            )
            t.start()
            print(
                f"[PollingEngine] [{client.platform.upper()}] Detected failed run {run_id} for '{pipeline_name}' -- healing started."
            )


# ---------------------------------------------------------------------------
# Webhook handler
# ---------------------------------------------------------------------------

class WebhookHandler:
    """
    Normalises raw ADF Monitor alert and Azure Event Grid payloads
    into PipelineFailureEvent objects.
    """

    def parse(self, payload: dict[str, Any]) -> PipelineFailureEvent:
        # --- Azure Monitor Alert schema (ADF alert rule) ---
        if "data" in payload and isinstance(payload["data"], dict):
            data = payload["data"]
            if "operationName" in data or "resourceId" in data:
                props = data.get("properties", {})
                return PipelineFailureEvent(
                    pipeline_name=props.get("pipelineName", "unknown"),
                    run_id=props.get("runId", "unknown"),
                    error_message=props.get("message", "Pipeline failed"),
                    failed_activity=props.get("failedActivityName"),
                    error_code=props.get("errorCode"),
                    timestamp=data.get(
                        "eventTime", datetime.now(timezone.utc).isoformat()
                    ),
                    platform=payload.get("platform", "adf"),
                    raw_payload=payload,
                )

        # --- Azure Event Grid schema ---
        if "eventType" in payload and "data" in payload:
            data = payload["data"]
            return PipelineFailureEvent(
                pipeline_name=data.get("pipelineName", "unknown"),
                run_id=data.get("runId", "unknown"),
                error_message=data.get("message", "Pipeline failed"),
                failed_activity=data.get("failedActivityName"),
                error_code=data.get("errorCode"),
                timestamp=payload.get(
                    "eventTime", datetime.now(timezone.utc).isoformat()
                ),
                platform=payload.get("platform", "adf"),
                raw_payload=payload,
            )

        # --- Generic / fallback ---
        return PipelineFailureEvent(
            pipeline_name=payload.get("pipelineName", "unknown"),
            run_id=payload.get(
                "runId", str(int(datetime.now(timezone.utc).timestamp()))
            ),
            error_message=payload.get("message", "Pipeline failed"),
            failed_activity=payload.get("failedActivityName"),
            error_code=payload.get("errorCode"),
            timestamp=datetime.now(timezone.utc).isoformat(),
            platform=payload.get("platform", "unknown"),
            raw_payload=payload,
        )
