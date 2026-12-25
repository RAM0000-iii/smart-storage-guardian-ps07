"""Item 11: Standardized Explainable Alerts (Reason Codes, Bilingual Explanations, Structured Evidence & Actions)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

REASON_CODE_ENUMS: tuple[str, ...] = (
    "CONDENSATION_DEWPOINT_CRITICAL",
    "CONDENSATION_DEWPOINT_HIGH",
    "EWMA_MOISTURE_DRIFT",
    "CUSUM_TEMP_SHIFT",
    "SPATIAL_HOTSPOT_DETECTED",
    "PEST_COUPLED_ANOMALY",
    "SPOILAGE_HIGH_EXPOSURE",
    "FORECAST_BREACH_IMMINENT",
    "SENSOR_FAULT_FLATLINE",
    "SENSOR_FAULT_OUT_OF_RANGE",
    "SENSOR_FAULT_SPIKE_ANOMALY",
    "SENSOR_FAULT_DROPOUT_OFFLINE",
    "SENSOR_FAULT_EXCESSIVE_NOISE",
    "SENSOR_FAULT_CROSS_DRIFT",
    "THERMAL_CRITICAL_THRESHOLD",
    "ELEVATED_MICROCLIMATE_STRESS",
    "NORMAL_SAFE_BASELINE",
)

_ZONE_EN = {
    "ZONE-UPPER": "Upper Headspace / Bay A",
    "ZONE-MID": "Middle Core Stack / Bay B",
    "ZONE-LOWER": "Lower Plinth Stack / Bay C",
}
_ZONE_TE = {
    "ZONE-UPPER": "పై భాగం (బే A)",
    "ZONE-MID": "మధ్య భాగం (బే B)",
    "ZONE-LOWER": "కింది భాగం (బే C)",
}


@dataclass(frozen=True, slots=True)
class ExplainableAlertMetadata:
    """Complete structured explainability bundle attached to risk evaluations and persisted alerts."""

    reason_code: str
    explanation_en: str
    explanation_te: str
    evidence: dict[str, Any]
    recommended_action_en: str
    recommended_action_te: str


def _map_fault_code(quarantine_reason: str | None) -> str:
    q = str(quarantine_reason or "DROPOUT/OFFLINE").upper()
    if "FLATLINE" in q or "STUCK" in q:
        return "SENSOR_FAULT_FLATLINE"
    if "OUT_OF_RANGE" in q or "IMPLAUSIBLE" in q:
        return "SENSOR_FAULT_OUT_OF_RANGE"
    if "SPIKE" in q:
        return "SENSOR_FAULT_SPIKE_ANOMALY"
    if "NOISE" in q:
        return "SENSOR_FAULT_EXCESSIVE_NOISE"
    if "DRIFT" in q:
        return "SENSOR_FAULT_CROSS_DRIFT"
    return "SENSOR_FAULT_DROPOUT_OFFLINE"


def build_explainable_alert_metadata(
    *,
    zone_id: str,
    grain_type: str,
    risk_level: str,
    is_quarantined: bool,
    quarantine_reason: str | None,
    temp_c: float | None,
    rh_pct: float | None,
    moisture_pct: float | None,
    gas_ppm: float | None,
    dew_point_c: float | None,
    condensation_margin_c: float | None,
    condensation_tier: str | None,
    hotspot_confirmed: bool,
    delta_spatial_c: float,
    pest_risk_score: float | None,
    spoilage_risk_score: float | None,
    indicator_flags: Sequence[str],
    ewma_cusum: Mapping[str, Any] | None,
    breach_eta_hours: float | None,
    exposure_degree_hours: float,
    reliability_score: float | None,
) -> ExplainableAlertMetadata:
    """Determine dominant `reason_code`, exact numeric evidence JSON, and bilingual EN/Telugu guidance."""
    z_en = _ZONE_EN.get(zone_id, zone_id)
    z_te = _ZONE_TE.get(zone_id, zone_id)
    base_t = 28.2 if grain_type == "paddy" else 27.5
    base_mc = 12.8 if grain_type == "paddy" else 12.2
    base_gas = 455.0 if grain_type == "paddy" else 445.0
    safe_mc = 14.0 if grain_type == "paddy" else 14.5

    drift_flags = (
        list(ewma_cusum.get("active_drift_flags") or [])
        if isinstance(ewma_cusum, Mapping)
        else []
    )

    evidence: dict[str, Any] = {
        "zone_id": zone_id,
        "grain_type": grain_type,
        "risk_level": risk_level,
        "is_quarantined": is_quarantined,
        "quarantine_reason": quarantine_reason,
        "temperature_c": temp_c,
        "baseline_temp_c": base_t,
        "humidity_pct": rh_pct,
        "moisture_or_emc_pct": moisture_pct,
        "baseline_moisture_pct": base_mc,
        "safe_moisture_limit_pct": safe_mc,
        "gas_proxy_ppm": gas_ppm,
        "dew_point_c": dew_point_c,
        "condensation_margin_c": condensation_margin_c,
        "condensation_tier": condensation_tier,
        "hotspot_confirmed": hotspot_confirmed,
        "delta_spatial_c": round(float(delta_spatial_c), 2),
        "pest_risk_score": pest_risk_score,
        "spoilage_risk_score": spoilage_risk_score,
        "indicator_flags": list(indicator_flags),
        "spc_drift_flags": drift_flags,
        "predicted_breach_eta_hours": breach_eta_hours,
        "exposure_degree_hours": round(float(exposure_degree_hours), 2),
        "reliability_score": reliability_score,
    }

    # 1. Quarantined / Sensor Faults -> Maintenance alert (never spoilage!)
    if is_quarantined or risk_level == "DATA_UNAVAILABLE":
        rc = _map_fault_code(quarantine_reason)
        raw_t_txt = f"{temp_c:.1f}°C" if temp_c is not None else "null"
        rel_txt = f"{reliability_score:.0f}/100" if reliability_score is not None else "degraded"
        exp_en = (
            f"[{rc}] Sensor telemetry in {z_en} was quarantined ({quarantine_reason or 'OFFLINE'}, "
            f"observed T={raw_t_txt}, reliability {rel_txt}). Analytics and ARIMA paused to prevent false spoilage alarms."
        )
        exp_te = (
            f"[{rc}] {z_te} లో సెన్సార్ రీడింగ్ వేరుచేయబడింది ({quarantine_reason or 'OFFLINE'}, "
            f"ఉష్ణోగ్రత={raw_t_txt}, విశ్వసనీయత {rel_txt}). తప్పుడు హెచ్చరికలను నివారించేందుకు విశ్లేషణ తాత్కాలికంగా నిలిపివేయబడింది."
        )
        act_en = "Inspect ESP32 sensor harness, GPIO connector seating, and power rail; verify stack temperature manually."
        act_te = "ESP32 సెన్సార్ వైరింగ్, కనెక్టర్ మరియు పవర్‌ను తనిఖీ చేసి, ధాన్యం బస్తాలను మాన్యువల్‌గా పరిశీలించండి."
        return ExplainableAlertMetadata(rc, exp_en, exp_te, evidence, act_en, act_te)

    t_v = float(temp_c) if temp_c is not None else base_t
    rh_v = float(rh_pct) if rh_pct is not None else 62.0
    mc_v = float(moisture_pct) if moisture_pct is not None else base_mc
    gas_v = float(gas_ppm) if gas_ppm is not None else base_gas
    td_v = float(dew_point_c if dew_point_c is not None else (t_v - 7.0))
    sp_v = float(condensation_margin_c if condensation_margin_c is not None else (t_v - td_v))

    # 2. Extreme thermal critical threshold takes priority over secondary pest/condensation notes
    if risk_level == "CRITICAL" and t_v >= 45.0:
        rc = "THERMAL_CRITICAL_THRESHOLD"
        exp_en = f"Critical thermal condition in {z_en}: T={t_v:.1f}°C (baseline {base_t:.1f}°C), RH={rh_v:.1f}%."
        exp_te = f"{z_te} లో తీవ్ర ఉష్ణోగ్రత ప్రమాదం: T={t_v:.1f}°C (సాధారణం {base_t:.1f}°C), RH={rh_v:.1f}%."
        act_en = "Activate emergency exhaust cooling immediately and inspect stacks for heat damage."
        act_te = "వెంటనే అత్యవసర ఎగ్జాస్ట్ కూలింగ్ ఆన్ చేసి బస్తాలను తనిఖీ చేయండి."
        return ExplainableAlertMetadata(rc, exp_en, exp_te, evidence, act_en, act_te)

    # 3. Critical / High Dew-Point Condensation
    if condensation_tier == "CRITICAL" or sp_v < 1.0:
        rc = "CONDENSATION_DEWPOINT_CRITICAL"
        exp_en = (
            f"Dew-point spread in {z_en} dropped to {sp_v:.1f}°C (Air {t_v:.1f}°C vs Dew Point {td_v:.1f}°C at {rh_v:.1f}% RH; "
            "critical limit <1.0°C), creating immediate surface moisture condensation risk."
        )
        exp_te = (
            f"{z_te} లో డ్యూ-పాయింట్ తేడా {sp_v:.1f}°C కు పడిపోయింది (గాలి {t_v:.1f}°C, డ్యూ-పాయింట్ {td_v:.1f}°C, తేమ {rh_v:.1f}%; "
            "ప్రమాద పరిమితి <1.0°C). బస్తాలపై నీటి బిందువులు ఏర్పడే తీవ్ర ప్రమాదం ఉంది."
        )
        act_en = "Run dry-air exhaust ventilation immediately when outdoor dew point is lower and inspect top/wall sacks."
        act_te = "బయట గాలి పొడిగా ఉన్నప్పుడు వెంటనే ఎగ్జాస్ట్ వెంటిలేషన్ ఆన్ చేసి, పై బస్తాల తేమను తనిఖీ చేయండి."
        return ExplainableAlertMetadata(rc, exp_en, exp_te, evidence, act_en, act_te)

    # 4. Coupled Insect / Pest Anomaly
    if "INSECT_METABOLIC_SURGE" in indicator_flags or (
        (pest_risk_score or 0.0) >= 65.0 and gas_v >= 750.0 and delta_spatial_c >= 2.8
    ):
        rc = "PEST_COUPLED_ANOMALY"
        exp_en = (
            f"Coupled insect-activity signature in {z_en}: spatial thermal delta +{delta_spatial_c:.1f}°C above silo median "
            f"with MQ135 gas proxy at {gas_v:.0f} ppm (baseline ~{base_gas:.0f} ppm, pest risk {(pest_risk_score or 0.0):.0f}/100)."
        )
        exp_te = (
            f"{z_te} లో పురుగుల శ్వాసక్రియ సంకేతం: ఇతర బేల కంటే +{delta_spatial_c:.1f}°C అధిక వేడి మరియు "
            f"MQ135 గ్యాస్ {gas_v:.0f} ppm (సాధారణం ~{base_gas:.0f} ppm, పురుగుల ప్రమాద స్కోరు {(pest_risk_score or 0.0):.0f}/100)."
        )
        act_en = "Draw spear samples from warm core sacks to check for insect activity and aerate the localized pocket."
        act_te = "వేడిగా ఉన్న మధ్య బస్తాల నుండి నమూనాలు తీసి పురుగుల ఉనికిని తనిఖీ చేసి, గాలి ప్రసరణ కల్పించండి."
        return ExplainableAlertMetadata(rc, exp_en, exp_te, evidence, act_en, act_te)

    # 4. Confirmed 3D Spatial Hotspot
    if hotspot_confirmed or delta_spatial_c >= 3.5:
        rc = "SPATIAL_HOTSPOT_DETECTED"
        exp_en = (
            f"Confirmed 3D spatial hotspot in {z_en}: sensor temperature {t_v:.1f}°C diverges by "
            f"{delta_spatial_c:+.1f}°C from silo median (baseline {base_t:.1f}°C)."
        )
        exp_te = (
            f"{z_te} లో 3D స్థానిక హాట్‌స్పాట్ నిర్ధారించబడింది: ఉష్ణోగ్రత {t_v:.1f}°C గిడ్డంగి సగటు కంటే "
            f"{delta_spatial_c:+.1f}°C ఎక్కువగా ఉంది (సాధారణ స్థాయి {base_t:.1f}°C)."
        )
        act_en = "Open aisle aeration louvers, unstack surrounding sacks to release trapped core heat, and re-probe."
        act_te = "వెంటిలేషన్ తెరిచి, వేడి బస్తాల మధ్య గాలి తగిలేలా విడదీసి మళ్ళీ ఉష్ణోగ్రతను తనిఖీ చేయండి."
        return ExplainableAlertMetadata(rc, exp_en, exp_te, evidence, act_en, act_te)

    # 5. Fungal Spoilage / High Exposure
    if "FUNGAL_MOLD_CONDITIONS" in indicator_flags or (
        (spoilage_risk_score or 0.0) >= 65.0 and mc_v >= safe_mc
    ):
        rc = "SPOILAGE_HIGH_EXPOSURE"
        exp_en = (
            f"Sustained mold-favorable exposure in {z_en}: moisture/EMC {mc_v:.1f}% (safe <={safe_mc:.1f}%), "
            f"RH {rh_v:.1f}%, spoilage risk {(spoilage_risk_score or 0.0):.0f}/100 ({exposure_degree_hours:.1f} °C·h thermal exposure)."
        )
        exp_te = (
            f"{z_te} లో అధిక తేమ ప్రభావం: ధాన్యం తేమ/EMC {mc_v:.1f}% (సురక్షిత పరిమితి <={safe_mc:.1f}%), "
            f"గాలి తేమ {rh_v:.1f}%, చెడిపోయే ప్రమాద స్కోరు {(spoilage_risk_score or 0.0):.0f}/100 ({exposure_degree_hours:.1f} °C·h)."
        )
        act_en = "Schedule immediate dry-hour aeration, inspect dunnage/tarpaulins for dampness, and draw moisture samples."
        act_te = "వెంటనే పొడి గాలి ప్రసరణ ఏర్పాటు చేసి, కింది బస్తాల తేమను తనిఖీ చేసి నమూనా పరీక్షకు పంపండి."
        return ExplainableAlertMetadata(rc, exp_en, exp_te, evidence, act_en, act_te)

    # 6. EWMA Moisture Drift / CUSUM Temperature Shift
    if any("MOISTURE" in f or "HUMIDITY" in f for f in drift_flags):
        rc = "EWMA_MOISTURE_DRIFT"
        exp_en = (
            f"EWMA/CUSUM upward moisture drift in {z_en}: moisture/EMC reached {mc_v:.1f}% against "
            f"{base_mc:.1f}% baseline (RH {rh_v:.1f}%)."
        )
        exp_te = (
            f"{z_te} లో EWMA/CUSUM తేమ పెరుగుదల గుర్తించబడింది: తేమ/EMC {base_mc:.1f}% సాధారణ స్థాయి నుండి "
            f"{mc_v:.1f}% కు పెరిగింది (గాలి తేమ {rh_v:.1f}%)."
        )
        act_en = "Check roof/shutter seals for humid air ingress and run preventive aeration during low-RH afternoon hours."
        act_te = "గోదాము తలుపులు/పైకప్పు లీకులను సరిచూసి, మధ్యాహ్నం పొడి గాలి ఉన్నప్పుడు వెంటిలేషన్ నడపండి."
        return ExplainableAlertMetadata(rc, exp_en, exp_te, evidence, act_en, act_te)

    if any("TEMPERATURE" in f for f in drift_flags):
        rc = "CUSUM_TEMP_SHIFT"
        exp_en = (
            f"CUSUM upward thermal shift in {z_en}: temperature shifted to {t_v:.1f}°C from {base_t:.1f}°C baseline."
        )
        exp_te = (
            f"{z_te} లో CUSUM ఉష్ణోగ్రత పెరుగుదల: సాధారణ {base_t:.1f}°C నుండి {t_v:.1f}°C కు వేడి పెరిగింది."
        )
        act_en = "Verify internal grain core probe trend and increase cross-ventilation across the bay."
        act_te = "ధాన్యం కోర్ ప్రోబ్ రీడింగ్‌ను సరిచూసి ఆ బేలో గాలి ప్రసరణ పెంచండి."
        return ExplainableAlertMetadata(rc, exp_en, exp_te, evidence, act_en, act_te)

    # 7. ARIMA Forecast Imminent Breach
    if breach_eta_hours is not None and 0.0 < breach_eta_hours <= 12.0:
        rc = "FORECAST_BREACH_IMMINENT"
        exp_en = (
            f"ARIMA forecast predicts threshold breach in {z_en} within {breach_eta_hours:.1f} hours "
            f"(current T={t_v:.1f}°C, RH={rh_v:.1f}%)."
        )
        exp_te = (
            f"{z_te} లో రాబోయే {breach_eta_hours:.1f} గంటల్లో సురక్షిత పరిమితి దాటే అవకాశం ఉందని ARIMA అంచనా వేస్తోంది "
            f"(ప్రస్తుతం T={t_v:.1f}°C, RH={rh_v:.1f}%)."
        )
        act_en = "Initiate pre-emptive ventilation cycle before threshold breach occurs."
        act_te = "ప్రమాద పరిమితి దాటకముందే ముందస్తు వెంటిలేషన్ ప్రారంభించండి."
        return ExplainableAlertMetadata(rc, exp_en, exp_te, evidence, act_en, act_te)

    # 8. Critical / Elevated or Normal fallback
    if risk_level == "CRITICAL":
        rc = "THERMAL_CRITICAL_THRESHOLD"
        exp_en = f"Critical thermal condition in {z_en}: T={t_v:.1f}°C (baseline {base_t:.1f}°C), RH={rh_v:.1f}%."
        exp_te = f"{z_te} లో తీవ్ర ఉష్ణోగ్రత ప్రమాదం: T={t_v:.1f}°C (సాధారణం {base_t:.1f}°C), RH={rh_v:.1f}%."
        act_en = "Activate emergency exhaust cooling immediately and inspect stacks for heat damage."
        act_te = "వెంటనే అత్యవసర ఎగ్జాస్ట్ కూలింగ్ ఆన్ చేసి బస్తాలను తనిఖీ చేయండి."
        return ExplainableAlertMetadata(rc, exp_en, exp_te, evidence, act_en, act_te)

    if risk_level in ("HIGH", "MODERATE"):
        rc = "CONDENSATION_DEWPOINT_HIGH" if condensation_tier == "HIGH" else "ELEVATED_MICROCLIMATE_STRESS"
        exp_en = (
            f"Elevated storage stress in {z_en}: T={t_v:.1f}°C (baseline {base_t:.1f}°C), RH={rh_v:.1f}%, "
            f"moisture/EMC {mc_v:.1f}%, dew-point spread {sp_v:.1f}°C."
        )
        exp_te = (
            f"{z_te} లో పెరిగిన నిల్వ ఒత్తిడి: ఉష్ణోగ్రత {t_v:.1f}°C, తేమ {rh_v:.1f}%, "
            f"EMC {mc_v:.1f}%, డ్యూ-పాయింట్ తేడా {sp_v:.1f}°C."
        )
        act_en = "Aerate bay during dry ambient hours and inspect sack tiers."
        act_te = "పొడి వాతావరణ సమయంలో గాలి ప్రసరణ కల్పించి బస్తాలను పరిశీలించండి."
        return ExplainableAlertMetadata(rc, exp_en, exp_te, evidence, act_en, act_te)

    return ExplainableAlertMetadata(
        reason_code="NORMAL_SAFE_BASELINE",
        explanation_en=(
            f"Safe baseline microclimate in {z_en}: T={t_v:.1f}°C (baseline {base_t:.1f}°C), "
            f"RH={rh_v:.1f}%, moisture/EMC {mc_v:.1f}%, dew-point spread {sp_v:.1f}°C."
        ),
        explanation_te=(
            f"{z_te} లో సురక్షిత నిల్వ వాతావరణం: T={t_v:.1f}°C, RH={rh_v:.1f}%, "
            f"EMC {mc_v:.1f}%, డ్యూ-పాయింట్ తేడా {sp_v:.1f}°C."
        ),
        evidence=evidence,
        recommended_action_en="Continue scheduled routine godown monitoring.",
        recommended_action_te="సాధారణ రోజువారీ గోదాము పర్యవేక్షణను కొనసాగించండి.",
    )
