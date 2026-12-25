"""Item 10: Storage Duration & Cumulative Environmental Exposure Tracking.

Computes live `storage_duration_hours` / `storage_duration_days` and integrates:
- `degree_hours_above_safe_temp`
- `hours_above_safe_moisture`
- `hours_above_safe_rh`
- `hours_in_condensation_risk` (dew-point spread < 3.0°C)
- `hours_in_gas_risk` (gas proxy >= 850 ppm)

Quarantined / faulty readings are strictly excluded from exposure accumulation.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timezone


def _parse_any_utc(ts_or_date: str) -> datetime:
    raw = str(ts_or_date).strip()
    if "T" in raw:
        norm = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        dt = datetime.fromisoformat(norm)
        return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    d_part = date.fromisoformat(raw[:10])
    return datetime.combine(d_part, dtime(0, 0, 0), tzinfo=timezone.utc)


def _magnus_dew_point_c(temp_c: float, rh_pct: float) -> float:
    rh = max(1.0, min(99.9, float(rh_pct)))
    a, b = 17.625, 243.04
    gamma = math.log(rh / 100.0) + (a * temp_c) / (b + temp_c)
    return (b * gamma) / (a - gamma)


@dataclass(frozen=True, slots=True)
class StorageDurationMetrics:
    """Elapsed storage age in exact hours and days."""

    batch_start_iso: str
    reference_iso: str
    storage_duration_hours: float
    storage_duration_days: float


@dataclass(frozen=True, slots=True)
class ExposureSnapshot:
    """Cumulative batch environmental stress exposure metrics."""

    degree_hours_above_safe_temp: float
    hours_above_safe_moisture: float
    hours_above_safe_rh: float
    hours_in_condensation_risk: float
    hours_in_gas_risk: float
    safe_temp_limit_c: float
    safe_moisture_limit_pct: float
    safe_rh_limit_pct: float


@dataclass(slots=True)
class BatchExposureState:
    """In-memory per-zone trapezoidal exposure accumulator aggregated without 3x multi-zone inflation."""

    safe_temp_limit_c: float = 30.0
    safe_moisture_limit_pct: float = 14.0
    safe_rh_limit_pct: float = 70.0
    condensation_spread_limit_c: float = 3.0
    gas_risk_limit_ppm: float = 850.0

    degree_hours_above_safe_temp: float = 0.0
    hours_above_safe_moisture: float = 0.0
    hours_above_safe_rh: float = 0.0
    hours_in_condensation_risk: float = 0.0
    hours_in_gas_risk: float = 0.0

    # Per-zone accumulators prevent triple-counting when 3 zones report simultaneously.
    # `_initial_totals` preserves DB-loaded baseline across restarts without copying live sibling totals.
    _initial_totals: tuple[float, float, float, float, float] = field(init=False, repr=False)
    zone_exposure: dict[str, list[float]] = field(default_factory=dict)
    last_valid_by_zone: dict[str, tuple[datetime, float, float, float | None, float | None]] = field(
        default_factory=dict
    )

    def __post_init__(self) -> None:
        self._initial_totals = (
            float(self.degree_hours_above_safe_temp),
            float(self.hours_above_safe_moisture),
            float(self.hours_above_safe_rh),
            float(self.hours_in_condensation_risk),
            float(self.hours_in_gas_risk),
        )

    def _recompute_batch_totals(self) -> None:
        if not self.zone_exposure:
            return
        self.degree_hours_above_safe_temp = max(v[0] for v in self.zone_exposure.values())
        self.hours_above_safe_moisture = max(v[1] for v in self.zone_exposure.values())
        self.hours_above_safe_rh = max(v[2] for v in self.zone_exposure.values())
        self.hours_in_condensation_risk = max(v[3] for v in self.zone_exposure.values())
        self.hours_in_gas_risk = max(v[4] for v in self.zone_exposure.values())

    def snapshot(self) -> ExposureSnapshot:
        return ExposureSnapshot(
            degree_hours_above_safe_temp=round(self.degree_hours_above_safe_temp, 3),
            hours_above_safe_moisture=round(self.hours_above_safe_moisture, 3),
            hours_above_safe_rh=round(self.hours_above_safe_rh, 3),
            hours_in_condensation_risk=round(self.hours_in_condensation_risk, 3),
            hours_in_gas_risk=round(self.hours_in_gas_risk, 3),
            safe_temp_limit_c=self.safe_temp_limit_c,
            safe_moisture_limit_pct=self.safe_moisture_limit_pct,
            safe_rh_limit_pct=self.safe_rh_limit_pct,
        )


def compute_storage_duration(
    batch_start_date: str,
    reference_timestamp: str | None = None,
) -> StorageDurationMetrics:
    """Compute exact live storage duration hours & days from `batch_start_date`."""
    ref_dt = _parse_any_utc(reference_timestamp) if reference_timestamp else datetime.now(timezone.utc)
    try:
        start_dt = _parse_any_utc(batch_start_date)
    except Exception:
        start_dt = ref_dt
    hours = max(0.0, (ref_dt - start_dt).total_seconds() / 3600.0)
    days = hours / 24.0
    return StorageDurationMetrics(
        batch_start_iso=start_dt.isoformat(timespec="seconds").replace("+00:00", "Z"),
        reference_iso=ref_dt.isoformat(timespec="seconds").replace("+00:00", "Z"),
        storage_duration_hours=round(hours, 2),
        storage_duration_days=round(days, 2),
    )


def integrate_reading_exposure(
    state: BatchExposureState,
    *,
    zone_id: str,
    timestamp: str,
    temp_c: float | None,
    rh_pct: float | None,
    moisture_pct: float | None = None,
    gas_ppm: float | None = None,
    is_quarantined: bool = False,
    max_step_hours: float = 1.5,
) -> ExposureSnapshot:
    """Integrate incremental exposure over `[t_prev, t_curr]` for valid non-quarantined readings."""
    if is_quarantined or temp_c is None or rh_pct is None:
        # Clear anchor so post-outage recovery doesn't integrate unmeasured downtime.
        state.last_valid_by_zone.pop(zone_id, None)
        return state.snapshot()

    try:
        t_val = float(temp_c)
        h_val = float(rh_pct)
        if not (math.isfinite(t_val) and math.isfinite(h_val)):
            return state.snapshot()
        curr_dt = _parse_any_utc(timestamp)
    except Exception:
        return state.snapshot()

    m_val = (
        float(moisture_pct)
        if (moisture_pct is not None and math.isfinite(float(moisture_pct)))
        else None
    )
    g_val = float(gas_ppm) if (gas_ppm is not None and math.isfinite(float(gas_ppm))) else None

    prev = state.last_valid_by_zone.get(zone_id)
    if prev is None:
        state.last_valid_by_zone[zone_id] = (curr_dt, t_val, h_val, m_val, g_val)
        return state.snapshot()

    prev_dt, prev_t, prev_h, prev_m, prev_g = prev
    dt_hours = (curr_dt - prev_dt).total_seconds() / 3600.0
    if dt_hours <= 0.0:
        # Ignore out-of-order / replayed timestamps without overwriting the newer anchor.
        return state.snapshot()

    state.last_valid_by_zone[zone_id] = (curr_dt, t_val, h_val, m_val, g_val)

    # Skip integration across large telemetry gaps so outages never fabricate phantom exposure.
    if dt_hours > max_step_hours:
        return state.snapshot()

    z_acc = state.zone_exposure.get(zone_id)
    if z_acc is None:
        z_acc = list(state._initial_totals)
        state.zone_exposure[zone_id] = z_acc

    # Exact piecewise-linear degree-hours above safe temperature limit.
    exc0 = prev_t - state.safe_temp_limit_c
    exc1 = t_val - state.safe_temp_limit_c
    if exc0 > 0.0 and exc1 > 0.0:
        z_acc[0] += 0.5 * (exc0 + exc1) * dt_hours
    elif exc0 > 0.0 and exc1 <= 0.0:
        frac = exc0 / (exc0 - exc1)
        z_acc[0] += 0.5 * exc0 * dt_hours * frac
    elif exc0 <= 0.0 and exc1 > 0.0:
        frac = exc1 / (exc1 - exc0)
        z_acc[0] += 0.5 * exc1 * dt_hours * frac

    mean_t = 0.5 * (prev_t + t_val)
    mean_h = 0.5 * (prev_h + h_val)

    eff_moist: float | None = None
    if m_val is not None and prev_m is not None:
        eff_moist = 0.5 * (prev_m + m_val)
    elif m_val is not None:
        eff_moist = m_val
    if eff_moist is not None and eff_moist > state.safe_moisture_limit_pct:
        z_acc[1] += dt_hours

    if mean_h > state.safe_rh_limit_pct:
        z_acc[2] += dt_hours

    spread_c = mean_t - _magnus_dew_point_c(mean_t, mean_h)
    if spread_c < state.condensation_spread_limit_c:
        z_acc[3] += dt_hours

    eff_gas: float | None = None
    if g_val is not None and prev_g is not None:
        eff_gas = 0.5 * (prev_g + g_val)
    elif g_val is not None:
        eff_gas = g_val
    if eff_gas is not None and eff_gas >= state.gas_risk_limit_ppm:
        z_acc[4] += dt_hours

    state._recompute_batch_totals()
    return state.snapshot()
