"""Item 3: Capacitive Grain-Moisture Probe Calibration (ADC -> % MC) & EMC Sanity Cross-Check
(Chung-Pfost & ASABE Modified Henderson Sorption Isotherms).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

GrainKind = Literal["paddy", "wheat"]

# ASABE D245.6 Modified Henderson constants: (K, N, C)
_HENDERSON_CONSTANTS: dict[str, tuple[float, float, float]] = {
    "paddy": (1.9187e-5, 2.4451, 51.161),
    "wheat": (2.3007e-5, 2.2857, 55.815),
}

# ASABE D245.6 Chung-Pfost constants (dry-basis % form):
# RH = exp( (-A / (T + C)) * exp(-B * M_db) )  =>  M_db = -(1 / B) * ln( -(T + C) * ln(RH) / A )
_CHUNG_PFOST_CONSTANTS: dict[str, tuple[float, float, float]] = {
    "paddy": (594.61, 0.21732, 35.703),
    "wheat": (529.43, 0.17609, 50.998),
}


@dataclass(frozen=True, slots=True)
class MoistureEMCSanityCheck:
    """Equilibrium Moisture Content (EMC) sanity cross-check against physical moisture probe."""

    measured_moisture_pct: float | None
    emc_henderson_pct: float | None
    emc_chung_pfost_pct: float | None
    emc_consensus_pct: float | None
    divergence_pct: float | None
    sanity_status: str
    note_en: str
    note_te: str


def adc_to_grain_moisture_pct(
    raw_adc: int | float | None,
    *,
    dry_air_adc: int = 3250,
    wet_saturated_adc: int = 1280,
    dry_mc_pct: float = 8.5,
    wet_mc_pct: float = 25.5,
) -> float | None:
    """Convert ESP32 12-bit capacitive probe ADC reading (GPIO 34 / 35) to % Grain Moisture Content (wb).

    Returns `None` on open-rail (>= 4050) or shorted-ground (<= 80) faults so faulty probes
    never emit fake moisture percentages.
    """
    if raw_adc is None:
        return None
    val = float(raw_adc)
    if not math.isfinite(val) or val <= 80.0 or val >= 4050.0:
        return None

    span_adc = float(dry_air_adc - wet_saturated_adc)
    if abs(span_adc) < 1.0:
        return None
    norm = (float(dry_air_adc) - val) / span_adc
    norm_clamped = max(0.0, min(1.15, norm))
    # Gentle dielectric nonlinearity curve typical of v1.2/v2.0 capacitive grain/soil blades
    mc = dry_mc_pct + (wet_mc_pct - dry_mc_pct) * (norm_clamped ** 1.08)
    return round(max(5.0, min(38.0, mc)), 2)


def compute_modified_henderson_emc_pct(
    temp_c: float,
    rh_pct: float,
    grain_type: str = "paddy",
) -> float:
    """ASABE Modified Henderson EMC (% wet basis)."""
    aw = max(0.05, min(0.99, float(rh_pct) / 100.0))
    k_c, n_c, c_c = _HENDERSON_CONSTANTS.get(grain_type, _HENDERSON_CONSTANTS["paddy"])
    denom = max(1e-9, k_c * max(5.0, float(temp_c) + c_c))
    emc_db = (-math.log(1.0 - aw) / denom) ** (1.0 / n_c)
    emc_wb = (100.0 * emc_db) / (100.0 + emc_db)
    return round(max(4.0, min(32.0, emc_wb)), 2)


def compute_chung_pfost_emc_pct(
    temp_c: float,
    rh_pct: float,
    grain_type: str = "paddy",
) -> float:
    """ASABE Chung-Pfost EMC (% wet basis)."""
    aw = max(0.05, min(0.99, float(rh_pct) / 100.0))
    a_c, b_c, c_c = _CHUNG_PFOST_CONSTANTS.get(grain_type, _CHUNG_PFOST_CONSTANTS["paddy"])
    arg = max(1e-9, -(float(temp_c) + c_c) * math.log(aw) / a_c)
    emc_db = max(1.0, -(1.0 / b_c) * math.log(arg))
    emc_wb = (100.0 * emc_db) / (100.0 + emc_db)
    return round(max(4.0, min(32.0, emc_wb)), 2)


def evaluate_moisture_emc_sanity(
    *,
    measured_moisture_pct: float | None,
    temp_c: float | None,
    rh_pct: float | None,
    grain_type: str = "paddy",
) -> MoistureEMCSanityCheck:
    """Cross-check physical capacitive probe moisture against Chung-Pfost & Modified Henderson EMC.

    Strictly used as a diagnostic sanity indicator (never replaces physical probe readings).
    """
    if temp_c is None or rh_pct is None or not (math.isfinite(temp_c) and math.isfinite(rh_pct)):
        return MoistureEMCSanityCheck(
            measured_moisture_pct=measured_moisture_pct,
            emc_henderson_pct=None,
            emc_chung_pfost_pct=None,
            emc_consensus_pct=None,
            divergence_pct=None,
            sanity_status="EMC_UNAVAILABLE",
            note_en="Ambient Temp/RH unavailable for EMC sanity cross-check.",
            note_te="EMC తనిఖీకి గాలి ఉష్ణోగ్రత/తేమ అందుబాటులో లేదు.",
        )

    emc_h = compute_modified_henderson_emc_pct(temp_c, rh_pct, grain_type)
    emc_cp = compute_chung_pfost_emc_pct(temp_c, rh_pct, grain_type)
    consensus = round(0.5 * (emc_h + emc_cp), 2)

    if measured_moisture_pct is None or not math.isfinite(float(measured_moisture_pct)):
        return MoistureEMCSanityCheck(
            measured_moisture_pct=None,
            emc_henderson_pct=emc_h,
            emc_chung_pfost_pct=emc_cp,
            emc_consensus_pct=consensus,
            divergence_pct=None,
            sanity_status="PROXY_ONLY",
            note_en=f"No direct kernel probe attached — using EMC equilibrium proxy ({consensus:.1f}% wb).",
            note_te=f"ధాన్యం తేమ ప్రోబ్ లేదు — అంచనా EMC సూచిక ({consensus:.1f}% wb) ఉపయోగించబడుతోంది.",
        )

    meas = round(float(measured_moisture_pct), 2)
    div = round(meas - consensus, 2)

    if abs(div) <= 3.2:
        return MoistureEMCSanityCheck(
            measured_moisture_pct=meas,
            emc_henderson_pct=emc_h,
            emc_chung_pfost_pct=emc_cp,
            emc_consensus_pct=consensus,
            divergence_pct=div,
            sanity_status="CONSISTENT",
            note_en=f"Probe moisture ({meas:.1f}%) aligns with Chung-Pfost/Henderson EMC ({consensus:.1f}%).",
            note_te=f"ప్రోబ్ తేమ ({meas:.1f}%) మరియు EMC అంచనా ({consensus:.1f}%) సరిపోలాయి.",
        )

    if div > 3.2:
        return MoistureEMCSanityCheck(
            measured_moisture_pct=meas,
            emc_henderson_pct=emc_h,
            emc_chung_pfost_pct=emc_cp,
            emc_consensus_pct=consensus,
            divergence_pct=div,
            sanity_status="DIVERGENT_WET_KERNEL",
            note_en=(
                f"Kernel probe ({meas:.1f}%) exceeds air-equilibrium EMC ({consensus:.1f}%) by {div:+.1f}% — "
                "indicates localized wet grain pocket or probe contact drift."
            ),
            note_te=(
                f"ధాన్యం ప్రోబ్ తేమ ({meas:.1f}%) గాలి EMC ({consensus:.1f}%) కంటే {div:+.1f}% ఎక్కువగా ఉంది — "
                "లోపలి తేమ బస్తాలను లేదా ప్రోబ్ అమరికను తనిఖీ చేయండి."
            ),
        )

    return MoistureEMCSanityCheck(
        measured_moisture_pct=meas,
        emc_henderson_pct=emc_h,
        emc_chung_pfost_pct=emc_cp,
        emc_consensus_pct=consensus,
        divergence_pct=div,
        sanity_status="CHECK_PROBE_CALIBRATION",
        note_en=(
            f"Kernel probe ({meas:.1f}%) reads {abs(div):.1f}% drier than ambient EMC ({consensus:.1f}%) — "
            "freshly dried grain or loose probe-to-grain contact."
        ),
        note_te=(
            f"ధాన్యం ప్రోబ్ తేమ ({meas:.1f}%) గాలి EMC ({consensus:.1f}%) కంటే తక్కువగా ఉంది — "
            "ప్రోబ్ ధాన్యానికి సరిగ్గా తాకుతుందో లేదో చూడండి."
        ),
    )
