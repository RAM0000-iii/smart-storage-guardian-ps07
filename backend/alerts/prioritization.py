"""Item 12: Transparent Weighted Inspection Prioritization Queue (`priority_score` 0-100).

Combines:
- Spoilage & Pest Risk (max & mean, up to 34 pts)
- 3D Spatial Hotspot Severity (up to 18 pts)
- Condensation Dew-Point Tier (up to 14 pts)
- EWMA / CUSUM Abnormal Trend Drift (up to 10 pts)
- ARIMA Imminent Breach ETA (up to 10 pts)
- Cumulative Stress Exposure (up to 7 pts)
- Sensor Reliability / Quarantine Penalty (up to 7 pts; quarantined faults get an immediate maintenance floor)
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any


def _urgency_labels(score: float, is_quarantined: bool) -> tuple[str, str]:
    if is_quarantined:
        return "Sensor Maintenance Required", "సెన్సార్ మరమ్మతు అవసరం"
    if score >= 75.0:
        return "Immediate Inspection (<1 hr)", "తక్షణ తనిఖీ (<1 గం.)"
    if score >= 50.0:
        return "High Priority (Within 4 hrs)", "అధిక ప్రాధాన్యత (4 గం. లోపు)"
    if score >= 28.0:
        return "Scheduled Check (Today)", "ఈరోజు పరిశీలించండి"
    return "Routine Patrol", "సాధారణ పర్యవేక్షణ"


def compute_zone_priority_item(entry: Mapping[str, Any]) -> dict[str, Any]:
    """Compute transparent 0-100 `priority_score` and component weight breakdown for one zone/batch."""
    batch_id = str(entry.get("batch_id") or "PADDY-2026-01")
    zone_id = str(entry.get("zone_id") or "ZONE-MID")
    is_q = bool(entry.get("is_quarantined"))
    rel = float(entry.get("reliability_score") if entry.get("reliability_score") is not None else 100.0)

    spoil = float(entry.get("spoilage_risk_score") or 0.0)
    pest = float(entry.get("pest_risk_score") or 0.0)
    base_risk = float(entry.get("risk_score") or max(spoil, pest))

    # 1. Spoilage / Pest component (0..34)
    comp_bio = min(34.0, (0.65 * max(spoil, pest, base_risk) + 0.35 * (0.5 * (spoil + pest))) * 0.34)

    # 2. Spatial Hotspot component (0..18)
    hs_conf = bool(entry.get("hotspot_confirmed"))
    delta_s = max(0.0, float(entry.get("delta_spatial_c") or 0.0))
    comp_hotspot = min(18.0, (11.0 if hs_conf else 0.0) + min(7.0, delta_s * 1.4))

    # 3. Condensation risk component (0..14)
    cond_tier = str(entry.get("condensation_tier") or "NONE").upper()
    comp_cond = {"CRITICAL": 14.0, "HIGH": 10.5, "MODERATE": 5.5, "LOW": 1.5}.get(cond_tier, 0.0)

    # 4. EWMA / CUSUM drift component (0..10)
    comp_spc = 10.0 if bool(entry.get("ewma_cusum_breach")) else 0.0

    # 5. ARIMA breach ETA component (0..10)
    eta = entry.get("breach_eta_hours")
    if eta is not None and float(eta) >= 0.0:
        eta_f = float(eta)
        comp_eta = 10.0 if eta_f <= 2.0 else max(0.0, min(10.0, (24.0 - eta_f) / 22.0 * 9.0))
    else:
        comp_eta = 0.0

    # 6. Cumulative exposure component (0..7)
    deg_h = max(0.0, float(entry.get("exposure_degree_hours") or 0.0))
    rh_h = max(0.0, float(entry.get("exposure_rh_hours") or 0.0))
    comp_exp = min(7.0, deg_h * 0.25 + rh_h * 0.35)

    # 7. Sensor reliability penalty (0..7 normal; quarantined sensor faults get hardware-maintenance urgency)
    comp_rel = min(7.0, max(0.0, (100.0 - rel) * 0.18))

    if is_q:
        # Faulty sensor cannot verify grain safety -> assign transparent maintenance priority without faking spoilage
        total = round(min(100.0, max(48.0, 48.0 + comp_rel * 2.0 + comp_exp)), 1)
    else:
        total = round(
            min(100.0, comp_bio + comp_hotspot + comp_cond + comp_spc + comp_eta + comp_exp + comp_rel),
            1,
        )

    urg_en, urg_te = _urgency_labels(total, is_q)

    return {
        "batch_id": batch_id,
        "zone_id": zone_id,
        "priority_score": total,
        "is_quarantined": is_q,
        "reason_code": str(entry.get("reason_code") or ("SENSOR_FAULT_DROPOUT_OFFLINE" if is_q else "NORMAL_SAFE_BASELINE")),
        "urgency_label_en": urg_en,
        "urgency_label_te": urg_te,
        "recommended_action_en": str(entry.get("recommended_action_en") or "Inspect zone and verify stack condition."),
        "recommended_action_te": str(entry.get("recommended_action_te") or "జోన్‌ను తనిఖీ చేసి బస్తాల స్థితిని నిర్ధారించండి."),
        "breakdown": {
            "spoilage_pest_pts": round(comp_bio, 2),
            "hotspot_pts": round(comp_hotspot, 2),
            "condensation_pts": round(comp_cond, 2),
            "ewma_cusum_pts": round(comp_spc, 2),
            "arima_eta_pts": round(comp_eta, 2),
            "exposure_pts": round(comp_exp, 2),
            "reliability_penalty_pts": round(comp_rel, 2),
        },
    }


def compute_inspection_priority_queue(entries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Score and rank zones/batches descending by `priority_score` (`1` = highest priority)."""
    scored = [compute_zone_priority_item(e) for e in entries]
    scored.sort(key=lambda item: (-float(item["priority_score"]), str(item["zone_id"])))
    for idx, item in enumerate(scored, start=1):
        item["rank"] = idx
    return scored
