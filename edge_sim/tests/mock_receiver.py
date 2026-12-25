"""Self-contained thread-safe Mock HTTP Telemetry Receiver (Python stdlib).

Enforces:
- Pydantic v2 `SensorReading` contract validation (HTTP 422 on invalid payload)
- `UNIQUE(sensor_id, seq_id)` deduplication (HTTP 409 Conflict on duplicate)
- Toggleable backend/network outage simulation (HTTP 503 Service Unavailable)
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from pydantic import ValidationError

from edge_sim.schema import SensorReading


class MockReceiverState:
    """Thread-safe in-memory ledger for received telemetry and fault simulation."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.simulate_outage: bool = False
        self.seen_keys: set[tuple[str, int]] = set()
        self.received_readings: list[SensorReading] = []
        self.duplicate_409_count: int = 0
        self.outage_503_count: int = 0
        self.invalid_422_count: int = 0


class _TelemetryRequestHandler(BaseHTTPRequestHandler):
    server_version = "MockSmartStorageReceiver/1.0"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Silence noisy per-request stderr logging during pytest runs
        return

    def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:  # noqa: N802
        state: MockReceiverState = self.server.state  # type: ignore[attr-defined]

        if self.path != "/api/readings":
            self._send_json(404, {"detail": "Not found"})
            return

        raw_cl = self.headers.get("Content-Length", "0")
        try:
            content_length = int(raw_cl)
        except ValueError:
            self._send_json(400, {"detail": "Invalid Content-Length header"})
            return
        if content_length < 0:
            self._send_json(400, {"detail": "Negative Content-Length header"})
            return
        if content_length > 1_048_576:
            self._send_json(413, {"detail": "Payload too large"})
            return
        raw_body = self.rfile.read(content_length)

        with state.lock:
            if state.simulate_outage:
                state.outage_503_count += 1
                self._send_json(503, {"detail": "Simulated backend outage"})
                return

        try:
            decoded = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            with state.lock:
                state.invalid_422_count += 1
            self._send_json(422, {"detail": f"Invalid JSON: {exc}"})
            return

        if isinstance(decoded, list):
            accepted = 0
            duplicates = 0
            for item in decoded:
                try:
                    reading = SensorReading.model_validate(item)
                except ValidationError as exc:
                    with state.lock:
                        state.invalid_422_count += 1
                    self._send_json(422, {"detail": exc.errors()})
                    return
                dedup_key = (reading.sensor_id, reading.seq_id)
                with state.lock:
                    if dedup_key in state.seen_keys:
                        state.duplicate_409_count += 1
                        duplicates += 1
                    else:
                        state.seen_keys.add(dedup_key)
                        state.received_readings.append(reading)
                        accepted += 1
            self._send_json(
                201,
                {
                    "status": "accepted",
                    "accepted": accepted,
                    "duplicates_skipped": duplicates,
                },
            )
            return

        try:
            reading = SensorReading.model_validate(decoded)
        except ValidationError as exc:
            with state.lock:
                state.invalid_422_count += 1
            self._send_json(422, {"detail": exc.errors()})
            return

        dedup_key = (reading.sensor_id, reading.seq_id)
        with state.lock:
            if dedup_key in state.seen_keys:
                state.duplicate_409_count += 1
                self._send_json(
                    409,
                    {
                        "detail": "Duplicate (sensor_id, seq_id)",
                        "sensor_id": reading.sensor_id,
                        "seq_id": reading.seq_id,
                    },
                )
                return

            state.seen_keys.add(dedup_key)
            state.received_readings.append(reading)

        self._send_json(
            201,
            {
                "status": "accepted",
                "sensor_id": reading.sensor_id,
                "seq_id": reading.seq_id,
            },
        )


class MockTelemetryServer:
    """Context-managed background HTTP receiver bound to an ephemeral localhost port."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self.state = MockReceiverState()
        self._httpd = ThreadingHTTPServer((host, port), _TelemetryRequestHandler)
        self._httpd.state = self.state  # type: ignore[attr-defined]
        bound_host, bound_port = self._httpd.server_address[:2]
        self.base_url = f"http://{bound_host}:{bound_port}"
        self.readings_url = f"{self.base_url}/api/readings"
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )

    @property
    def simulate_outage(self) -> bool:
        with self.state.lock:
            return self.state.simulate_outage

    @simulate_outage.setter
    def simulate_outage(self, value: bool) -> None:
        with self.state.lock:
            self.state.simulate_outage = value

    def start(self) -> MockTelemetryServer:
        self._thread.start()
        return self

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=3.0)

    def __enter__(self) -> MockTelemetryServer:
        return self.start()

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.stop()
