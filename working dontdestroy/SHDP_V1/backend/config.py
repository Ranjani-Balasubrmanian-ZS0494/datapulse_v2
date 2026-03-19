"""
config.py
---------
Pydantic Settings for the Self-Healing Pipeline Monitor.
Loads from .env file automatically.
Supports ADF, Synapse, Slack, and SMTP email configuration.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Azure Service Principal (shared across ADF + Synapse)
    AZURE_CLIENT_ID: str = ""
    AZURE_CLIENT_SECRET: str = ""
    AZURE_TENANT_ID: str = ""

    # Azure Data Factory
    AZURE_SUBSCRIPTION_ID: str = ""
    AZURE_RESOURCE_GROUP: str = ""
    AZURE_FACTORY_NAME: str = ""

    # Azure Synapse Analytics
    SYNAPSE_WORKSPACE_NAME: str = ""
    SYNAPSE_ENDPOINT: str = ""   # optional override; auto-built from workspace name if blank

    # Incident Storage (Azure SQL via pyodbc / SQLAlchemy)
    INCIDENTS_DB_CONN: str = ""

    # OpenAI
    OPENAI_API_KEY: str = ""
    OPENAI_MODEL: str = "gpt-4o"

    # Monitor behaviour
    POLL_INTERVAL_MINUTES: int = 5
    FIX_MODE: str = "auto"   # "auto" | "manual"

    # Notifications: Slack
    SLACK_WEBHOOK_URL: str = ""   # Incoming Webhook URL

    # Notifications: SMTP Email
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    ALERT_EMAIL_FROM: str = ""
    ALERT_EMAIL_TO: str = ""   # comma-separated for multiple recipients

    # Apache Airflow
    AIRFLOW_BASE_URL: str = ""        # e.g. "http://airflow.myco.com:8080"
    AIRFLOW_USERNAME: str = ""
    AIRFLOW_PASSWORD: str = ""

    # Databricks
    DATABRICKS_HOST: str = ""         # e.g. "https://adb-123456.azuredatabricks.net"
    DATABRICKS_TOKEN: str = ""        # Personal Access Token

    # Dashboard
    DASHBOARD_URL: str = "http://localhost:5173"


settings = Settings()
