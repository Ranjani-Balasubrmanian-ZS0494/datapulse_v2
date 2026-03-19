"""
ws_manager.py
-------------
WebSocket connection manager for real-time incident updates.

Each incident has its own subscriber list.  Agent threads call
broadcast_sync() which is thread-safe (uses asyncio.run_coroutine_threadsafe).

Usage in main.py:
    from ws_manager import ws_manager, set_event_loop
    # Inside lifespan:
    import asyncio
    set_event_loop(asyncio.get_event_loop())

Usage in agents.py:
    from ws_manager import broadcast_sync
    try:
        broadcast_sync(incident_id, {"type": "incident_update", ...})
    except Exception:
        pass   # WS broadcast must never crash the healing flow
"""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from typing import Any

from fastapi import WebSocket


class ConnectionManager:
    """Manages per-incident WebSocket subscriptions."""

    def __init__(self) -> None:
        # incident_id → list of connected WebSocket clients
        self._connections: dict[str, list[WebSocket]] = defaultdict(list)

    async def connect(self, incident_id: str, ws: WebSocket) -> None:
        await ws.accept()
        self._connections[incident_id].append(ws)
        print(f"[WS] Client connected for incident {incident_id}. "
              f"Total subscribers: {len(self._connections[incident_id])}")

    def disconnect(self, incident_id: str, ws: WebSocket) -> None:
        try:
            self._connections[incident_id].remove(ws)
        except ValueError:
            pass
        print(f"[WS] Client disconnected from incident {incident_id}.")

    async def broadcast(self, incident_id: str, data: dict[str, Any]) -> None:
        """Send a JSON message to all subscribers of an incident."""
        dead: list[WebSocket] = []
        for ws in list(self._connections.get(incident_id, [])):
            try:
                await ws.send_text(json.dumps(data))
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(incident_id, ws)

    async def broadcast_all(self, data: dict[str, Any]) -> None:
        """Broadcast to all connected clients across all incidents."""
        for incident_id in list(self._connections.keys()):
            await self.broadcast(incident_id, data)


# ---------------------------------------------------------------------------
# Module-level singleton
# ---------------------------------------------------------------------------

ws_manager = ConnectionManager()

# Event loop reference — set once at FastAPI startup for thread-safe broadcasting
_loop: asyncio.AbstractEventLoop | None = None


def set_event_loop(loop: asyncio.AbstractEventLoop) -> None:
    """Call once from the FastAPI lifespan to register the running event loop."""
    global _loop
    _loop = loop
    print("[WS] Event loop registered for thread-safe broadcasting.")


def broadcast_sync(incident_id: str, data: dict[str, Any]) -> None:
    """
    Thread-safe broadcast for use from non-async agent threads.
    Falls back silently if no event loop has been registered or no subscribers.
    """
    global _loop
    if _loop is None or not _loop.is_running():
        return
    if not ws_manager._connections.get(incident_id):
        return   # no subscribers — skip the coroutine entirely
    try:
        asyncio.run_coroutine_threadsafe(
            ws_manager.broadcast(incident_id, data), _loop
        )
    except Exception as exc:
        print(f"[WS] broadcast_sync failed for incident {incident_id}: {exc}")
