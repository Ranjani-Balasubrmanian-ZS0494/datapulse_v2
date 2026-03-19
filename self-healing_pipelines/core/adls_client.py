"""
Azure Data Lake Storage Gen2 async client.

All state persistence, document storage, and audit logging flows through this
module. Every write is idempotent (overwrite-safe via create_file + flush).
"""

from __future__ import annotations

import io
import json
import logging
from typing import Any

from azure.storage.filedatalake.aio import DataLakeServiceClient
from azure.storage.filedatalake import ContentSettings

import config

logger = logging.getLogger(__name__)


class ADLSClient:
    """
    Async client wrapping Azure DataLakeServiceClient.

    Uses a single shared DataLakeServiceClient; callers should treat
    this as a module-level singleton (instantiated once in each agent).
    """

    def __init__(self) -> None:
        self._service = DataLakeServiceClient(
            account_url=f"https://{config.AZURE_ADLS_ACCOUNT_NAME}.dfs.core.windows.net",
            credential=config.AZURE_ADLS_ACCOUNT_KEY,
        )
        self._filesystem = config.AZURE_ADLS_FILESYSTEM

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _fs_client(self):
        return self._service.get_file_system_client(self._filesystem)

    def _file_client(self, path: str):
        return self._fs_client().get_file_client(path)

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    async def read_json(self, path: str) -> dict[str, Any]:
        """
        Read a JSON file from ADLS and return a parsed dict.

        Args:
            path: ADLS path relative to the filesystem root.

        Returns:
            Parsed dict, or empty dict if the file does not exist.
        """
        try:
            fc = self._file_client(path)
            download = await fc.download_file()
            data = await download.readall()
            return json.loads(data)
        except Exception as exc:
            logger.debug("read_json(%s) returned empty – %s", path, exc)
            return {}

    async def read_text(self, path: str) -> str:
        """
        Read a text file from ADLS.

        Returns:
            File content as str, or empty string if not found.
        """
        try:
            fc = self._file_client(path)
            download = await fc.download_file()
            data = await download.readall()
            return data.decode("utf-8")
        except Exception as exc:
            logger.debug("read_text(%s) returned empty – %s", path, exc)
            return ""

    # ------------------------------------------------------------------
    # Write (idempotent)
    # ------------------------------------------------------------------

    async def write_json(self, path: str, data: dict[str, Any]) -> None:
        """
        Write (overwrite) a JSON file to ADLS.

        Args:
            path: ADLS path relative to filesystem root.
            data: Python dict to serialize as JSON.
        """
        content = json.dumps(data, default=str, indent=2).encode("utf-8")
        await self._write_bytes(path, content, content_type="application/json")

    async def write_text(self, path: str, content: str) -> None:
        """
        Write (overwrite) a text file to ADLS.

        Args:
            path:    ADLS path.
            content: Plain text content.
        """
        await self._write_bytes(path, content.encode("utf-8"), content_type="text/plain")

    async def _write_bytes(
        self,
        path: str,
        data: bytes,
        content_type: str = "application/octet-stream",
    ) -> None:
        fc = self._file_client(path)
        try:
            await fc.create_file(
                content_settings=ContentSettings(content_type=content_type)
            )
            await fc.upload_data(data, overwrite=True)
            logger.debug("ADLS write OK: %s (%d bytes)", path, len(data))
        except Exception as exc:
            logger.error("ADLS write FAILED: %s – %s", path, exc)
            raise

    # ------------------------------------------------------------------
    # Append (for JSONL audit logs)
    # ------------------------------------------------------------------

    async def append_line(self, path: str, line: str) -> None:
        """
        Append a line to a JSONL file in ADLS.

        Reads current content, appends, then overwrites — suitable for
        low-frequency audit writes. For high-throughput scenarios, swap
        with Azure Append Blob or Event Hub.

        Args:
            path: ADLS path to the JSONL file.
            line: A single JSON-encoded string (must already end with \\n).
        """
        existing = await self.read_text(path)
        updated = existing + line
        await self.write_text(path, updated)

    # ------------------------------------------------------------------
    # Existence check
    # ------------------------------------------------------------------

    async def exists(self, path: str) -> bool:
        """Return True if the file at *path* exists in ADLS."""
        try:
            fc = self._file_client(path)
            await fc.get_file_properties()
            return True
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Directory listing (shallow)
    # ------------------------------------------------------------------

    async def list_paths(self, directory: str) -> list[str]:
        """
        List all paths under *directory* (non-recursive).

        Returns:
            List of path strings relative to filesystem root.
        """
        paths: list[str] = []
        try:
            fs = self._fs_client()
            async for item in fs.get_paths(path=directory, recursive=False):
                paths.append(item.name)
        except Exception as exc:
            logger.debug("list_paths(%s) failed – %s", directory, exc)
        return paths

    # ------------------------------------------------------------------
    # Graceful close
    # ------------------------------------------------------------------

    async def close(self) -> None:
        await self._service.close()
