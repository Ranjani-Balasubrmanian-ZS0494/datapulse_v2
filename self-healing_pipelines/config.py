"""
Configuration module for self-healing pipeline system.
Loads all settings from environment variables via .env file.
"""

import os
from dotenv import load_dotenv

load_dotenv()


def _required(key: str) -> str:
    val = os.getenv(key)
    if not val:
        raise ValueError(f"Required environment variable '{key}' is not set")
    return val


def _optional(key: str, default: str) -> str:
    return os.getenv(key, default)


# OpenAI
OPENAI_API_KEY: str = _required("OPENAI_API_KEY")
OPENAI_MODEL: str = _optional("OPENAI_MODEL", "gpt-4o")
OPENAI_MODEL_TEST: str = _optional("OPENAI_MODEL_TEST", "gpt-4o-mini")

# Azure Service Bus
AZURE_SERVICEBUS_CONNECTION_STRING: str = _required("AZURE_SERVICEBUS_CONNECTION_STRING")

# ADLS Gen2
AZURE_ADLS_ACCOUNT_NAME: str = _required("AZURE_ADLS_ACCOUNT_NAME")
AZURE_ADLS_ACCOUNT_KEY: str = _required("AZURE_ADLS_ACCOUNT_KEY")
AZURE_ADLS_FILESYSTEM: str = _optional("AZURE_ADLS_FILESYSTEM", "pipeline-data")

# Databricks
DATABRICKS_HOST: str = _required("DATABRICKS_HOST")
DATABRICKS_TOKEN: str = _required("DATABRICKS_TOKEN")
DATABRICKS_DEV_WORKSPACE_HOST: str = _required("DATABRICKS_DEV_WORKSPACE_HOST")

# Teams / HIL
TEAMS_WEBHOOK_URL: str = _required("TEAMS_WEBHOOK_URL")
HIL_BASE_URL: str = _required("HIL_BASE_URL")

# SLO / Thresholds
SLO_CATCHUP_HOURS: int = int(_optional("SLO_CATCHUP_HOURS", "4"))
RCA_CONFIDENCE_THRESHOLD: float = float(_optional("RCA_CONFIDENCE_THRESHOLD", "0.75"))

# ADLS path prefixes
ADLS_INCIDENT_STATE_PREFIX: str = "incident-state"
ADLS_INCIDENT_DOCS_PREFIX: str = "incident-docs"
ADLS_AUDIT_LOGS_PREFIX: str = "audit-logs"
ADLS_HIL_PREFIX: str = "hil"
ADLS_CONFIG_PREFIX: str = "config"

# Service Bus queue names
SB_QUEUE_INCIDENT_CREATED: str = "incident-created"
SB_QUEUE_FUSION_DONE: str = "fusion-done"
SB_QUEUE_RCA_DONE: str = "rca-done"
SB_QUEUE_PLAYBOOK_DONE: str = "playbook-done"
SB_QUEUE_DQ_DONE: str = "dq-done"

# Prompts directory
PROMPTS_DIR: str = os.path.join(os.path.dirname(__file__), "prompts")
