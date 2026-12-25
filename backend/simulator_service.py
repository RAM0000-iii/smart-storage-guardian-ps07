"""Non-Blocking Asyncio Live Scenario Runner for 1-Click Judge Demos.

Wired to `POST /api/simulate/scenario`. Supports:
`normal`, `humidity_creep`, `hotspot_mid`, `transient_spikes`, `sensor_disconnect`,
`sensor_stuck`, `sensor_implausible`, `wifi_outage_sync`, and `stop`.

Uses `edge_sim.generator.SiloTelemetryGenerator` when available, with a clean built-in
fallback generator so backend remains 100% self-contained.
"""

from __future__ import annotations

import asyncio
import logging
import math
import sys
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.models import SensorReadingRecord
from backend.schemas import (
    ScenarioStatusResponse,
    SensorReadingPayload,
    parse_utc_timestamp,
    utc_now_iso,
)
from backend.seed import PRIMARY_BATCH_ID, PRIMARY_WAREHOUSE_ID
from backend.ws_manager import ConnectionManager

logger = logging.getLogger("smart_storage.simulator")

PRIMARY_DEMO_SCENARIOS: tuple[str, ...] = (
    "normal",
    "humidity_creep",
    "hotspot_mid",
    "transient_spikes",
    "sensor_disconnect",
    "sensor_stuck",
    "sensor_implausible",
    "wifi_outage_sync",
)

BACKEND_DIR = Path(__file__).resolve().parent
REPO_ROOT = BACKEND_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

_EDGE_SIM_AVAILABLE = False
_SiloTelemetryGenerator: Any = None

try:
    from edge_sim.generator import SiloTelemetryGenerator as _ImportedGenerator

    _SiloTelemetryGenerator = _ImportedGenerator
    _EDGE_SIM_AVAILABLE = True
except Exception:  # pragma: no cover - fallback exercised if edge_sim absent
    _EDGE_SIM_AVAILABLE = False

IngestBatchCallback = Callable[[list[SensorReadingPayload]], Awaitable[dict[str, Any]]]


def get_edge_sim_status(
    *,
    scenario_running: bool = False,
    hardware_lease_active: bool = False,
    hardware_lease_remaining_sec: float = 0.0,
) -> dict[str, Any]:
    if hardware_lease_active:
        mode = "paused_hardware_priority"
    elif scenario_running:
        mode = "edge_sim_generator" if _EDGE_SIM_AVAILABLE else "builtin_fallback_generator"
    else:
        mode = "idle"
    return {
        "edge_sim_active": bool(scenario_running and not hardware_lease_active),
        "edge_sim_available": _EDGE_SIM_AVAILABLE,
        "hardware_lease_active": hardware_lease_active,
        "hardware_lease_remaining_sec": round(max(0.0, hardware_lease_remaining_sec), 1),
        "mode": mode,
    }


def _attach_probe_temp(payload: SensorReadingPayload, scenario: str, step_idx: int) -> SensorReadingPayload:
    """Populate realistic `grain_probe_temp_c` for valid readings if not already provided."""
    if payload.grain_probe_temp_c is not None:
        return payload
    if payload.sensor_status != "ok" or payload.temperature_c is None:
        return payload
    if scenario == "hotspot_mid" and payload.zone_id == "ZONE-MID":
        extra = 1.6 + min(2.8, step_idx * 0.18)
    else:
        extra = 0.35
    return payload.model_copy(update={"grain_probe_temp_c": round(payload.temperature_c + extra, 2)})


class _FallbackCycleGenerator:
    """Lightweight deterministic fallback 3-zone cycle generator if `edge_sim` is absent."""

    _ZONES = (
        ("ZONE-UPPER", "VSIM-ESP32-U1", 28.4, 61.0, 435.0),
        ("ZONE-MID", "VSIM-ESP32-M1", 27.3, 63.5, 455.0),
        ("ZONE-LOWER", "VSIM-ESP32-L1", 26.5, 65.2, 475.0),
    )

    def __init__(
        self,
        *,
        scenario: str,
        start_time: datetime,
        step_seconds: int,
        seq_next: Callable[[str], int],
        outage_start_cycle: int,
        outage_duration_cycles: int,
    ) -> None:
        self.scenario = scenario
        self.start_time = start_time
        self.step_seconds = step_seconds
        self._seq_next = seq_next
        self.outage_start_cycle = outage_start_cycle
        self.outage_duration_cycles = outage_duration_cycles
        self._idx = 0

    def next_cycle_payloads(self) -> tuple[bool, list[SensorReadingPayload]]:
        idx = self._idx
        self._idx += 1
        ts = utc_now_iso(self.start_time + timedelta(seconds=idx * self.step_seconds))
        online = True
        if self.scenario == "wifi_outage_sync":
            if self.outage_start_cycle <= idx < self.outage_start_cycle + self.outage_duration_cycles:
                online = False

        progress = min(1.0, (idx + 1) / 24.0)
        items: list[SensorReadingPayload] = []
        for zone_id, sensor_id, base_t, base_rh, base_gas in self._ZONES:
            wave = math.sin((idx * self.step_seconds / 3600.0) * (2.0 * math.pi / 24.0))
            temp_c: float | None = round(base_t + 0.8 * wave, 1)
            rh_pct: float | None = round(base_rh - 1.5 * wave, 1)
            probe_c: float | None = round(float(temp_c) + 0.35, 1)
            gas_ppm: float | None = round(base_gas + 6.0 * wave, 1)
            status = "ok"

            if self.scenario == "humidity_creep":
                rh_pct = round(min(94.0, float(rh_pct) + 21.5 * progress), 1)
                temp_c = round(float(temp_c) - 0.6 * progress, 1)
                probe_c = round(float(temp_c) + 0.4, 1)
                gas_ppm = round(float(gas_ppm) + 110.0 * progress, 1)
            elif self.scenario == "hotspot_mid" and zone_id == "ZONE-MID":
                temp_c = round(float(temp_c) + 5.6 + 2.0 * progress, 1)
                probe_c = round(float(temp_c) + 2.4 + 1.2 * progress, 1)
                rh_pct = round(min(92.0, float(rh_pct) + 6.5 * progress), 1)
                gas_ppm = round(float(gas_ppm) + 290.0, 1)
            elif self.scenario == "transient_spikes" and idx in (2, 7, 13, 19):
                if zone_id in ("ZONE-UPPER", "ZONE-LOWER"):
                    temp_c = round(float(temp_c) + 3.0, 1)
                    rh_pct = round(min(93.0, float(rh_pct) + 15.5), 1)
            elif self.scenario == "sensor_disconnect" and zone_id == "ZONE-MID":
                temp_c, rh_pct, probe_c, gas_ppm, status = None, None, None, None, "offline"
            elif self.scenario == "sensor_stuck" and zone_id == "ZONE-UPPER":
                temp_c, rh_pct, probe_c, gas_ppm, status = 28.4, 61.0, 28.7, 435.0, "stuck"
            elif self.scenario == "sensor_implausible" and zone_id == "ZONE-LOWER":
                temp_c = 145.0 if idx % 2 == 0 else -40.0
                probe_c = temp_c
                status = "implausible"

            items.append(
                SensorReadingPayload(
                    seq_id=self._seq_next(sensor_id),
                    warehouse_id=PRIMARY_WAREHOUSE_ID,
                    zone_id=zone_id,  # type: ignore[arg-type]
                    batch_id=PRIMARY_BATCH_ID,
                    sensor_id=sensor_id,
                    timestamp=ts,
                    temperature_c=temp_c,
                    humidity_pct=rh_pct,
                    grain_probe_temp_c=probe_c,
                    gas_proxy_ppm=gas_ppm,
                    grain_moisture_measured=None,
                    source_mode="virtual_silo",
                    buffered_offline=False,
                    sensor_status=status,  # type: ignore[arg-type]
                )
            )
        return online, items


class ScenarioSimulatorManager:
    """Lifecycle-managed background scenario streamer with clean cancellation and queue replay."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session],
        ws_manager: ConnectionManager,
        ingest_callback: IngestBatchCallback,
        on_finish: Callable[[], None] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._ws_manager = ws_manager
        self._ingest_callback = ingest_callback
        self._on_finish = on_finish
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._scenario: str | None = None
        self._steps_completed = 0
        self._total_steps = 0
        self._speed_sec: float | None = None
        self._offline_queue_depth = 0
        self._lease_overridden = False
        self._last_message = "Idle — ready for live scenario trigger."

    def get_status(self) -> ScenarioStatusResponse:
        running = self._task is not None and not self._task.done()
        return ScenarioStatusResponse(
            running=running,
            scenario=self._scenario,
            steps_completed=self._steps_completed,
            total_steps=self._total_steps,
            speed_sec=self._speed_sec,
            offline_queue_depth=self._offline_queue_depth,
            lease_overridden=bool(running and self._lease_overridden),
            suppressed_by_hardware_lease=False,
            message=self._last_message,
        )

    async def stop(self, *, message: str | None = None) -> ScenarioStatusResponse:
        """Cancel any active scenario task cleanly without leaving dangling coroutines."""
        async with self._lock:
            await self._cancel_locked()
            self._scenario = None
            self._offline_queue_depth = 0
            self._lease_overridden = False
            self._last_message = message or "Simulation stopped by user/system."
            status = self.get_status()

        await self._ws_manager.broadcast_event("scenario_status", status.model_dump(mode="json"))
        return status

    async def pause_for_hardware(self) -> ScenarioStatusResponse | None:
        """Immediately halt any active background scenario when live ESP32 hardware arrives."""
        status_to_broadcast: ScenarioStatusResponse | None = None
        async with self._lock:
            was_running = self._task is not None and not self._task.done()
            if was_running:
                await self._cancel_locked()
                self._scenario = None
                self._offline_queue_depth = 0
                self._lease_overridden = False
                self._last_message = "Paused automatically — live ESP32 hardware telemetry active."
                status_to_broadcast = self.get_status()

        if status_to_broadcast is not None:
            await self._ws_manager.broadcast_event(
                "scenario_status", status_to_broadcast.model_dump(mode="json")
            )
        return status_to_broadcast

    async def _cancel_locked(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                logger.warning("Ignoring prior scenario task error during cancel: %s", type(exc).__name__)
        self._task = None

    def _load_starting_state(self, steps: int, step_seconds: int) -> tuple[dict[str, int], datetime]:
        """Fetch monotonic `MAX(seq_id)` per sensor for PRIMARY_BATCH_ID and non-rewinding UTC start timestamp."""
        seq_map: dict[str, int] = {}
        now_utc = datetime.now(timezone.utc).replace(microsecond=0)
        latest_safe_start = now_utc - timedelta(seconds=max(0, (steps - 1) * step_seconds))
        default_start = now_utc - timedelta(seconds=steps * step_seconds)

        with self._session_factory() as db:
            rows = db.execute(
                select(SensorReadingRecord.sensor_id, func.max(SensorReadingRecord.seq_id)).group_by(
                    SensorReadingRecord.sensor_id
                )
            ).all()
            for sensor_id, max_seq in rows:
                seq_map[str(sensor_id)] = int(max_seq or 0)

            max_ts_str = db.execute(
                select(func.max(SensorReadingRecord.timestamp)).where(
                    SensorReadingRecord.batch_id == PRIMARY_BATCH_ID,
                    SensorReadingRecord.source_mode == "virtual_silo",
                )
            ).scalar_one_or_none()

        if max_ts_str:
            try:
                latest_dt = parse_utc_timestamp(str(max_ts_str))
                # Always advance strictly forward past the previous virtual run's last timestamp
                # so Run 2 is never hidden behind Run 1 in timestamp DESC queries.
                next_dt = latest_dt + timedelta(seconds=step_seconds)
                if next_dt > now_utc:
                    return seq_map, now_utc
                return seq_map, max(next_dt, min(default_start, latest_safe_start))
            except ValueError:
                pass

        return seq_map, min(default_start, latest_safe_start)

    async def start_scenario(
        self,
        *,
        scenario: str,
        speed_sec: float = 0.6,
        steps: int = 24,
        lease_overridden: bool = False,
    ) -> ScenarioStatusResponse:
        """Cancel any prior task and launch a non-blocking live scenario stream."""
        if scenario == "stop":
            return await self.stop()

        if scenario not in PRIMARY_DEMO_SCENARIOS:
            raise ValueError(f"Unsupported scenario: {scenario!r}")

        async with self._lock:
            await self._cancel_locked()
            self._scenario = scenario
            self._steps_completed = 0
            self._total_steps = steps
            self._speed_sec = speed_sec
            self._offline_queue_depth = 0
            self._lease_overridden = lease_overridden
            override_note = " (ESP32 hardware lease paused for demo)" if lease_overridden else ""
            self._last_message = f"Streaming live scenario '{scenario}' ({steps} steps @ {speed_sec:.2f}s){override_note}."
            self._task = asyncio.create_task(
                self._run_loop(scenario=scenario, speed_sec=speed_sec, steps=steps),
                name=f"guardian-scenario-{scenario}",
            )
            status = self.get_status()

        await self._ws_manager.broadcast_event("scenario_status", status.model_dump(mode="json"))
        return status

    async def _run_loop(self, *, scenario: str, speed_sec: float, steps: int) -> None:
        step_seconds = 300
        seq_counters, start_time = self._load_starting_state(steps=steps, step_seconds=step_seconds)

        def _next_seq(sensor_id: str) -> int:
            nxt = seq_counters.get(sensor_id, 0) + 1
            seq_counters[sensor_id] = nxt
            return nxt

        outage_start = max(1, steps // 4)
        outage_duration = max(2, steps // 3)

        if _EDGE_SIM_AVAILABLE:
            edge_gen = _SiloTelemetryGenerator(
                scenario=scenario,
                seed=42,
                warehouse_id=PRIMARY_WAREHOUSE_ID,
                batch_id=PRIMARY_BATCH_ID,
                source_mode="virtual_silo",
                start_time=start_time,
                step_seconds=step_seconds,
                real_time_timestamps=False,
                seq_id_provider=_next_seq,
                outage_start_cycle=outage_start,
                outage_duration_cycles=outage_duration,
            )
            fallback_gen = None
        else:
            edge_gen = None
            fallback_gen = _FallbackCycleGenerator(
                scenario=scenario,
                start_time=start_time,
                step_seconds=step_seconds,
                seq_next=_next_seq,
                outage_start_cycle=outage_start,
                outage_duration_cycles=outage_duration,
            )

        offline_buffer: list[SensorReadingPayload] = []

        try:
            for step_idx in range(steps):
                if edge_gen is not None:
                    cycle = edge_gen.next_cycle()
                    online = bool(cycle.transport_online)
                    cycle_payloads = [
                        _attach_probe_temp(
                            SensorReadingPayload.model_validate(item.reading.model_dump(mode="json")),
                            scenario,
                            step_idx,
                        )
                        for item in cycle.items
                    ]
                else:
                    assert fallback_gen is not None
                    online, cycle_payloads = fallback_gen.next_cycle_payloads()

                if not online:
                    for item in cycle_payloads:
                        offline_buffer.append(item.model_copy(update={"buffered_offline": True}))
                    self._offline_queue_depth = len(offline_buffer)
                    self._steps_completed = step_idx + 1
                    self._last_message = (
                        f"Wi-Fi outage active — buffered {self._offline_queue_depth} readings locally."
                    )
                    await self._ws_manager.broadcast_event(
                        "wifi_outage_buffering",
                        {
                            "scenario": scenario,
                            "step": self._steps_completed,
                            "total_steps": steps,
                            "offline_queue_depth": self._offline_queue_depth,
                        },
                    )
                else:
                    to_ingest: list[SensorReadingPayload] = []
                    if offline_buffer:
                        to_ingest.extend(offline_buffer)
                        offline_buffer.clear()
                        self._offline_queue_depth = 0
                    to_ingest.extend(cycle_payloads)

                    await self._ingest_callback(to_ingest)
                    self._steps_completed = step_idx + 1
                    self._last_message = (
                        f"Scenario '{scenario}' step {self._steps_completed}/{steps} processed."
                    )

                if step_idx + 1 < steps:
                    await asyncio.sleep(speed_sec)

            # Final flush if an outage reached the very last step
            if offline_buffer:
                await self._ingest_callback(list(offline_buffer))
                offline_buffer.clear()
                self._offline_queue_depth = 0

            self._lease_overridden = False
            self._scenario = None
            if self._on_finish is not None:
                self._on_finish()
            self._last_message = f"Completed scenario '{scenario}' ({steps}/{steps} steps)."
            await self._ws_manager.broadcast_event(
                "scenario_status",
                {
                    "running": False,
                    "scenario": scenario,
                    "steps_completed": self._steps_completed,
                    "total_steps": steps,
                    "speed_sec": speed_sec,
                    "offline_queue_depth": 0,
                    "lease_overridden": False,
                    "suppressed_by_hardware_lease": False,
                    "message": self._last_message,
                },
            )
        except asyncio.CancelledError:
            raise
        except Exception:  # pragma: no cover - defensive runtime guard
            logger.exception("Background scenario '%s' halted on internal error", scenario)
            self._lease_overridden = False
            self._scenario = None
            if self._on_finish is not None:
                self._on_finish()
            self._last_message = (
                f"Scenario '{scenario}' paused due to an internal telemetry error. Check server logs."
            )
            await self._ws_manager.broadcast_event(
                "scenario_status",
                {
                    "running": False,
                    "scenario": scenario,
                    "steps_completed": self._steps_completed,
                    "total_steps": steps,
                    "speed_sec": speed_sec,
                    "offline_queue_depth": self._offline_queue_depth,
                    "lease_overridden": False,
                    "suppressed_by_hardware_lease": False,
                    "message": self._last_message,
                },
            )
