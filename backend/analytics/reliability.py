"""Item 14: Sensor Reliability Scoring, 6-Mode Fault Taxonomy & Quarantine Engine.

Detects:
- `FLATLINE`
- `OUT_OF_RANGE`
- `SPIKE_ANOMALY`
- `DROPOUT/OFFLINE`
- `EXCESSIVE_NOISE`
- `CROSS_SENSOR_DRIFT`

Tracks per-sensor Uptime %, Packet Delivery Rate %, Completeness %, Fault Count, and
`reliability_score` (0-100). Quarantines faulty frames so downstream risk scoring and ARIMA
never raise false grain-spoilage alerts on broken hardware.
"""

from __future__ import annotations

import math
import os
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

HARDWARE_MODES = frozenset({"esp32_hardware", "wokwi_esp32"})


@dataclass(slots=True)
class _SensorTelemetryStats:
    sensor_id: str
    zone_id: str
    first_seq_id: int | None = None
    max_seq_id: int | None = None
    packets_received: int = 0
    valid_packets: int = 0
    complete_fields_count: int = 0
    expected_fields_count: int = 0
    fault_count: int = 0
    last_timestamp: str | None = None
    last_fault_code: str | None = None
    has_probe_channel: bool = False
    recent_valid_temps: deque[float] = field(default_factory=lambda: deque(maxlen=12))
    recent_valid_rhs: deque[float] = field(default_factory=lambda: deque(maxlen=12))


@dataclass(frozen=True, slots=True)
class SensorReliabilityReport:
    """Per-reading reliability & fault quarantine outcome."""

    sensor_id: str
    zone_id: str
    detected_faults: tuple[str, ...]
    primary_fault: str | None
    is_quarantined: bool
    uptime_pct: float
    packet_delivery_rate_pct: float
    completeness_pct: float
    fault_count: int
    reliability_score: float


def _parse_iso_dt(ts: str) -> datetime:
    norm = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
    dt = datetime.fromisoformat(norm)
    return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def detect_fault_taxonomy(
    *,
    temp_c: float | None,
    rh_pct: float | None,
    probe_temp_c: float | None = None,
    gas_ppm: float | None = None,
    sensor_status: str = "ok",
    source_mode: str = "virtual_silo",
    recent_valid_temps: Sequence[float] = (),
    recent_valid_rhs: Sequence[float] = (),
    dt_seconds: float | None = None,
    colocated_peer_temp_c: float | None = None,
) -> list[str]:
    """Evaluate all 6 physical fault modes in priority order."""
    faults: list[str] = []
    status = str(sensor_status or "ok").lower()
    strict_hw = os.getenv("STRICT_HARDWARE_FAULT_DETECTORS", "false").strip().lower() in {"1", "true", "yes"}
    skip_statistical = (source_mode == "wokwi_esp32") or (source_mode == "esp32_hardware" and not strict_hw)

    # 1. DROPOUT/OFFLINE
    if status == "offline" or temp_c is None or rh_pct is None:
        faults.append("DROPOUT/OFFLINE")
        return faults

    try:
        t_val = float(temp_c)
        h_val = float(rh_pct)
    except (TypeError, ValueError):
        faults.append("DROPOUT/OFFLINE")
        return faults

    if not (math.isfinite(t_val) and math.isfinite(h_val)):
        faults.append("DROPOUT/OFFLINE")
        return faults

    # 2. OUT_OF_RANGE (air [-10, 60]°C, RH [5, 100]%, probe [-10, 70]°C / -127°C sentinel, gas [0, 10000] ppm)
    if status == "implausible" or not (-10.0 <= t_val <= 60.0) or not (5.0 <= h_val <= 100.0):
        faults.append("OUT_OF_RANGE")
    if probe_temp_c is not None:
        try:
            p_val = float(probe_temp_c)
            if not math.isfinite(p_val) or not (-10.0 <= p_val <= 70.0):
                if "OUT_OF_RANGE" not in faults:
                    faults.append("OUT_OF_RANGE")
        except (TypeError, ValueError):
            if "OUT_OF_RANGE" not in faults:
                faults.append("OUT_OF_RANGE")
    if gas_ppm is not None:
        try:
            g_val = float(gas_ppm)
            if not math.isfinite(g_val) or not (0.0 <= g_val <= 10000.0):
                if "OUT_OF_RANGE" not in faults:
                    faults.append("OUT_OF_RANGE")
        except (TypeError, ValueError):
            if "OUT_OF_RANGE" not in faults:
                faults.append("OUT_OF_RANGE")

    if "OUT_OF_RANGE" in faults:
        return faults

    # 3. FLATLINE (explicit stuck status, or 0-variance across >=5 consecutive samples)
    if status == "stuck":
        faults.append("FLATLINE")
    elif not skip_statistical and len(recent_valid_temps) >= 4 and len(recent_valid_rhs) >= 4:
        win_t = [*list(recent_valid_temps)[-4:], t_val]
        win_h = [*list(recent_valid_rhs)[-4:], h_val]
        if (max(win_t) - min(win_t) <= 1e-4) and (max(win_h) - min(win_h) <= 1e-4):
            faults.append("FLATLINE")

    # 4. SPIKE_ANOMALY (impossible single-step rate-of-change jump on continuous non-slider stream)
    if not skip_statistical and recent_valid_temps and recent_valid_rhs:
        if dt_seconds is None or dt_seconds <= 900.0:
            jump_t = abs(t_val - float(recent_valid_temps[-1]))
            jump_h = abs(h_val - float(recent_valid_rhs[-1]))
            if jump_t > 8.0 or jump_h > 25.0:
                faults.append("SPIKE_ANOMALY")

    # 5. EXCESSIVE_NOISE (high-amplitude alternating sawtooth jitter >= 2.8°C across >= 4 diffs)
    if not skip_statistical and len(recent_valid_temps) >= 4:
        seq_t = [*list(recent_valid_temps)[-4:], t_val]
        diffs = [seq_t[i + 1] - seq_t[i] for i in range(len(seq_t) - 1)]
        sign_flips = sum(1 for i in range(len(diffs) - 1) if diffs[i] * diffs[i + 1] < 0)
        mean_abs_diff = sum(abs(d) for d in diffs) / len(diffs)
        if sign_flips >= 3 and mean_abs_diff >= 2.8:
            faults.append("EXCESSIVE_NOISE")

    # 6. CROSS_SENSOR_DRIFT (unphysical >18°C divergence between colocated air sensor & grain probe when peer air agrees)
    if not skip_statistical and probe_temp_c is not None and colocated_peer_temp_c is not None:
        p_val = float(probe_temp_c)
        if abs(p_val - t_val) > 18.0 and abs(t_val - float(colocated_peer_temp_c)) <= 2.5:
            faults.append("CROSS_SENSOR_DRIFT")

    if status in ("fault", "error") and not faults:
        faults.append("DROPOUT/OFFLINE")

    return faults


class SensorReliabilityTracker:
    """In-memory O(1) per-sensor reliability & quarantine tracker safe for <150ms ESP32 ingestion."""

    def __init__(self, *, expected_interval_sec: float = 10.0, max_sensors: int = 512) -> None:
        self._expected_interval_sec = expected_interval_sec
        self._max_sensors = max(16, int(max_sensors))
        self._stats: dict[str, _SensorTelemetryStats] = {}

    def record_reading(
        self,
        *,
        sensor_id: str,
        zone_id: str,
        seq_id: int,
        timestamp: str,
        temp_c: float | None,
        rh_pct: float | None,
        probe_temp_c: float | None = None,
        gas_ppm: float | None = None,
        sensor_status: str = "ok",
        source_mode: str = "virtual_silo",
        colocated_peer_temp_c: float | None = None,
    ) -> SensorReliabilityReport:
        st = self._stats.get(sensor_id)
        if st is None:
            if len(self._stats) >= self._max_sensors:
                oldest_key = next(iter(self._stats))
                self._stats.pop(oldest_key, None)
            st = _SensorTelemetryStats(sensor_id=sensor_id, zone_id=zone_id)
            self._stats[sensor_id] = st

        dt_sec: float | None = None
        if st.last_timestamp is not None:
            try:
                dt_sec = abs((_parse_iso_dt(timestamp) - _parse_iso_dt(st.last_timestamp)).total_seconds())
            except Exception:
                dt_sec = None

        faults = detect_fault_taxonomy(
            temp_c=temp_c,
            rh_pct=rh_pct,
            probe_temp_c=probe_temp_c,
            gas_ppm=gas_ppm,
            sensor_status=sensor_status,
            source_mode=source_mode,
            recent_valid_temps=st.recent_valid_temps,
            recent_valid_rhs=st.recent_valid_rhs,
            dt_seconds=dt_sec,
            colocated_peer_temp_c=colocated_peer_temp_c,
        )

        st.packets_received += 1
        if st.first_seq_id is None or seq_id < st.first_seq_id:
            # Handle device reboot where seq_id resets near 1 (even if packets 1-2 dropped)
            if st.max_seq_id is not None and seq_id < st.max_seq_id and seq_id <= 10:
                st.first_seq_id = seq_id
                st.max_seq_id = seq_id
                st.packets_received = 1
                st.valid_packets = 0
                st.complete_fields_count = 0
                st.expected_fields_count = 0
                st.fault_count = 0
            else:
                st.first_seq_id = seq_id
        st.max_seq_id = max(st.max_seq_id or seq_id, seq_id)

        # Completeness over primary channels (temp, rh) + probe once a probe channel has been observed
        if probe_temp_c is not None:
            st.has_probe_channel = True
        expected_fields = 3 if st.has_probe_channel else 2
        present_fields = (
            int(temp_c is not None)
            + int(rh_pct is not None)
            + (int(probe_temp_c is not None) if st.has_probe_channel else 0)
        )
        st.expected_fields_count += expected_fields
        st.complete_fields_count += present_fields

        is_quarantined = len(faults) > 0
        if is_quarantined:
            st.fault_count += 1
            st.last_fault_code = faults[0]
        else:
            st.valid_packets += 1
            st.last_fault_code = None
            st.last_timestamp = timestamp
            assert temp_c is not None and rh_pct is not None
            st.recent_valid_temps.append(float(temp_c))
            st.recent_valid_rhs.append(float(rh_pct))

        expected_packets = max(
            st.packets_received,
            (st.max_seq_id - (st.first_seq_id or seq_id)) + 1,
        )
        pdr_pct = round(min(100.0, (st.packets_received / max(1, expected_packets)) * 100.0), 2)
        uptime_pct = round(min(100.0, (st.valid_packets / max(1, st.packets_received)) * 100.0), 2)
        completeness_pct = round(
            min(100.0, (st.complete_fields_count / max(1, st.expected_fields_count)) * 100.0),
            2,
        )

        # Transparent weighted reliability score (0-100) with active fault penalty
        raw_score = 0.45 * uptime_pct + 0.30 * pdr_pct + 0.25 * completeness_pct
        if is_quarantined:
            raw_score = min(raw_score, max(15.0, raw_score - 22.0))
        reliability_score = round(max(0.0, min(100.0, raw_score)), 1)

        return SensorReliabilityReport(
            sensor_id=sensor_id,
            zone_id=zone_id,
            detected_faults=tuple(faults),
            primary_fault=faults[0] if faults else None,
            is_quarantined=is_quarantined,
            uptime_pct=uptime_pct,
            packet_delivery_rate_pct=pdr_pct,
            completeness_pct=completeness_pct,
            fault_count=st.fault_count,
            reliability_score=reliability_score,
        )

    def get_all_summaries(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for sid in sorted(self._stats.keys()):
            st = self._stats[sid]
            expected_packets = max(
                st.packets_received,
                ((st.max_seq_id or 1) - (st.first_seq_id or 1)) + 1,
            )
            pdr_pct = round(min(100.0, (st.packets_received / max(1, expected_packets)) * 100.0), 2)
            uptime_pct = round(min(100.0, (st.valid_packets / max(1, st.packets_received)) * 100.0), 2)
            completeness_pct = round(
                min(100.0, (st.complete_fields_count / max(1, st.expected_fields_count)) * 100.0),
                2,
            )
            raw_score = 0.45 * uptime_pct + 0.30 * pdr_pct + 0.25 * completeness_pct
            if st.last_fault_code:
                raw_score = min(raw_score, max(15.0, raw_score - 22.0))
            out.append(
                {
                    "sensor_id": st.sensor_id,
                    "zone_id": st.zone_id,
                    "packets_received": st.packets_received,
                    "valid_packets": st.valid_packets,
                    "uptime_pct": uptime_pct,
                    "packet_delivery_rate_pct": pdr_pct,
                    "completeness_pct": completeness_pct,
                    "fault_count": st.fault_count,
                    "active_fault_code": st.last_fault_code,
                    "reliability_score": round(max(0.0, min(100.0, raw_score)), 1),
                    "last_seen_at": st.last_timestamp,
                }
            )
        return out
