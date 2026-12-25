"""Item 4: Physical MQ135 Gas Sensor Signal Processing (Moving Average, Warm-Up Tracking,
Rs/R0 Resistance Conversion, Temp/RH Compensation & Power-Law Gas-Proxy PPM).
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass(frozen=True, slots=True)
class MQ135CalibrationConfig:
    """Physical MQ135 circuit and curve parameters (ESP32 12-bit ADC1 GPIO 32)."""

    rl_kohm: float = 10.0
    r0_clean_air_kohm: float = 76.63
    vcc_volts: float = 3.3
    adc_max: int = 4095
    warmup_seconds: float = 20.0
    ma_window: int = 5
    # MQ135 CO2/VOC power-law curve (GeorgK): ppm = scale_a * (Rs_comp / R0) ^ (-exp_b) yields ABSOLUTE ppm.
    curve_scale_a: float = 116.6020682
    curve_exp_b: float = 2.769034857
    ambient_baseline_ppm: float = 400.0
    # Voltage divider scale (e.g. 5V heater output -> 10k/20k divider to 3.3V ESP32 ADC1 -> vcc_volts=5.0, divider_ratio=0.667).
    divider_ratio: float = 1.0


@dataclass(slots=True)
class MQ135StreamState:
    """Per-sensor rolling moving-average & warm-up state."""

    first_seen_dt: datetime | None = None
    raw_window: deque[float] = field(default_factory=lambda: deque(maxlen=5))


@dataclass(frozen=True, slots=True)
class MQ135ProcessedReading:
    """Calibrated MQ135 conversion result."""

    raw_adc: int | None
    filtered_adc: float | None
    warming_up: bool
    rs_kohm: float | None
    temp_rh_corr_factor: float | None
    rs_r0_ratio: float | None
    compensated_ppm: float | None


def _parse_iso_dt(ts: str) -> datetime:
    norm = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
    dt = datetime.fromisoformat(norm)
    return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def compute_mq135_temp_rh_corr_factor(temp_c: float | None, rh_pct: float | None) -> float:
    """MQ135 datasheet temperature & relative-humidity compensation factor c(T, RH).

    Normalized around 20°C and 33% RH clean-air reference; higher T and higher RH lower SnO2
    surface resistance Rs, so dividing Rs by c(T, RH) prevents false hot/humid gas surges.
    """
    t = 25.0 if (temp_c is None or not math.isfinite(float(temp_c))) else max(-10.0, min(38.8, float(temp_c)))
    rh = 60.0 if (rh_pct is None or not math.isfinite(float(rh_pct))) else max(10.0, min(98.0, float(rh_pct)))
    corr = 0.00035 * (t ** 2) - 0.02718 * t + 1.39538 - (rh - 33.0) * 0.0018
    return round(max(0.55, min(1.65, corr)), 4)


def compute_mq135_rs_kohm(
    adc_value: float,
    config: MQ135CalibrationConfig = MQ135CalibrationConfig(),
) -> float | None:
    """Convert 12-bit ADC count to sensor resistance Rs (kOhm): Rs = RL * (Vcc / Vsensor - 1)."""
    if not math.isfinite(adc_value) or adc_value <= 15.0 or adc_value >= (config.adc_max - 10):
        return None
    div = max(0.1, min(1.0, float(config.divider_ratio)))
    v_adc = (adc_value / float(config.adc_max)) * min(3.3, config.vcc_volts)
    v_sensor = v_adc / div
    if v_sensor <= 0.01 or v_sensor >= (config.vcc_volts - 0.01):
        return None
    rs = config.rl_kohm * ((config.vcc_volts - v_sensor) / v_sensor)
    return round(max(0.1, rs), 3)


def adc_to_mq135_ppm(
    *,
    raw_adc: int | float | None,
    temp_c: float | None = 28.0,
    rh_pct: float | None = 62.0,
    config: MQ135CalibrationConfig = MQ135CalibrationConfig(),
) -> float | None:
    """Direct single-sample conversion from ADC count -> Temp/RH-compensated gas-proxy ppm (absolute curve)."""
    if raw_adc is None:
        return None
    rs = compute_mq135_rs_kohm(float(raw_adc), config)
    if rs is None:
        return None
    corr = compute_mq135_temp_rh_corr_factor(temp_c, rh_pct)
    rs_comp = rs / corr
    ratio = max(0.08, rs_comp / max(1e-6, config.r0_clean_air_kohm))
    # GeorgK power-law already returns absolute ppm (do NOT add +400 ppm baseline twice).
    ppm = config.curve_scale_a * (ratio ** (-config.curve_exp_b))
    return round(max(350.0, min(9999.0, ppm)), 1)


def process_mq135_reading(
    *,
    raw_adc: int | None,
    temp_c: float | None,
    rh_pct: float | None,
    timestamp: str,
    state: MQ135StreamState,
    config: MQ135CalibrationConfig = MQ135CalibrationConfig(),
    uptime_seconds: float | None = None,
) -> MQ135ProcessedReading:
    """Filter MQ135 ADC stream with moving average, track warm-up window, and compute compensated ppm."""
    if state.raw_window.maxlen != config.ma_window:
        state.raw_window = deque(state.raw_window, maxlen=config.ma_window)

    curr_dt = _parse_iso_dt(timestamp)
    if state.first_seen_dt is None:
        state.first_seen_dt = curr_dt

    elapsed = (
        float(uptime_seconds)
        if uptime_seconds is not None
        else max(0.0, (curr_dt - state.first_seen_dt).total_seconds())
    )
    warming_up = elapsed < config.warmup_seconds

    if raw_adc is None or not (15 < int(raw_adc) < (config.adc_max - 10)):
        return MQ135ProcessedReading(
            raw_adc=raw_adc,
            filtered_adc=None,
            warming_up=warming_up,
            rs_kohm=None,
            temp_rh_corr_factor=None,
            rs_r0_ratio=None,
            compensated_ppm=None,
        )

    state.raw_window.append(float(raw_adc))
    filtered_adc = round(sum(state.raw_window) / len(state.raw_window), 2)
    rs = compute_mq135_rs_kohm(filtered_adc, config)
    if rs is None:
        return MQ135ProcessedReading(
            raw_adc=int(raw_adc),
            filtered_adc=filtered_adc,
            warming_up=warming_up,
            rs_kohm=None,
            temp_rh_corr_factor=None,
            rs_r0_ratio=None,
            compensated_ppm=None,
        )

    corr = compute_mq135_temp_rh_corr_factor(temp_c, rh_pct)
    rs_comp = rs / corr
    ratio = round(max(0.08, rs_comp / max(1e-6, config.r0_clean_air_kohm)), 4)
    ppm = round(
        max(350.0, min(9999.0, config.curve_scale_a * (ratio ** (-config.curve_exp_b)))),
        1,
    )

    return MQ135ProcessedReading(
        raw_adc=int(raw_adc),
        filtered_adc=filtered_adc,
        warming_up=warming_up,
        rs_kohm=rs,
        temp_rh_corr_factor=corr,
        rs_r0_ratio=ratio,
        compensated_ppm=ppm,
    )
