"""Illustrative 24-hour What-If intervention simulator (Drying / Aeration / Observe).

Strictly separated from live alarm classification. Uses the unified Magnus-Tetens
constants (`a=17.625`, `b=243.04`) from `backend.risk_engine.compute_dew_point_c`.
"""

from __future__ import annotations

from math import exp
from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.risk_engine import compute_dew_point_c

_MAGNUS_A = 17.625
_MAGNUS_B = 243.04


class Plan(BaseModel):
    treatment: Literal["air", "dry", "observe"] = "dry"
    delay: int = Field(3, ge=0, le=23)
    outdoor_c: float = Field(23, ge=-10, le=55)
    outdoor_rh: float = Field(55, ge=5, le=99)
    target: float = Field(60, ge=35, le=90)
    price_per_tonne: float = Field(25000, gt=0, le=1000000)


def dew(t: float, h: float) -> float:
    """Unified Magnus-Tetens dew point (°C) with safe clamping (`a=17.625, b=243.04`)."""
    return compute_dew_point_c(t, h)


_ZONE_ORDER = ("ZONE-UPPER", "ZONE-MID", "ZONE-LOWER")


def evaluate(info: Any, p: Plan) -> dict[str, Any]:
    rows = sorted(
        info.zones,
        key=lambda z: _ZONE_ORDER.index(z.zone_id) if z.zone_id in _ZONE_ORDER else len(_ZONE_ORDER),
    )
    bad = [
        z.zone_id
        for z in rows
        if z.is_stale
        or z.is_offline
        or not z.latest_reading
        or z.latest_reading.temperature_c is None
        or z.latest_reading.humidity_pct is None
        or z.risk.risk_score is None
        or z.risk.risk_level == "DATA_UNAVAILABLE"
    ]
    result: dict[str, Any] = dict(
        batch=info.batch_id,
        assumptions=p.model_dump(),
        missing=bad,
        dispatch="Quality clearance required",
        warning=(
            "Illustrative projections only. Equal mass per zone. "
            "Exposed inventory is not predicted loss."
        ),
    )
    if bad:
        return dict(result, status="DATA_UNAVAILABLE")

    init = [
        (float(z.latest_reading.temperature_c), float(z.latest_reading.humidity_pct), float(z.risk.risk_score))
        for z in rows
    ]
    dp = dew(p.outdoor_c, p.outdoor_rh)

    def allowed(t: float, h: float) -> bool:
        return dp + 2.0 < dew(t, h) and p.outdoor_c <= t - 2.0

    blocked = p.treatment == "air" and not all(allowed(t, h) for t, h, _ in init)

    def run(mode: str, delay: int, k: float) -> list[list[float]]:
        history = [init]
        cum_stress = [0.0 for _ in init]
        for hour in range(1, 25):
            prev = history[-1]
            layer = []
            for i, (t, h, _score) in enumerate(prev):
                t0, h0, s0 = init[i]
                neighbors = [v for j, v in enumerate(prev) if abs(j - i) == 1]
                # Self-heating / moisture drift scales off current excess rather than locked t0/h0.
                nt = t + k * min(0.55, max(0.0, (t - 31.0) * 0.07)) + 0.025 * sum(max(0.0, n[0] - t) for n in neighbors)
                nh = h + k * min(1.0, max(0.0, (h - 68.0) * 0.04)) + 0.025 * sum(max(0.0, n[1] - h) for n in neighbors)
                active_mitigation = False
                if hour > delay and mode == "dry":
                    nt -= max(0.0, nt - 27.0) * 0.15 / k
                    nh -= max(0.0, nh - 58.0) * 0.18 / k
                    active_mitigation = True
                if hour > delay and mode == "air" and not blocked and allowed(t, h):
                    nt += 0.12 * (p.outdoor_c - nt) / k
                    eq_rh = 100.0 * exp(
                        (_MAGNUS_A * dp) / (_MAGNUS_B + dp) - (_MAGNUS_A * t) / (_MAGNUS_B + t)
                    )
                    nh += 0.14 * (eq_rh - nh) / k
                    active_mitigation = True
                nh = min(99.0, max(5.0, nh))
                nt = min(60.0, max(-10.0, nt))
                if not active_mitigation and (nh > 76.0 or nt > 34.0):
                    cum_stress[i] += 0.3
                layer.append((nt, nh, min(100.0, max(0.0, s0 + 4.0 * (nt - t0) + 1.65 * (nh - h0) + cum_stress[i]))))
            history.append(layer)
        return [[v[2] for v in layer] for layer in history]

    zone_divisor = float(max(1, len(rows)))

    def summary(seq: list[list[float]]) -> dict[str, Any]:
        return dict(
            scores=[[round(v, 2) for v in step] for step in seq],
            zone_hours=sum(v >= p.target for step in seq[1:] for v in step),
            inventory_inr=round(info.qty_mt * p.price_per_tonne * sum(v >= p.target for v in seq[-1]) / zone_divisor, 2),
        )

    base = run("observe", 0, 1.0)
    plan = run(p.treatment, p.delay, 1.0)

    def trials(d: int) -> list[float]:
        return [round(max(run(p.treatment, d, k)[-1]), 2) for k in (0.8, 1.0, 1.2)]

    last = None
    if p.treatment != "observe" and not blocked and max(base[-1]) >= p.target:
        last = next((d for d in range(23, -1, -1) if max(trials(d)) < p.target), None)

    return dict(
        result,
        status="AIR_BLOCKED" if blocked else "SIMULATED",
        zone_order=[z.zone_id for z in rows],
        inspect_first=rows[max(range(len(rows)), key=lambda i: plan[-1][i])].zone_id,
        baseline=summary(base),
        selected=summary(plan),
        latest_start_h=last,
        trial_peaks=trials(p.delay),
    )
