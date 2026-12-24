"""Item 2: Relative Humidity Rolling Moving Averages, Multi-Horizon Slopes (1h/6h/24h) & Bilingual Trend Labels."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

import numpy as np

RHTrendLabel = Literal["Rising Rapidly", "Rising", "Stable", "Falling"]

RH_TREND_TELUGU: dict[RHTrendLabel, str] = {
    "Rising Rapidly": "వేగంగా పెరుగుతోంది",
    "Rising": "పెరుగుతోంది",
    "Stable": "స్థిరంగా ఉంది",
    "Falling": "తగ్గుతోంది",
}


@dataclass(frozen=True, slots=True)
class RHTrendAnalysis:
    """Computed RH rolling averages, multi-horizon slopes (%RH/hr), and bilingual trend classification."""

    ma_short_pct: float | None
    ma_medium_pct: float | None
    slope_1h_pct_per_hr: float | None
    slope_6h_pct_per_hr: float | None
    slope_24h_pct_per_hr: float | None
    trend_label: RHTrendLabel
    trend_label_te: str


def _parse_iso_dt(ts: str) -> datetime:
    norm = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
    dt = datetime.fromisoformat(norm)
    return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _ols_slope_per_hr(points: list[tuple[datetime, float]]) -> float | None:
    if len(points) < 2:
        return None
    t0 = points[0][0]
    xs = np.asarray([(dt - t0).total_seconds() / 3600.0 for dt, _ in points], dtype=np.float64)
    ys = np.asarray([val for _, val in points], dtype=np.float64)
    span_hr = float(xs[-1] - xs[0])
    if span_hr < 1e-5:
        return 0.0
    xm = float(np.mean(xs))
    ym = float(np.mean(ys))
    denom = float(np.sum((xs - xm) ** 2))
    if denom < 1e-10:
        return 0.0
    raw_slope = float(np.sum((xs - xm) * (ys - ym)) / denom)
    # Damp ultra-short spans (< 3 min) gently so 5-second demo jitter doesn't read +400%/hr
    damp = min(1.0, max(0.15, span_hr / 0.08))
    return round(raw_slope * damp, 3)


def compute_rh_trend_analysis(
    timestamped_rh: Sequence[tuple[str, float | None]],
) -> RHTrendAnalysis:
    """Compute rolling short/medium RH moving averages, ΔRH/Δt over 1h, 6h, 24h, and trend label."""
    valid: list[tuple[datetime, float]] = []
    for ts_str, rh_raw in timestamped_rh:
        if rh_raw is None:
            continue
        try:
            rh_f = float(rh_raw)
            if not math.isfinite(rh_f) or not (0.0 <= rh_f <= 100.0):
                continue
            valid.append((_parse_iso_dt(str(ts_str)), rh_f))
        except Exception:
            continue

    if not valid:
        return RHTrendAnalysis(
            ma_short_pct=None,
            ma_medium_pct=None,
            slope_1h_pct_per_hr=None,
            slope_6h_pct_per_hr=None,
            slope_24h_pct_per_hr=None,
            trend_label="Stable",
            trend_label_te=RH_TREND_TELUGU["Stable"],
        )

    valid.sort(key=lambda p: p[0])
    short_vals = [v for _, v in valid[-6:]]
    med_vals = [v for _, v in valid[-24:]]
    ma_short = round(sum(short_vals) / len(short_vals), 2)
    ma_medium = round(sum(med_vals) / len(med_vals), 2)

    latest_dt = valid[-1][0]
    win_1h = [p for p in valid if (latest_dt - p[0]).total_seconds() <= 3600.0]
    win_6h = [p for p in valid if (latest_dt - p[0]).total_seconds() <= 6.0 * 3600.0]
    win_24h = [p for p in valid if (latest_dt - p[0]).total_seconds() <= 24.0 * 3600.0]

    if len(win_1h) < 2 and len(valid) >= 2:
        win_1h = valid[-6:]
    if len(win_6h) < 2 and len(valid) >= 2:
        win_6h = valid[-24:]
    if len(win_24h) < 2 and len(valid) >= 2:
        win_24h = valid

    s_1h = _ols_slope_per_hr(win_1h)
    s_6h = _ols_slope_per_hr(win_6h)
    s_24h = _ols_slope_per_hr(win_24h)

    primary_slope = s_1h if s_1h is not None else (s_6h if s_6h is not None else 0.0)
    if primary_slope >= 2.0:
        label: RHTrendLabel = "Rising Rapidly"
    elif primary_slope >= 0.45:
        label = "Rising"
    elif primary_slope <= -0.45:
        label = "Falling"
    else:
        label = "Stable"

    return RHTrendAnalysis(
        ma_short_pct=ma_short,
        ma_medium_pct=ma_medium,
        slope_1h_pct_per_hr=s_1h,
        slope_6h_pct_per_hr=s_6h,
        slope_24h_pct_per_hr=s_24h,
        trend_label=label,
        trend_label_te=RH_TREND_TELUGU[label],
    )
