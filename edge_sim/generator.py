"""Deterministic 3-Zone Grain Silo Telemetry Generator (Single Source of Truth).

Drives BOTH offline 14-day CSV dataset generation (for Member 2 ML benchmarking)
and live/dry-run streaming telemetry (for Member 3 Backend & Member 4 Dashboard).
"""

from __future__ import annotations

import csv
import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterator

from edge_sim.schema import (
    CONTRACT_FIELDS,
    SCENARIO_NAMES,
    SensorId,
    SensorReading,
    SensorStatus,
    SourceMode,
    ZoneId,
    utc_now_iso,
)

ZONE_CONFIGS: tuple[dict[str, object], ...] = (
    {
        "zone_id": "ZONE-UPPER",
        "sensor_id": "VSIM-ESP32-U1",
        "base_temp_c": 28.2,
        "diurnal_temp_amp_c": 2.5,
        "phase_lag_hours": 0.0,
        "base_humidity_pct": 60.8,
        "diurnal_humidity_amp_pct": 4.4,
        "base_gas_ppm": 430.0,
    },
    {
        "zone_id": "ZONE-MID",
        "sensor_id": "VSIM-ESP32-M1",
        "base_temp_c": 27.3,
        "diurnal_temp_amp_c": 1.0,
        "phase_lag_hours": 3.0,
        "base_humidity_pct": 63.4,
        "diurnal_humidity_amp_pct": 1.8,
        "base_gas_ppm": 455.0,
    },
    {
        "zone_id": "ZONE-LOWER",
        "sensor_id": "VSIM-ESP32-L1",
        "base_temp_c": 26.4,
        "diurnal_temp_amp_c": 1.2,
        "phase_lag_hours": 1.5,
        "base_humidity_pct": 65.1,
        "diurnal_humidity_amp_pct": 2.2,
        "base_gas_ppm": 475.0,
    },
)

CSV_BENCHMARK_COLUMNS: tuple[str, ...] = (*CONTRACT_FIELDS, "scenario_label")


def compute_dew_point_c(temperature_c: float, humidity_pct: float) -> float:
    """Alduchov-Eskridge Magnus-Tetens dew-point approximation in Celsius."""
    safe_temp = max(-100.0, float(temperature_c))
    clamped_rh = max(1.0, min(100.0, float(humidity_pct)))
    alpha = (17.625 * safe_temp) / (243.04 + safe_temp) + math.log(clamped_rh / 100.0)
    denom = max(1e-6, 17.625 - alpha)
    return (243.04 * alpha) / denom


@dataclass(frozen=True)
class LabeledReading:
    """Validated SensorReading paired with ground-truth scenario_label for CSV benchmarking."""

    reading: SensorReading
    scenario_label: str


@dataclass(frozen=True)
class SimulationCycle:
    """One chronological emission tick across all 3 silo zones."""

    cycle_index: int
    timestamp: str
    items: tuple[LabeledReading, ...]
    transport_online: bool = True


class SiloTelemetryGenerator:
    """Seeded 3-zone paddy warehouse physics & fault-injection simulator."""

    def __init__(
        self,
        scenario: str = "normal",
        *,
        seed: int = 42,
        warehouse_id: str = "TS-DEMO-01",
        batch_id: str = "PADDY-2026-01",
        source_mode: SourceMode = "virtual_silo",
        start_time: datetime | None = None,
        step_seconds: int = 300,
        real_time_timestamps: bool = False,
        seq_id_provider: Callable[[SensorId], int] | None = None,
        outage_start_cycle: int = 4,
        outage_duration_cycles: int = 6,
    ) -> None:
        if scenario not in SCENARIO_NAMES:
            raise ValueError(f"Unknown scenario '{scenario}'. Valid choices: {SCENARIO_NAMES}")
        if step_seconds <= 0:
            raise ValueError("step_seconds must be > 0.")

        self.scenario = scenario
        self.seed = seed
        self.warehouse_id = warehouse_id
        self.batch_id = batch_id
        self.source_mode: SourceMode = source_mode
        self.step_seconds = step_seconds
        self.real_time_timestamps = real_time_timestamps
        self.outage_start_cycle = outage_start_cycle
        self.outage_duration_cycles = outage_duration_cycles

        default_start = datetime(2026, 12, 2, 0, 0, 0, tzinfo=timezone.utc)
        if start_time is not None:
            if start_time.tzinfo is None:
                raise ValueError("start_time must be timezone-aware (UTC).")
            self.start_time = start_time.astimezone(timezone.utc)
        else:
            self.start_time = default_start

        self._rng = random.Random(seed)
        self._cycle_index = 0
        self._local_seq: dict[str, int] = {}
        self._seq_id_provider = seq_id_provider
        self._stuck_cache: dict[str, tuple[float, float, float]] = {}

        # Precompute 20 deterministic door-opening gust start indices for transient_spikes
        # and mixed_14day_benchmark (Days 4-5 = hours 72..120).
        self._benchmark_gust_starts_hours: tuple[float, ...] = tuple(
            73.0 + i * 2.3 for i in range(20)
        )
        # Standalone transient_spikes: 20 brief gusts starting at cycles 1, 4, 7, ..., 58.
        self._standalone_gust_cycles: frozenset[int] = frozenset(1 + i * 3 for i in range(20))

    def _next_seq(self, sensor_id: SensorId) -> int:
        if self._seq_id_provider is not None:
            return self._seq_id_provider(sensor_id)
        nxt = self._local_seq.get(sensor_id, 0) + 1
        self._local_seq[sensor_id] = nxt
        return nxt

    def _base_environment(
        self,
        cfg: dict[str, object],
        sim_hours: float,
    ) -> tuple[float, float, float]:
        """Compute baseline diurnal temperature, relative humidity, and VOC/CO2 gas proxy."""
        base_temp = float(cfg["base_temp_c"])
        temp_amp = float(cfg["diurnal_temp_amp_c"])
        lag = float(cfg["phase_lag_hours"])
        base_rh = float(cfg["base_humidity_pct"])
        rh_amp = float(cfg["diurnal_humidity_amp_pct"])
        base_gas = float(cfg["base_gas_ppm"])

        hour_utc = (self.start_time.hour + self.start_time.minute / 60.0 + sim_hours) % 24.0
        # Peak ambient heat ~09:00 UTC (14:30 IST)
        diurnal = math.sin(2.0 * math.pi * (hour_utc - 3.0 - lag) / 24.0)

        temp_c = base_temp + temp_amp * diurnal + self._rng.gauss(0.0, 0.08)
        # Relative humidity naturally dips slightly when ambient air warms during afternoon
        humidity_pct = base_rh - rh_amp * diurnal + self._rng.gauss(0.0, 0.25)
        gas_ppm = base_gas + 12.0 * math.sin(2.0 * math.pi * sim_hours / 24.0) + self._rng.gauss(0.0, 3.2)
        return temp_c, humidity_pct, gas_ppm

    def _resolve_benchmark_regime(self, elapsed_hours: float) -> tuple[str, float]:
        """Map elapsed hours in the 14-day (336h) benchmark to (active_regime, progress 0..1)."""
        if elapsed_hours < 72.0:
            return "normal", 0.0

        # Days 4-5 (72h..120h): check 20 brief door-opening gusts (each 10 min = 0.1667h)
        if elapsed_hours < 120.0:
            gust_duration_h = max(2 * self.step_seconds / 3600.0, 10.0 / 60.0)
            for gust_start in self._benchmark_gust_starts_hours:
                if gust_start <= elapsed_hours < gust_start + gust_duration_h:
                    frac = (elapsed_hours - gust_start) / gust_duration_h
                    return "transient_spikes", frac
            return "normal", 0.0

        # Days 6-8.5 (120h..180h): 60-hour monsoon humidity creep
        if elapsed_hours < 180.0:
            return "humidity_creep", min(1.0, (elapsed_hours - 120.0) / 50.0)
        if elapsed_hours < 192.0:
            return "normal", 0.0

        # Days 9-11.5 (192h..252h): localized self-heating hotspot in ZONE-MID
        if elapsed_hours < 252.0:
            return "hotspot_mid", min(1.0, (elapsed_hours - 192.0) / 36.0)
        if elapsed_hours < 264.0:
            return "normal", 0.0

        # Day 12a (264h..276h): sensor disconnect in ZONE-MID
        if elapsed_hours < 276.0:
            return "sensor_disconnect", 1.0
        if elapsed_hours < 282.0:
            return "normal", 0.0

        # Day 12b-13a (282h..294h): stuck sensor in ZONE-UPPER
        if elapsed_hours < 294.0:
            return "sensor_stuck", 1.0
        if elapsed_hours < 300.0:
            return "normal", 0.0

        # Day 13b (300h..306h): implausible rail-glitch spikes
        if elapsed_hours < 306.0:
            return "sensor_implausible", 1.0

        # Final recovery baseline through Day 14 (306h..336h)
        return "normal", 0.0

    def next_cycle(self) -> SimulationCycle:
        """Advance simulator by one tick and return validated 3-zone readings."""
        idx = self._cycle_index
        self._cycle_index += 1

        elapsed_seconds = idx * self.step_seconds
        elapsed_hours = elapsed_seconds / 3600.0

        if self.real_time_timestamps:
            ts_str = utc_now_iso()
            # Keep diurnal drift realistic even when streaming at 2s demo cadence
            physics_hours = idx * (5.0 / 60.0)
        else:
            ts_dt = self.start_time + timedelta(seconds=elapsed_seconds)
            ts_str = utc_now_iso(ts_dt)
            physics_hours = elapsed_hours

        transport_online = True
        if self.scenario == "mixed_14day_benchmark":
            active_regime, progress = self._resolve_benchmark_regime(elapsed_hours)
        elif self.scenario == "wifi_outage_sync":
            active_regime = "normal"
            progress = 0.0
            if (
                self.outage_start_cycle
                <= idx
                < self.outage_start_cycle + self.outage_duration_cycles
            ):
                transport_online = False
        elif self.scenario == "humidity_creep":
            active_regime = "humidity_creep"
            progress = min(1.0, (idx + 1) / 24.0)
        elif self.scenario == "hotspot_mid":
            active_regime = "hotspot_mid"
            progress = min(1.0, idx / 16.0)
        elif self.scenario == "transient_spikes":
            if idx in self._standalone_gust_cycles:
                active_regime = "transient_spikes"
                progress = 0.0
            else:
                active_regime = "normal"
                progress = 0.0
        else:
            active_regime = self.scenario
            progress = 1.0

        if active_regime != "sensor_stuck":
            # Reset stuck cache once a stuck fault window ends so future fault windows latch fresh values.
            self._stuck_cache.clear()

        labeled_items: list[LabeledReading] = []

        for cfg in ZONE_CONFIGS:
            zone_id: ZoneId = cfg["zone_id"]  # type: ignore[assignment]
            sensor_id: SensorId = cfg["sensor_id"]  # type: ignore[assignment]

            temp_c, humidity_pct, gas_ppm = self._base_environment(cfg, physics_hours)
            status: SensorStatus = "ok"
            row_label = active_regime if self.scenario != "wifi_outage_sync" else "wifi_outage_sync"

            if active_regime == "humidity_creep":
                # Smooth monsoon moisture ingress: RH rises up to ~85-87%, shrinking dew-point margin < 2C.
                zone_factor = 1.08 if zone_id == "ZONE-LOWER" else (1.0 if zone_id == "ZONE-MID" else 0.96)
                humidity_pct = min(96.0, humidity_pct + (21.5 * progress * zone_factor))
                temp_c -= 0.7 * progress
                gas_ppm += 115.0 * (progress**1.4)

            elif active_regime == "hotspot_mid":
                # Localized self-heating pocket in ZONE-MID: guarantee delta-T > 4.0C vs Upper/Lower.
                if zone_id == "ZONE-MID":
                    heating_boost = 5.4 + 2.1 * progress
                    temp_c += heating_boost
                    humidity_pct = min(94.0, humidity_pct + 7.5 * (0.4 + 0.6 * progress))
                    gas_ppm += 280.0 + 180.0 * progress
                elif zone_id == "ZONE-UPPER":
                    # Subtle convective plume warming/moisture migration into upper headspace
                    temp_c += 0.4 * progress
                    humidity_pct = min(92.0, humidity_pct + 2.8 * progress)
                    gas_ppm += 65.0 * progress

            elif active_regime == "transient_spikes":
                # Brief warehouse door-opening gust affecting exposed outer zones cleanly
                envelope = 1.0 - 0.35 * progress
                if zone_id in ("ZONE-LOWER", "ZONE-UPPER"):
                    temp_c += 3.1 * envelope
                    humidity_pct = min(95.0, humidity_pct + 16.5 * envelope)
                    gas_ppm += 35.0 * envelope
                else:
                    temp_c += 0.8 * envelope
                    humidity_pct = min(92.0, humidity_pct + 5.0 * envelope)

            elif active_regime == "sensor_disconnect":
                if zone_id == "ZONE-MID":
                    reading = SensorReading(
                        seq_id=self._next_seq(sensor_id),
                        warehouse_id=self.warehouse_id,
                        zone_id=zone_id,
                        batch_id=self.batch_id,
                        sensor_id=sensor_id,
                        timestamp=ts_str,
                        temperature_c=None,
                        humidity_pct=None,
                        gas_proxy_ppm=None,
                        grain_moisture_measured=None,
                        source_mode=self.source_mode,
                        buffered_offline=False,
                        sensor_status="offline",
                    )
                    labeled_items.append(LabeledReading(reading=reading, scenario_label="sensor_disconnect"))
                    continue
                if self.scenario == "mixed_14day_benchmark":
                    row_label = "normal"

            elif active_regime == "sensor_stuck":
                if zone_id == "ZONE-UPPER":
                    if sensor_id not in self._stuck_cache:
                        self._stuck_cache[sensor_id] = (
                            round(temp_c, 1),
                            round(max(0.0, min(100.0, humidity_pct)), 1),
                            round(max(0.0, gas_ppm), 1),
                        )
                    frozen_t, frozen_h, frozen_g = self._stuck_cache[sensor_id]
                    reading = SensorReading(
                        seq_id=self._next_seq(sensor_id),
                        warehouse_id=self.warehouse_id,
                        zone_id=zone_id,
                        batch_id=self.batch_id,
                        sensor_id=sensor_id,
                        timestamp=ts_str,
                        temperature_c=frozen_t,
                        humidity_pct=frozen_h,
                        gas_proxy_ppm=frozen_g,
                        grain_moisture_measured=None,
                        source_mode=self.source_mode,
                        buffered_offline=False,
                        sensor_status="stuck",
                    )
                    labeled_items.append(LabeledReading(reading=reading, scenario_label="sensor_stuck"))
                    continue
                if self.scenario == "mixed_14day_benchmark":
                    row_label = "normal"

            elif active_regime == "sensor_implausible":
                if zone_id == "ZONE-LOWER":
                    # Alternate deterministic high/low rail hardware faults (never clamped to 0.0!)
                    glitch_temp = 145.0 if (idx % 2 == 0) else -40.0
                    glitch_rh = 118.5 if (idx % 3 == 0) else round(max(0.0, min(100.0, humidity_pct)), 1)
                    reading = SensorReading(
                        seq_id=self._next_seq(sensor_id),
                        warehouse_id=self.warehouse_id,
                        zone_id=zone_id,
                        batch_id=self.batch_id,
                        sensor_id=sensor_id,
                        timestamp=ts_str,
                        temperature_c=glitch_temp,
                        humidity_pct=glitch_rh,
                        gas_proxy_ppm=round(max(0.0, gas_ppm), 1),
                        grain_moisture_measured=None,
                        source_mode=self.source_mode,
                        buffered_offline=False,
                        sensor_status="implausible",
                    )
                    labeled_items.append(LabeledReading(reading=reading, scenario_label="sensor_implausible"))
                    continue
                if self.scenario == "mixed_14day_benchmark":
                    row_label = "normal"

            reading = SensorReading(
                seq_id=self._next_seq(sensor_id),
                warehouse_id=self.warehouse_id,
                zone_id=zone_id,
                batch_id=self.batch_id,
                sensor_id=sensor_id,
                timestamp=ts_str,
                temperature_c=round(temp_c, 1),
                humidity_pct=round(max(0.0, min(100.0, humidity_pct)), 1),
                gas_proxy_ppm=round(max(0.0, gas_ppm), 1),
                grain_moisture_measured=None,
                source_mode=self.source_mode,
                buffered_offline=False,
                sensor_status=status,
            )
            labeled_items.append(LabeledReading(reading=reading, scenario_label=row_label))

        return SimulationCycle(
            cycle_index=idx,
            timestamp=ts_str,
            items=tuple(labeled_items),
            transport_online=transport_online,
        )

    def iter_cycles(self, count: int | None = None) -> Iterator[SimulationCycle]:
        """Yield `count` simulation cycles (or stream indefinitely when count is None)."""
        emitted = 0
        while count is None or emitted < count:
            yield self.next_cycle()
            emitted += 1


def export_benchmark_csv(
    output_path: Path,
    *,
    days: int = 14,
    step_seconds: int = 300,
    seed: int = 42,
    scenario: str = "mixed_14day_benchmark",
) -> int:
    """Export chronological 14-day benchmark CSV for Member 2 with ground-truth scenario_label."""
    if days <= 0:
        raise ValueError("days must be >= 1.")
    if step_seconds <= 0:
        raise ValueError("step_seconds must be >= 1.")
    total_cycles = math.ceil((days * 24 * 3600) / step_seconds)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    gen = SiloTelemetryGenerator(
        scenario=scenario,
        seed=seed,
        step_seconds=step_seconds,
        real_time_timestamps=False,
    )

    rows_written = 0
    with output_path.open("w", encoding="utf-8", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=list(CSV_BENCHMARK_COLUMNS))
        writer.writeheader()
        for cycle in gen.iter_cycles(total_cycles):
            for item in cycle.items:
                payload = item.reading.model_dump(mode="json")
                row = {
                    field: ("" if payload[field] is None else payload[field])
                    for field in CONTRACT_FIELDS
                }
                row["scenario_label"] = item.scenario_label
                writer.writerow(row)
                rows_written += 1

    return rows_written
