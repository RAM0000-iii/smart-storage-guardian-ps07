"""Async WebSocket Connection Manager for `/ws/live`.

Broadcasts real-time telemetry, hybrid Physics + LightGBM risk evaluations, Fixed-vs-Guardian
Live Race events, alerts, and scenario status updates as strict UTF-8 JSON (`ensure_ascii=False`)
while removing disconnected clients without raising unhandled exceptions.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from fastapi import WebSocket

from backend.schemas import utc_now_iso


class ConnectionManager:
    """In-memory async WebSocket broadcaster resilient to abrupt client disconnects."""

    def __init__(self) -> None:
        self._active_connections: list[WebSocket] = []

    @property
    def active_count(self) -> int:
        return len(self._active_connections)

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        if websocket not in self._active_connections:
            self._active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        if websocket in self._active_connections:
            self._active_connections.remove(websocket)

    async def send_personal_event(
        self,
        websocket: WebSocket,
        event_type: str,
        data: Mapping[str, Any],
    ) -> bool:
        envelope = {
            "event": event_type,
            "emitted_at": utc_now_iso(),
            "data": dict(data),
        }
        message_text = json.dumps(envelope, ensure_ascii=False)
        try:
            await websocket.send_text(message_text)
            return True
        except Exception:
            self.disconnect(websocket)
            return False

    async def broadcast_event(self, event_type: str, data: Mapping[str, Any]) -> int:
        """Broadcast a UTF-8 JSON event to all connected clients, pruning dead sockets cleanly."""
        if not self._active_connections:
            return 0

        envelope = {
            "event": event_type,
            "emitted_at": utc_now_iso(),
            "data": dict(data),
        }
        message_text = json.dumps(envelope, ensure_ascii=False)

        delivered = 0
        stale_sockets: list[WebSocket] = []
        for connection in list(self._active_connections):
            try:
                await connection.send_text(message_text)
                delivered += 1
            except Exception:
                stale_sockets.append(connection)

        for dead in stale_sockets:
            self.disconnect(dead)

        return delivered
