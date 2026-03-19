"""
config.py
---------
Loads configuration from environment variables (via python-dotenv) for local
development.  If KEY_VAULT_URL is present, secrets are overridden at startup
using Azure Key Vault + DefaultAzureCredential.

Never import secrets from anywhere else in the codebase — always use `settings`.
"""

import os
from dotenv import load_dotenv

# Load .env before anything else so os.getenv() picks them up.
load_dotenv()


class Settings:
    """Single source-of-truth for all application secrets and config."""

    def __init__(self) -> None:
        self.SOURCE_DB_CONN: str = os.getenv("SOURCE_DB_CONN", "")
        self.TARGET_DB_CONN: str = os.getenv("TARGET_DB_CONN", "")
        self.OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "")
        self.OPENAI_MODEL: str = os.getenv("OPENAI_MODEL", "gpt-4o")
        self.KEY_VAULT_URL: str = os.getenv("KEY_VAULT_URL", "")

        if self.KEY_VAULT_URL:
            self._load_from_key_vault()

    def _load_from_key_vault(self) -> None:
        """Override settings with values stored in Azure Key Vault."""
        try:
            from azure.identity import DefaultAzureCredential
            from azure.keyvault.secrets import SecretClient

            credential = DefaultAzureCredential()
            client = SecretClient(vault_url=self.KEY_VAULT_URL, credential=credential)

            # Map Key Vault secret names → Settings attribute names.
            # Key Vault names use hyphens; Python attributes use underscores.
            secret_map = {
                "SOURCE-DB-CONN": "SOURCE_DB_CONN",
                "TARGET-DB-CONN": "TARGET_DB_CONN",
                "OPENAI-API-KEY": "OPENAI_API_KEY",
                "OPENAI-MODEL": "OPENAI_MODEL",
            }

            for secret_name, attr_name in secret_map.items():
                try:
                    secret = client.get_secret(secret_name)
                    setattr(self, attr_name, secret.value)
                except Exception:
                    # Secret not present in vault — keep the .env value.
                    pass

        except Exception as exc:
            print(f"[config] Warning: could not load secrets from Key Vault: {exc}")


settings = Settings()
