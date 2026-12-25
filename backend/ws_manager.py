"""Async WebSocket Connection Manager for `/ws/live`.

Broadcasts real-time telemetry, hybrid Physics + Random Forest risk evaluations, Fixed-vs-Guardian
Live Race events, alerts, and scenario status updates as strict UTF-8 JSON (`ensure_ascii=False`)
with bounded concurrency, per-client send timeouts, and connection limits.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Mapping
from typing import Any

from fastapi import WebSocket

from backend.schemas import utc_now_iso

logger = logging.getLogger("smart_storage.ws")

MAX_WS_CONNECTIONS = 100
MAX_WS_SEND_TIMEOUT_SEC = 3.0


class ConnectionManager:
    """In-memory async WebSocket broadcaster resilient to slow or abrupt client disconnects."""

    def __init__(
        self,
        *,
        max_connections: int = MAX_WS_CONNECTIONS,
        send_timeout_sec: float = MAX_WS_SEND_TIMEOUT_SEC,
    ) -> None:
        self._active_connections: list[WebSocket] = []
        self._max_connections = max(1, int(max_connections))
        self._send_timeout_sec = max(0.25, float(send_timeout_sec))

    @property
    def active_count(self) -> int:
        return len(self._active_connections)

    @property
    def is_full(self) -> bool:
        return len(self._active_connections) >= self._max_connections

    async def connect(self, websocket: WebSocket) -> bool:
        if self.is_full:
            await websocket.close(code=1013, reason="Too many active WebSocket clients")
            return False
        await websocket.accept()
        if websocket not in self._active_connections:
            self._active_connections.append(websocket)
        return True

    def disconnect(self, websocket: WebSocket) -> None:
        if websocket in self._active_connections:
            self._active_connections.remove(websocket)

    async def _send_text_bounded(self, websocket: WebSocket, message_text: str) -> bool:
        try:
            await asyncio.wait_for(websocket.send_text(message_text), timeout=self._send_timeout_sec)
            return True
        except Exception as exc:
            logger.debug("Disconnecting WebSocket client after send failure: %s", type(exc).__name__)
            self.disconnect(websocket)
            return False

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
        message_text = json.dumps(envelope, ensure_ascii=False, allow_nan=False)
        return await self._send_text_bounded(websocket, message_text)

    async def broadcast_event(self, event_type: str, data: Mapping[str, Any]) -> int:
        """Broadcast a UTF-8 JSON event concurrently with per-client timeouts."""
        if not self._active_connections:
            return 0

        envelope = {
            "event": event_type,
            "emitted_at": utc_now_iso(),
            "data": dict(data),
        }
        try:
            message_text = json.dumps(envelope, ensure_ascii=False, allow_nan=False)
        except ValueError:
            logger.warning("Dropping WebSocket event '%s' containing non-finite JSON values", event_type)
            return 0

        targets = list(self._active_connections)
        results = await asyncio.gather(
            *(self._send_text_bounded(conn, message_text) for conn in targets),
            return_exceptions=True,
        )
        return sum(1 for r in results if r is True)
