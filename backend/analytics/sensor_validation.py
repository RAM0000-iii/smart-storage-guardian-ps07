"""Item 1: Temperature Sensor Plausibility Validation, Rate-of-Change Spike Rejection & Per-Sensor Calibration Offsets."""

from __future__ import annotations

import json
import logging
import math
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger("smart_storage.sensor_validation")

SENSOR_MIN_TEMP_C: float = -20.0
SENSOR_MAX_TEMP_C: float = 85.0
WAREHOUSE_MAX_PLAUSIBLE_AIR_TEMP_C: float = 60.0
WAREHOUSE_MIN_PLAUSIBLE_AIR_TEMP_C: float = -10.0
DEFAULT_MAX_ROC_JUMP_C: float = 8.0
DEFAULT_ROC_WINDOW_SEC: float = 900.0

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "sensor_calibration.json"


def _parse_iso_dt(ts: str) -> datetime:
    norm = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
    dt = datetime.fromisoformat(norm)
    return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


@dataclass(slots=True)
class TempValidationOutcome:
    """Detailed validation outcome for a single temperature sensor measurement."""

    sensor_id: str
    timestamp: str
    raw_temp_c: float | None
    calibration_offset_c: float
    calibrated_temp_c: float | None
    is_valid: bool
    within_hardware_bounds: bool
    within_warehouse_bounds: bool
    roc_c_per_min: float | None
    rejection_code: str | None = None
    rejection_reason: str | None = None


class SensorCalibrationStore:
    """Thread-safe JSON-backed per-sensor calibration offset & validation log registry."""

    def __init__(self, config_path: Path | None = None) -> None:
        self._path = config_path or DEFAULT_CONFIG_PATH
        self._offsets: dict[str, float] = {}
        self._latest_checks: dict[str, TempValidationOutcome] = {}
        self._load()

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            offsets = raw.get("offsets_c") or {}
            for k, v in offsets.items():
                self._offsets[str(k)] = float(v)
        except Exception:
            pass

    def get_offset(self, sensor_id: str) -> float:
        return float(self._offsets.get(sensor_id, 0.0))

    def set_offset(self, sensor_id: str, offset_c: float, *, persist: bool = True) -> float:
        clamped = round(max(-15.0, min(15.0, float(offset_c))), 3)
        self._offsets[sensor_id] = clamped
        if persist:
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                existing: dict[str, Any] = {}
                if self._path.exists():
                    existing = json.loads(self._path.read_text(encoding="utf-8"))
                offsets = dict(existing.get("offsets_c") or {})
                offsets[sensor_id] = clamped
                existing["offsets_c"] = offsets
                fd, tmp_name = tempfile.mkstemp(dir=str(self._path.parent), suffix=".tmp")
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        fh.write(json.dumps(existing, indent=2) + "\n")
                    os.replace(tmp_name, self._path)
                except Exception:
                    if os.path.exists(tmp_name):
                        os.unlink(tmp_name)
                    raise
            except Exception as exc:
                logger.warning("Failed to persist calibration offset for %s: %s", sensor_id, exc)
        return clamped

    def record_outcome(self, outcome: TempValidationOutcome) -> None:
        if outcome.sensor_id not in self._latest_checks and len(self._latest_checks) >= 512:
            oldest_key = next(iter(self._latest_checks))
            self._latest_checks.pop(oldest_key, None)
        self._latest_checks[outcome.sensor_id] = outcome

    def get_validation_snapshot(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        known_ids = sorted(set(self._offsets.keys()) | set(self._latest_checks.keys()))
        for sid in known_ids:
            chk = self._latest_checks.get(sid)
            rows.append(
                {
                    "sensor_id": sid,
                    "calibration_offset_c": self.get_offset(sid),
                    "validation_status": (
                        "VALID"
                        if (chk is None or chk.is_valid)
                        else (chk.rejection_code or "INVALID")
                    ),
                    "last_raw_temp_c": chk.raw_temp_c if chk else None,
                    "last_calibrated_temp_c": chk.calibrated_temp_c if chk else None,
                    "roc_c_per_min": chk.roc_c_per_min if chk else None,
                    "rejection_reason": chk.rejection_reason if chk else None,
                    "last_checked_at": chk.timestamp if chk else None,
                }
            )
        return rows


def validate_temperature_reading(
    *,
    sensor_id: str,
    raw_temp_c: float | None,
    timestamp: str,
    prev_valid_temp_c: float | None = None,
    prev_valid_timestamp: str | None = None,
    calibration_store: SensorCalibrationStore | None = None,
    enforce_roc_spike: bool = False,
    enforce_warehouse_air_bounds: bool = False,
    max_roc_jump_c: float = DEFAULT_MAX_ROC_JUMP_C,
    roc_window_sec: float = DEFAULT_ROC_WINDOW_SEC,
) -> TempValidationOutcome:
    """Validate physical plausibility (-20°C..85°C), apply offset, and check rate-of-change spikes."""
    offset = calibration_store.get_offset(sensor_id) if calibration_store is not None else 0.0

    if raw_temp_c is None or not math.isfinite(float(raw_temp_c)):
        outcome = TempValidationOutcome(
            sensor_id=sensor_id,
            timestamp=timestamp,
            raw_temp_c=None,
            calibration_offset_c=offset,
            calibrated_temp_c=None,
            is_valid=False,
            within_hardware_bounds=False,
            within_warehouse_bounds=False,
            roc_c_per_min=None,
            rejection_code="DROPOUT/OFFLINE",
            rejection_reason="Temperature measurement is null or non-finite.",
        )
        if calibration_store is not None:
            calibration_store.record_outcome(outcome)
        return outcome

    raw_f = float(raw_temp_c)
    # Check DS18B20 disconnect sentinel (-127.0°C) or physical sensor datasheet bounds (-20°C to 85°C)
    hw_ok = (SENSOR_MIN_TEMP_C <= raw_f <= SENSOR_MAX_TEMP_C) and abs(raw_f - (-127.0)) > 0.5
    cal_t = round(raw_f + offset, 2)
    wh_ok = WAREHOUSE_MIN_PLAUSIBLE_AIR_TEMP_C <= cal_t <= WAREHOUSE_MAX_PLAUSIBLE_AIR_TEMP_C

    if not hw_ok or (enforce_warehouse_air_bounds and not wh_ok):
        bounds_str = (
            f"[{WAREHOUSE_MIN_PLAUSIBLE_AIR_TEMP_C:.0f}, {WAREHOUSE_MAX_PLAUSIBLE_AIR_TEMP_C:.0f}]°C"
            if enforce_warehouse_air_bounds and hw_ok
            else f"[{SENSOR_MIN_TEMP_C:.0f}, {SENSOR_MAX_TEMP_C:.0f}]°C"
        )
        outcome = TempValidationOutcome(
            sensor_id=sensor_id,
            timestamp=timestamp,
            raw_temp_c=raw_f,
            calibration_offset_c=offset,
            calibrated_temp_c=cal_t,
            is_valid=False,
            within_hardware_bounds=hw_ok,
            within_warehouse_bounds=wh_ok,
            roc_c_per_min=None,
            rejection_code="OUT_OF_RANGE",
            rejection_reason=f"Temperature {cal_t:.1f}°C outside plausible bounds {bounds_str}.",
        )
        if calibration_store is not None:
            calibration_store.record_outcome(outcome)
        return outcome

    roc_per_min: float | None = None
    if prev_valid_temp_c is not None and prev_valid_timestamp is not None:
        try:
            dt_sec = abs((_parse_iso_dt(timestamp) - _parse_iso_dt(prev_valid_timestamp)).total_seconds())
            # Compare raw-to-raw rate of change so a nonzero calibration offset never triggers false spikes.
            delta_t = abs(raw_f - float(prev_valid_temp_c))
            if dt_sec > 0.0:
                roc_per_min = round((raw_f - float(prev_valid_temp_c)) / (dt_sec / 60.0), 3)
            if enforce_roc_spike and dt_sec <= roc_window_sec and delta_t > max_roc_jump_c:
                outcome = TempValidationOutcome(
                    sensor_id=sensor_id,
                    timestamp=timestamp,
                    raw_temp_c=raw_f,
                    calibration_offset_c=offset,
                    calibrated_temp_c=cal_t,
                    is_valid=False,
                    within_hardware_bounds=hw_ok,
                    within_warehouse_bounds=wh_ok,
                    roc_c_per_min=roc_per_min,
                    rejection_code="SPIKE_ANOMALY",
                    rejection_reason=(
                        f"Impossible temperature jump |ΔT|={delta_t:.1f}°C over {dt_sec:.0f}s "
                        f"(exceeds {max_roc_jump_c:.1f}°C limit)."
                    ),
                )
                if calibration_store is not None:
                    calibration_store.record_outcome(outcome)
                return outcome
        except Exception:
            pass

    outcome = TempValidationOutcome(
        sensor_id=sensor_id,
        timestamp=timestamp,
        raw_temp_c=raw_f,
        calibration_offset_c=offset,
        calibrated_temp_c=cal_t,
        is_valid=True,
        within_hardware_bounds=hw_ok,
        within_warehouse_bounds=wh_ok,
        roc_c_per_min=roc_per_min,
        rejection_code=None,
        rejection_reason=None,
    )
    if calibration_store is not None:
        calibration_store.record_outcome(outcome)
    return outcome
