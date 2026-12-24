"""Item 5: Exact Magnus-Tetens Condensation Risk Engine (`a = 17.625`, `b = 243.04`).

Computes Dew Point (`Td`), Dew-Point Spread (`ΔT = T - Td`), and bilingual risk tiers:
- `CRITICAL`: `ΔT < 1.0°C`
- `HIGH`:     `1.0°C <= ΔT < 2.0°C`
- `MODERATE`: `2.0°C <= ΔT < 5.0°C`
- `LOW`:      `5.0°C <= ΔT < 8.0°C`
- `NONE`:     `ΔT >= 8.0°C`
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

CondensationTier = Literal["NONE", "LOW", "MODERATE", "HIGH", "CRITICAL"]

MAGNUS_A: float = 17.625
MAGNUS_B: float = 243.04

CONDENSATION_TIER_TE: dict[CondensationTier, str] = {
    "NONE": "ఏమీ లేదు",
    "LOW": "తక్కువ",
    "MODERATE": "మధ్యస్థం",
    "HIGH": "అధికం",
    "CRITICAL": "అత్యంత తీవ్రం",
}


@dataclass(frozen=True, slots=True)
class CondensationEvaluation:
    """Exact Magnus-Tetens psychrometric dew-point and condensation risk evaluation."""

    dew_point_c: float
    spread_c: float
    risk_tier: CondensationTier
    risk_tier_te: str


def evaluate_condensation_risk(temp_c: float, rh_pct: float) -> CondensationEvaluation:
    """Compute exact Magnus-Tetens `Td`, spread `ΔT = T - Td`, and condensation risk tier."""
    t = max(-100.0, min(150.0, float(temp_c)))
    rh = max(0.5, min(100.0, float(rh_pct)))
    gamma = math.log(rh / 100.0) + (MAGNUS_A * t) / (MAGNUS_B + t)
    td = (MAGNUS_B * gamma) / max(1e-6, MAGNUS_A - gamma)
    spread = max(0.0, t - td)

    if spread < 1.0:
        tier: CondensationTier = "CRITICAL"
    elif spread < 2.0:
        tier = "HIGH"
    elif spread < 5.0:
        tier = "MODERATE"
    elif spread < 8.0:
        tier = "LOW"
    else:
        tier = "NONE"

    return CondensationEvaluation(
        dew_point_c=round(td, 3),
        spread_c=round(spread, 3),
        risk_tier=tier,
        risk_tier_te=CONDENSATION_TIER_TE[tier],
    )
