"""Frozen Telemetry Contract (Pydantic v2) for Smart Storage Guardian.

Enforces strict schema validation, scientific honesty invariants, and UTC ISO-8601
timestamps ending in 'Z' across virtual silo simulations, Wokwi ESP32 serial output,
and physical ESP32 hardware telemetry.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ZoneId = Literal["ZONE-UPPER", "ZONE-MID", "ZONE-LOWER"]

SensorId = Literal[
    "VSIM-ESP32-U1",
    "VSIM-ESP32-M1",
    "VSIM-ESP32-L1",
    "WOKWI-ESP32-U1",
    "WOKWI-ESP32-M1",
    "WOKWI-ESP32-L1",
    "ESP32-HW-U1",
    "ESP32-HW-M1",
    "ESP32-HW-L1",
]

SourceMode = Literal["virtual_silo", "wokwi_esp32", "esp32_hardware"]

SensorStatus = Literal["ok", "offline", "stuck", "implausible"]

ScenarioName = Literal[
    "normal",
    "humidity_creep",
    "hotspot_mid",
    "transient_spikes",
    "sensor_disconnect",
    "sensor_stuck",
    "sensor_implausible",
    "wifi_outage_sync",
    "mixed_14day_benchmark",
]

SCENARIO_NAMES: tuple[str, ...] = (
    "normal",
    "humidity_creep",
    "hotspot_mid",
    "transient_spikes",
    "sensor_disconnect",
    "sensor_stuck",
    "sensor_implausible",
    "wifi_outage_sync",
    "mixed_14day_benchmark",
)

CONTRACT_FIELDS: tuple[str, ...] = (
    "seq_id",
    "warehouse_id",
    "zone_id",
    "batch_id",
    "sensor_id",
    "timestamp",
    "temperature_c",
    "humidity_pct",
    "gas_proxy_ppm",
    "grain_moisture_measured",
    "source_mode",
    "buffered_offline",
    "sensor_status",
)

# Plausible physical bounds for ambient grain-warehouse DHT22/SHT31 + VOC/CO2 proxy sensors.
TEMP_MIN_PLAUSIBLE_C = -20.0
TEMP_MAX_PLAUSIBLE_C = 85.0
HUMIDITY_MIN_PLAUSIBLE_PCT = 0.0
HUMIDITY_MAX_PLAUSIBLE_PCT = 100.0
GAS_MIN_PLAUSIBLE_PPM = 0.0
GAS_MAX_PLAUSIBLE_PPM = 10000.0


def utc_now_iso(dt: datetime | None = None, *, timespec: str = "seconds") -> str:
    """Return a timezone-aware UTC ISO-8601 timestamp ending strictly in 'Z'."""
    target = dt if dt is not None else datetime.now(timezone.utc)
    if target.tzinfo is None:
        raise ValueError("Timestamp datetime must be timezone-aware (UTC).")
    utc_dt = target.astimezone(timezone.utc)
    return utc_dt.isoformat(timespec=timespec).replace("+00:00", "Z")


class SensorReading(BaseModel):
    """Canonical telemetry payload shared across Edge, ML, Backend, and Frontend."""

    model_config = ConfigDict(extra="forbid", strict=False)

    seq_id: int = Field(
        ...,
        ge=1,
        description="Monotonically increasing sequence ID per sensor_id (>= 1), persisted to disk.",
    )
    warehouse_id: str = Field(default="TS-DEMO-01", min_length=1)
    zone_id: ZoneId
    batch_id: str = Field(default="PADDY-2026-01", min_length=1)
    sensor_id: SensorId
    timestamp: str = Field(
        ...,
        description="Strict UTC ISO-8601 timestamp ending in 'Z' (e.g. 2026-12-16T15:30:00Z).",
    )
    temperature_c: float | None = Field(default=None, allow_inf_nan=False)
    humidity_pct: float | None = Field(default=None, allow_inf_nan=False)
    gas_proxy_ppm: float | None = Field(
        default=None,
        allow_inf_nan=False,
        description="Experimental non-specific VOC/CO2 respiration proxy in ppm (never direct mycotoxin).",
    )
    grain_moisture_measured: float | None = Field(
        default=None,
        allow_inf_nan=False,
        description="Always null unless a calibrated physical grain moisture meter is attached.",
    )
    source_mode: SourceMode = Field(default="virtual_silo")
    buffered_offline: bool = Field(default=False)
    sensor_status: SensorStatus = Field(default="ok")

    @field_validator("seq_id", mode="before")
    @classmethod
    def _reject_bool_seq_id(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("seq_id must be an integer >= 1, not boolean.")
        return value

    @field_validator("timestamp")
    @classmethod
    def _validate_utc_z_timestamp(cls, value: str) -> str:
        if not isinstance(value, str) or not value.endswith("Z") or "T" not in value:
            raise ValueError("timestamp must be a strict UTC ISO-8601 string ending in 'Z'.")
        try:
            parsed = datetime.fromisoformat(value[:-1] + "+00:00")
        except ValueError as exc:
            raise ValueError(f"Invalid ISO-8601 UTC timestamp '{value}'.") from exc
        if parsed.tzinfo is None:
            raise ValueError("timestamp must carry UTC timezone info.")
        return value

    @model_validator(mode="after")
    def _enforce_scientific_honesty_invariants(self) -> SensorReading:
        # 1. Virtual and Wokwi sources never have a calibrated lab grain moisture meter.
        if self.grain_moisture_measured is not None:
            if self.source_mode in ("virtual_silo", "wokwi_esp32"):
                raise ValueError(
                    "Scientific honesty violation: grain_moisture_measured must be null "
                    f"when source_mode is '{self.source_mode}'."
                )
            if not (0.0 < self.grain_moisture_measured <= 50.0):
                raise ValueError("Calibrated grain_moisture_measured must be within (0, 50]%.")

        # 2. Disconnected / offline sensors MUST emit null numeric readings (never 0.0).
        if self.sensor_status == "offline":
            if (
                self.temperature_c is not None
                or self.humidity_pct is not None
                or self.gas_proxy_ppm is not None
            ):
                raise ValueError(
                    "Offline sensors must emit null (None) for temperature_c, humidity_pct, "
                    "and gas_proxy_ppm — never fake numeric values."
                )
            return self

        # 3. Healthy 'ok' readings must have non-null plausible temperature & humidity.
        if self.sensor_status == "ok":
            if self.temperature_c is None or self.humidity_pct is None:
                raise ValueError("sensor_status='ok' requires non-null temperature_c and humidity_pct.")
            if not (TEMP_MIN_PLAUSIBLE_C <= self.temperature_c <= TEMP_MAX_PLAUSIBLE_C):
                raise ValueError(
                    f"temperature_c={self.temperature_c} is outside plausible range "
                    f"[{TEMP_MIN_PLAUSIBLE_C}, {TEMP_MAX_PLAUSIBLE_C}] for sensor_status='ok'."
                )
            if not (HUMIDITY_MIN_PLAUSIBLE_PCT <= self.humidity_pct <= HUMIDITY_MAX_PLAUSIBLE_PCT):
                raise ValueError(
                    f"humidity_pct={self.humidity_pct} is outside plausible range "
                    f"[{HUMIDITY_MIN_PLAUSIBLE_PCT}, {HUMIDITY_MAX_PLAUSIBLE_PCT}] for sensor_status='ok'."
                )
            if self.gas_proxy_ppm is not None and not (
                GAS_MIN_PLAUSIBLE_PPM <= self.gas_proxy_ppm <= GAS_MAX_PLAUSIBLE_PPM
            ):
                raise ValueError(
                    f"gas_proxy_ppm={self.gas_proxy_ppm} is outside plausible range "
                    f"[{GAS_MIN_PLAUSIBLE_PPM}, {GAS_MAX_PLAUSIBLE_PPM}] for sensor_status='ok'."
                )
            return self

        # 4. Stuck sensors repeat an existing valid non-null reading.
        if self.sensor_status == "stuck":
            if self.temperature_c is None or self.humidity_pct is None:
                raise ValueError("sensor_status='stuck' requires non-null frozen readings.")
            return self

        # 5. Implausible sensors carry raw out-of-bounds readings flagged explicitly.
        if self.sensor_status == "implausible":
            if self.temperature_c is None and self.humidity_pct is None:
                raise ValueError(
                    "sensor_status='implausible' requires the raw out-of-range reading "
                    "(use 'offline' when readings are unavailable/null)."
                )
            temp_bad = self.temperature_c is not None and not (
                TEMP_MIN_PLAUSIBLE_C <= self.temperature_c <= TEMP_MAX_PLAUSIBLE_C
            )
            hum_bad = self.humidity_pct is not None and not (
                HUMIDITY_MIN_PLAUSIBLE_PCT <= self.humidity_pct <= HUMIDITY_MAX_PLAUSIBLE_PCT
            )
            gas_bad = self.gas_proxy_ppm is not None and not (
                GAS_MIN_PLAUSIBLE_PPM <= self.gas_proxy_ppm <= GAS_MAX_PLAUSIBLE_PPM
            )
            if not (temp_bad or hum_bad or gas_bad):
                raise ValueError(
                    "sensor_status='implausible' requires at least one measurement outside plausible bounds."
                )

        return self


def build_contract_example() -> SensorReading:
    """Construct the canonical reference payload matching the frozen team specification."""
    return SensorReading(
        seq_id=1042,
        warehouse_id="TS-DEMO-01",
        zone_id="ZONE-UPPER",
        batch_id="PADDY-2026-01",
        sensor_id="VSIM-ESP32-U1",
        timestamp="2026-12-16T15:30:00Z",
        temperature_c=31.4,
        humidity_pct=74.2,
        gas_proxy_ppm=510.0,
        grain_moisture_measured=None,
        source_mode="virtual_silo",
        buffered_offline=False,
        sensor_status="ok",
    )


def export_contract_example(output_path: Path | None = None) -> Path:
    """Validate and write contract_example.json with UTF-8 encoding."""
    target = output_path or (Path(__file__).resolve().parent / "contract_example.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    sample = build_contract_example()
    payload_text = json.dumps(sample.model_dump(mode="json"), indent=2) + "\n"
    target.write_text(payload_text, encoding="utf-8")
    return target


if __name__ == "__main__":
    written = export_contract_example()
    print(f"Exported frozen contract example to {written}")
