"""
generic_webhook_adapter.py
--------------------------
Passthrough adapter for unknown / custom pipeline platforms.

Discovery and run-query methods return empty results — this adapter is not
added to the PollingEngine.  Its sole purpose is to allow event_normalizer.py
to wrap arbitrary webhook payloads in a PipelineFailureEvent-compatible object
when no specific platform adapter exists.
"""

from __future__ import annotations

from typing import Any

from pipeline_client import PipelineClient


class GenericWebhookAdapter(PipelineClient):
    """No-op adapter — used as a fallback for unrecognised webhook sources."""

    @property
    def platform(self) -> str:
        return "generic"

    def __init__(self) -> None:
        pass  # No credentials required

    def list_pipelines(self) -> list[dict[str, Any]]:
        return []

    def get_recent_runs(self, pipeline_name: str, hours: int = 2) -> list[dict[str, Any]]:
        return []

    def get_run_logs(self, run_id: str) -> list[dict[str, Any]]:
        return [{"activity_name": "unknown", "error_message": "Log retrieval not supported for generic platform."}]

    def get_pipeline_definition(self, pipeline_name: str) -> dict[str, Any]:
        return {"name": pipeline_name, "platform": "generic"}

    def trigger_pipeline(self, pipeline_name: str) -> str:
        raise NotImplementedError("GenericWebhookAdapter does not support triggering pipelines.")

    def get_run_status(self, run_id: str) -> str:
        return "Unknown"
