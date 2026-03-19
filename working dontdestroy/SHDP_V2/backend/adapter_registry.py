"""
adapter_registry.py
-------------------
Central registry for all pipeline platform adapters.

Functions:
    register_adapter(platform, cls)      — add an adapter class at runtime
    get_adapter(platform) → client|None  — instantiate and return, or None
    list_registered_platforms() → list   — used by GET /integrations endpoint

Adding a new platform requires only:
    1. Create <platform>_client.py implementing PipelineClient ABC
    2. Call register_adapter("<platform>", MyClient) here (or at import time)
"""

from __future__ import annotations

from typing import Any

from pipeline_client import PipelineClient


# ---------------------------------------------------------------------------
# Internal registry  {platform_str: adapter_class}
# ---------------------------------------------------------------------------

_REGISTRY: dict[str, type[PipelineClient]] = {}

_PLATFORM_META: dict[str, dict[str, str]] = {
    "adf":        {"display_name": "Azure Data Factory",    "description": "Azure-native ETL / ELT orchestration service."},
    "synapse":    {"display_name": "Azure Synapse Analytics", "description": "Unified analytics with pipelines and Spark pools."},
    "airflow":    {"display_name": "Apache Airflow",         "description": "Open-source workflow orchestration platform."},
    "databricks": {"display_name": "Databricks Jobs",        "description": "Lakehouse pipeline execution on Databricks."},
    "generic":    {"display_name": "Generic Webhook",        "description": "Pass-through adapter for custom / unknown platforms."},
}


def register_adapter(platform: str, cls: type[PipelineClient]) -> None:
    """Register an adapter class under the given platform key."""
    _REGISTRY[platform] = cls


def get_adapter(platform: str) -> PipelineClient | None:
    """
    Instantiate and return the adapter for the given platform.
    Returns None if the platform is not registered or instantiation fails.
    """
    cls = _REGISTRY.get(platform)
    if cls is None:
        return None
    try:
        return cls()
    except Exception as exc:
        print(f"[AdapterRegistry] Could not instantiate adapter for '{platform}': {exc}")
        return None


def list_registered_platforms() -> list[dict[str, Any]]:
    """
    Return metadata for all registered platforms including whether each is
    currently configured (credentials present).  Used by GET /integrations.
    """
    results = []
    for platform, cls in _REGISTRY.items():
        configured = False
        try:
            cls()   # attempt instantiation to check credentials
            configured = True
        except Exception:
            configured = False

        meta = _PLATFORM_META.get(platform, {})
        results.append({
            "platform":     platform,
            "display_name": meta.get("display_name", platform),
            "description":  meta.get("description", ""),
            "configured":   configured,
        })
    return results


# ---------------------------------------------------------------------------
# Register all built-in adapters at module load time
# ---------------------------------------------------------------------------

def _safe_register(platform: str, module_name: str, class_name: str) -> None:
    try:
        import importlib
        mod = importlib.import_module(module_name)
        cls = getattr(mod, class_name)
        register_adapter(platform, cls)
    except Exception as exc:
        print(f"[AdapterRegistry] Could not register '{platform}' adapter: {exc}")


_safe_register("adf",        "adf_client",               "AdfClient")
_safe_register("synapse",    "synapse_client",            "SynapseClient")
_safe_register("airflow",    "airflow_client",            "AirflowClient")
_safe_register("databricks", "databricks_client",         "DatabricksClient")
_safe_register("generic",    "generic_webhook_adapter",   "GenericWebhookAdapter")
