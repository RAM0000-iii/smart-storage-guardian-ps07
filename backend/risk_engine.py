"""Self-Contained 8-Stage Hybrid Risk & Decision Engine for Smart Storage Guardian.

Pipeline stages:
0. Pre-Scoring Sensor Fault Guard (runs FIRST — never scores faulty sensors as LOW/SAFE)
1. Storage Physics: Magnus-Tetens dew point & condensation margin, ASABE Modified Henderson
   estimated EMC (paddy/wheat), and water_activity_proxy (always labeled as environmental proxies)
2. Smoothing & Cross-Zone Analysis: moving-average / 3-point median gust filtering, slopes,
   cross-zone delta_T (>3.5°C localized hot spot), and grain_probe_temp_c vs ceiling temp delta
3. Weighted Risk Score (0-100) + Cumulative Spoilage Index (CSI)
4. Linear Regression 6h Forecast (forecast_temp_6h, forecast_rh_6h)
5. Random Forest 12h Risk Classifier (backend/artifacts/rf_risk_model.pkl) + Physics/ML disagreement
6. Explainable Bilingual Decision Tree (top_contributors, English + UTF-8 Telugu, hardware_twin,
   and strict honest disclaimer)
7. Fixed-Threshold Comparison (T > 35.0°C or RH > 75.0%) for Alarm Race proof
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from statistics import median
from typing import Any

import numpy as np

from backend.portable import Forest

from backend.alerts.explainable_alerts import build_explainable_alert_metadata
from backend.analytics.condensation import evaluate_condensation_risk
from backend.analytics.moisture_emc import evaluate_moisture_emc_sanity
from backend.analytics.mq135_gas import MQ135CalibrationConfig, MQ135StreamState, process_mq135_reading
from backend.analytics.pest_spoilage import AsyncAnomalyScorer, evaluate_pest_and_spoilage_indicators
from backend.analytics.rh_trends import compute_rh_trend_analysis
from backend.analytics.sensor_validation import SensorCalibrationStore
from backend.analytics.spatial_hotspot import SpatialHotspotDetector
from backend.analytics.trend_spc import EWMACusumManager
from backend.schemas import (
    HONEST_DISCLAIMER,
    ORDERED_ZONES,
    BilingualTextPayload,
    DataStatus,
    FeatureContributionPayload,
    GrainType,
    HardwareTwinState,
    LedColor,
    MoistureSanityPayload,
    RiskAssessmentPayload,
    RiskLevel,
    SensorReadingPayload,
    ZoneId,
    parse_utc_timestamp,
)

BACKEND_DIR = Path(__file__).resolve().parent
RF_ARTIFACT_PATH = BACKEND_DIR / "artifacts" / "forest.json"

FEATURE_NAMES: tuple[str, ...] = (
    "eff_temp_c",
    "eff_rh_pct",
    "dew_point_c",
    "condensation_margin_c",
    "estimated_emc_pct",
    "water_activity_proxy",
    "cross_zone_delta_t_c",
    "probe_delta_c",
    "cumulative_spoilage_index",
    "gas_proxy_ppm",
    "temp_slope_c_per_hr",
    "rh_slope_pct_per_hr",
    "forecast_rh_6h",
    "storage_days",
)

# ASABE D245.6 Modified Henderson sorption constants (wet-basis environmental proxy)
_HENDERSON_CONSTANTS: dict[str, tuple[float, float, float]] = {
    "paddy": (1.9187e-5, 2.4451, 51.161),
    "wheat": (2.3007e-5, 2.2857, 55.815),
}

_ZONE_LABELS_EN: dict[str, str] = {
    "ZONE-UPPER": "Upper Headspace / Top Stack",
    "ZONE-MID": "Middle Core Stack",
    "ZONE-LOWER": "Lower Floor / Bottom Stack",
}

_ZONE_LABELS_TE: dict[str, str] = {
    "ZONE-UPPER": "పై భాగం (టాప్ స్టాక్)",
    "ZONE-MID": "మధ్య భాగం (మిడిల్ స్టాక్)",
    "ZONE-LOWER": "కింది భాగం (బాటమ్ స్టాక్)",
}

_CACHED_RF_BUNDLE: dict[str, Any] | None = None
_CACHED_RF_MTIME: float | None = None
_RF_LOAD_ERROR: str | None = None


def load_rf_model(*, force_reload: bool = False) -> dict[str, Any] | None:
    """Load and cache portable `backend/artifacts/forest.json` cleanly if present."""
    global _CACHED_RF_BUNDLE, _CACHED_RF_MTIME, _RF_LOAD_ERROR

    if not RF_ARTIFACT_PATH.exists():
        _CACHED_RF_BUNDLE = None
        _CACHED_RF_MTIME = None
        _RF_LOAD_ERROR = f"Model artifact not found at {RF_ARTIFACT_PATH.name}; run train_and_benchmark.py."
        return None

    mtime = RF_ARTIFACT_PATH.stat().st_mtime
    if not force_reload and _CACHED_RF_BUNDLE is not None and _CACHED_RF_MTIME == mtime:
        return _CACHED_RF_BUNDLE

    try:
        loaded = Forest(RF_ARTIFACT_PATH)
        _CACHED_RF_BUNDLE = {"model": loaded, "feature_names": list(FEATURE_NAMES)}
        _CACHED_RF_MTIME = mtime
        _RF_LOAD_ERROR = None
        explain_feature_vector.cache_clear()
        return _CACHED_RF_BUNDLE
    except Exception as exc:
        _CACHED_RF_BUNDLE = None
        _CACHED_RF_MTIME = None
        _RF_LOAD_ERROR = f"{type(exc).__name__}: {exc}"
        return None


@lru_cache(maxsize=64)
def explain_feature_vector(vector: tuple[float, ...]) -> dict[str, Any] | None:
    """Compute exact path-dependent TreeSHAP feature effects on the portable forest."""
    bundle = load_rf_model()
    if bundle is None:
        return None
    model = bundle["model"]
    base, phi = model.explain(vector)
    raw_prob = float(base + sum(phi))
    return {
        "base": round(float(base), 6),
        "raw": round(raw_prob, 6),
        "effects": sorted(zip(FEATURE_NAMES, phi), key=lambda pair: -abs(pair[1])),
    }


def explain_risk_prediction(risk: RiskAssessmentPayload) -> dict[str, Any] | None:
    """Return TreeSHAP attribution plus explicit safety-floor override metadata."""
    if not risk.model_inputs or risk.risk_level == "DATA_UNAVAILABLE":
        return None
    shap_res = explain_feature_vector(tuple(risk.model_inputs))
    if shap_res is None:
        return None
    overridden = bool(risk.safety_floor_overridden)
    return {
        **shap_res,
        "final_ml_prob": risk.ml_risk_prob_12h,
        "safety_floor_overridden": overridden,
        "override_note_en": (
            "Safety thermal/moisture floor elevated final risk above raw Random Forest probability."
            if overridden
            else None
        ),
        "override_note_te": (
            "భద్రతా ఉష్ణోగ్రత/తేమ నియమం తుది ప్రమాద స్థాయిని ముడి మోడల్ అంచనా కంటే పెంచింది."
            if overridden
            else None
        ),
    }


def get_risk_engine_status() -> dict[str, Any]:
    """Return runtime diagnostics for the Hybrid Physics + Random Forest risk engine."""
    bundle = load_rf_model()
    return {
        "engine": "hybrid_physics_random_forest",
        "ml_engine_active": bundle is not None,
        "mode": "hybrid_physics_rf" if bundle is not None else "physics_plus_linear_fallback",
        "forecaster_artifact_loaded": bundle is not None,
        "rf_artifact_path": "backend/artifacts/forest.json" if bundle is not None else None,
        "detail": (
            f"Loaded RandomForestClassifier ({len(FEATURE_NAMES)} features)"
            if bundle is not None
            else (_RF_LOAD_ERROR or "RF artifact unavailable; using calibrated logistic fallback.")
        ),
    }


def warmup_risk_engine() -> dict[str, Any]:
    """Pre-load the Random Forest model into memory during FastAPI lifespan startup."""
    return get_risk_engine_status()


def _to_dict(item: SensorReadingPayload | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(item, SensorReadingPayload):
        return item.model_dump(mode="json")
    return dict(item)


def risk_level_to_led(risk_level: str) -> LedColor:
    """Map risk level to hardware twin RGB LED color."""
    if risk_level == "DATA_UNAVAILABLE":
        return "AMBER_FAULT"
    if risk_level in ("HIGH", "CRITICAL"):
        return "RED"
    if risk_level == "MODERATE":
        return "ORANGE"
    return "GREEN"


def build_hardware_twin(zone_risk_levels: Mapping[str, str]) -> HardwareTwinState:
    """Derive 3-zone RGB LEDs + buzzer state from current zone risk levels."""
    led_u = risk_level_to_led(zone_risk_levels.get("ZONE-UPPER", "LOW"))
    led_m = risk_level_to_led(zone_risk_levels.get("ZONE-MID", "LOW"))
    led_l = risk_level_to_led(zone_risk_levels.get("ZONE-LOWER", "LOW"))
    buzzer = any(color in ("RED", "AMBER_FAULT") for color in (led_u, led_m, led_l))
    return HardwareTwinState(
        led_u=led_u,
        led_m=led_m,
        led_l=led_l,
        buzzer_active=buzzer,
    )


def compute_dew_point_c(temp_c: float, rh_pct: float) -> float:
    """Magnus-Tetens dew point (°C) with safe RH and temperature clamping (never divides by zero)."""
    t_safe = max(-100.0, min(150.0, float(temp_c)))
    rh_clamped = max(1.0, min(99.9, float(rh_pct)))
    a = 17.625
    b = 243.04
    gamma = math.log(rh_clamped / 100.0) + (a * t_safe) / (b + t_safe)
    return round((b * gamma) / max(1e-6, a - gamma), 2)


def compute_asabe_emc_pct(temp_c: float, rh_pct: float, grain_type: GrainType = "paddy") -> float:
    """ASABE D245.6 Modified Henderson Equilibrium Moisture Content (% wet-basis proxy)."""
    aw = max(0.05, min(0.99, float(rh_pct) / 100.0))
    k_c, n_c, c_c = _HENDERSON_CONSTANTS.get(grain_type, _HENDERSON_CONSTANTS["paddy"])
    denom = max(1e-9, k_c * max(5.0, temp_c + c_c))
    emc_db = (-math.log(1.0 - aw) / denom) ** (1.0 / n_c)
    emc_wb = (100.0 * emc_db) / (100.0 + emc_db)
    return round(max(4.0, min(32.0, emc_wb)), 2)


def compute_fixed_threshold(temp_c: float | None, rh_pct: float | None) -> bool:
    """Naive static warehouse alarm baseline: T > 35.0°C or RH > 75.0%."""
    if temp_c is None or rh_pct is None:
        return False
    return bool(float(temp_c) > 35.0 or float(rh_pct) > 75.0)


def build_fault_risk(
    *,
    batch_id: str,
    zone_id: ZoneId,
    timestamp: str,
    reason: str,
    fixed_threshold_triggered: bool = False,
    data_status: DataStatus = "DATA_UNAVAILABLE",
    grain_type: GrainType = "paddy",
    peer_zone_levels: Mapping[str, str] | None = None,
    quarantine_reason: str = "DROPOUT/OFFLINE",
    detected_faults: Sequence[str] | None = None,
    reliability_score: float | None = None,
) -> RiskAssessmentPayload:
    """Construct an honest `DATA_UNAVAILABLE` risk result for faulty, offline, or stale sensors."""
    zone_en = _ZONE_LABELS_EN.get(zone_id, zone_id)
    zone_te = _ZONE_LABELS_TE.get(zone_id, zone_id)
    crop_te = "వరి ధాన్యం" if grain_type == "paddy" else "గోధుమ"

    alert_en = (
        f"DATA UNAVAILABLE ({zone_en}): {reason} System refuses to mark grain as safe without "
        "verified telemetry. Action: Inspect ESP32 sensor wiring, power, and probe housing; "
        "perform a manual stack check."
    )
    alert_te = (
        f"సెన్సార్ డేటా అందుబాటులో లేదు ({zone_te}): {reason} ధృవీకరించిన డేటా లేకుండా {crop_te} "
        "నిల్వ సురక్షితమని భావించబడదు. చర్య: వెంటనే ESP32 సెన్సార్ వైరింగ్, పవర్ మరియు Wi-Fi కనెక్షన్‌ను "
        "తనిఖీ చేసి, బస్తాలను మాన్యువల్‌గా పరిశీలించండి."
    )

    levels = dict(peer_zone_levels or {})
    levels[zone_id] = "DATA_UNAVAILABLE"
    fault_list = list(detected_faults) if detected_faults is not None else [quarantine_reason]
    exp_meta = build_explainable_alert_metadata(
        zone_id=zone_id,
        grain_type=grain_type,
        risk_level="DATA_UNAVAILABLE",
        is_quarantined=True,
        quarantine_reason=quarantine_reason,
        temp_c=None,
        rh_pct=None,
        moisture_pct=None,
        gas_ppm=None,
        dew_point_c=None,
        condensation_margin_c=None,
        condensation_tier=None,
        hotspot_confirmed=False,
        delta_spatial_c=0.0,
        pest_risk_score=None,
        spoilage_risk_score=None,
        indicator_flags=fault_list,
        ewma_cusum=None,
        breach_eta_hours=None,
        exposure_degree_hours=0.0,
        reliability_score=reliability_score,
    )

    return RiskAssessmentPayload(
        batch_id=batch_id,
        zone_id=zone_id,
        timestamp=timestamp,
        data_status=data_status,
        fault_reason=reason,
        is_quarantined=True,
        quarantine_reason=quarantine_reason,
        detected_faults=fault_list,
        reliability_score=reliability_score,
        dew_point_c=None,
        condensation_margin_c=None,
        estimated_emc_pct=None,
        water_activity_proxy=None,
        cumulative_spoilage_index=None,
        cross_zone_delta_t_c=None,
        physics_score=None,
        physics_risk_score=None,
        risk_score=None,
        ml_risk_prob_12h=None,
        forecast_temp_6h=None,
        forecast_rh_6h=None,
        risk_level="DATA_UNAVAILABLE",
        disagreement_flag=False,
        disagreement_note=None,
        fixed_threshold_triggered=fixed_threshold_triggered,
        top_contributors=[],
        reason_code=exp_meta.reason_code,
        explanation=BilingualTextPayload(en=exp_meta.explanation_en, te=exp_meta.explanation_te),
        evidence=exp_meta.evidence,
        recommended_action=BilingualTextPayload(
            en=exp_meta.recommended_action_en, te=exp_meta.recommended_action_te
        ),
        alert_english=alert_en,
        alert_telugu=alert_te,
        hardware_twin=build_hardware_twin(levels),
        disclaimer=HONEST_DISCLAIMER,
    )


# Alias for backward compatibility with existing imports
build_stale_or_missing_risk = build_fault_risk


MIN_PLAUSIBLE_AIR_TEMP_C: float = -10.0
MAX_PLAUSIBLE_AIR_TEMP_C: float = 60.0
MIN_PLAUSIBLE_RH_PCT: float = 5.0
MAX_PLAUSIBLE_RH_PCT: float = 100.0
MIN_PLAUSIBLE_PROBE_TEMP_C: float = -10.0
MAX_PLAUSIBLE_PROBE_TEMP_C: float = 70.0
MIN_PLAUSIBLE_GAS_PPM: float = 0.0
MAX_PLAUSIBLE_GAS_PPM: float = 10000.0
HARDWARE_SOURCE_MODES: frozenset[str] = frozenset({"esp32_hardware", "wokwi_esp32"})
HARDWARE_SESSION_MAX_GAP_SECONDS: float = 600.0


def _is_valid_numeric_reading(row: Mapping[str, Any]) -> bool:
    if str(row.get("sensor_status", "ok")).lower() != "ok":
        return False
    t_val = row.get("temperature_c")
    h_val = row.get("humidity_pct")
    if t_val is None or h_val is None:
        return False
    try:
        t_f = float(t_val)
        h_f = float(h_val)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(t_f) and math.isfinite(h_f)):
        return False
    if not (
        (MIN_PLAUSIBLE_AIR_TEMP_C <= t_f <= MAX_PLAUSIBLE_AIR_TEMP_C)
        and (MIN_PLAUSIBLE_RH_PCT <= h_f <= MAX_PLAUSIBLE_RH_PCT)
    ):
        return False
    p_val = row.get("grain_probe_temp_c")
    if p_val is not None:
        try:
            p_f = float(p_val)
        except (TypeError, ValueError):
            return False
        if not math.isfinite(p_f) or not (MIN_PLAUSIBLE_PROBE_TEMP_C <= p_f <= MAX_PLAUSIBLE_PROBE_TEMP_C):
            return False
    g_val = row.get("gas_proxy_ppm")
    if g_val is not None:
        try:
            g_f = float(g_val)
        except (TypeError, ValueError):
            return False
        if not math.isfinite(g_f) or not (MIN_PLAUSIBLE_GAS_PPM <= g_f <= MAX_PLAUSIBLE_GAS_PPM):
            return False
    return True


def _fit_linear_regression_forecast(
    times_hr: list[float],
    values: list[float],
    horizon_hr: float = 6.0,
    min_bound: float = -5.0,
    max_bound: float = 70.0,
) -> tuple[float, float]:
    """Fit ordinary least-squares linear regression and return (slope_per_hr, forecast_at_horizon)."""
    if not values:
        return 0.0, 0.0
    if len(values) < 2:
        val = max(min_bound, min(max_bound, float(values[-1])))
        return 0.0, round(val, 2)

    x = np.asarray(times_hr, dtype=np.float64)
    y = np.asarray(values, dtype=np.float64)
    span = float(x[-1] - x[0])
    if span < 1e-6:
        val = max(min_bound, min(max_bound, float(y[-1])))
        return 0.0, round(val, 2)

    x_mean = float(np.mean(x))
    y_mean = float(np.mean(y))
    denom = float(np.sum((x - x_mean) ** 2))
    if denom < 1e-9:
        slope = 0.0
    else:
        slope = float(np.sum((x - x_mean) * (y - y_mean)) / denom)

    # Guard against wild extrapolation from tiny intervals (< 15 min)
    damp = min(1.0, span / 0.25)
    eff_slope = slope * damp
    intercept = y_mean - eff_slope * x_mean
    pred = intercept + eff_slope * (float(x[-1]) + horizon_hr)
    pred_clamped = max(min_bound, min(max_bound, pred))
    return round(eff_slope, 4), round(pred_clamped, 2)


def _compute_csi(valid_series: list[dict[str, Any]], grain_type: GrainType) -> float:
    """Cumulative Spoilage Index (0-100): accumulates sustained wet/warm stress, decays when safe."""
    csi = 0.0
    for row in valid_series[-48:]:
        t_val = float(row["temperature_c"])
        h_val = float(row["humidity_pct"])
        dew = compute_dew_point_c(t_val, h_val)
        margin = t_val - dew
        emc = compute_asabe_emc_pct(t_val, h_val, grain_type)

        stress = 0.0
        if emc > 13.4:
            stress += (emc - 13.4) * 2.2
        if margin < 5.5:
            stress += (5.5 - margin) * 1.1
        if t_val > 32.0:
            stress += (t_val - 32.0) * 0.9

        if stress > 0.0:
            csi = min(100.0, csi + stress)
        else:
            csi = max(0.0, csi * 0.90 - 0.8)
    return round(csi, 2)


def _detect_single_step_gust(
    t_val: float,
    h_val: float,
    valid_hist: list[dict[str, Any]],
    *,
    probe_val: float | None = None,
    gas_val: float | None = None,
) -> bool:
    """Detect brief 1-reading door-opening ambient gust against a calm recent baseline."""
    if len(valid_hist) < 2:
        return False
    # Never filter real grain-core self-heating or elevated respiration gas as a harmless door gust.
    if probe_val is not None and probe_val >= 35.0:
        return False
    if gas_val is not None and gas_val >= 900.0:
        return False
    prev1 = valid_hist[-1]
    prev2 = valid_hist[-2]
    p1_rh, p2_rh = float(prev1["humidity_pct"]), float(prev2["humidity_pct"])
    p1_t, p2_t = float(prev1["temperature_c"]), float(prev2["temperature_c"])

    baseline_calm = p1_rh < 71.0 and p2_rh < 71.0 and p1_t < 33.0 and p2_t < 33.0
    if t_val > 36.0 or (t_val - p1_t) > 6.0 or (h_val - p1_rh) > 25.0:
        return False
    sudden_rh_jump = (h_val - p1_rh) >= 6.5
    sudden_t_jump = (t_val - p1_t) >= 2.2
    return baseline_calm and (sudden_rh_jump or sudden_t_jump)


def compute_feature_vector(
    current: Mapping[str, Any],
    valid_hist: list[dict[str, Any]],
    peer_readings: Sequence[Mapping[str, Any]],
    grain_type: GrainType,
    storage_days: float,
) -> dict[str, Any]:
    """Compute all Stage 1-4 physics, smoothing, cross-zone, CSI, and 6h regression features."""
    t_raw = float(current["temperature_c"])
    h_raw = float(current["humidity_pct"])
    zone_id = str(current["zone_id"])
    ts_str = str(current["timestamp"])
    curr_dt = parse_utc_timestamp(ts_str)
    is_hardware_source = str(current.get("source_mode", "virtual_silo")) in HARDWARE_SOURCE_MODES

    # On interactive ESP32/Wokwi hardware demos, large slider moves (>=3°C or >=8% RH in one step)
    # represent an intentional new demo regime — trim pre-jump history so old heat/CSI never lags recovery.
    if is_hardware_source and valid_hist:
        trimmed: list[dict[str, Any]] = []
        ref_t, ref_h = t_raw, h_raw
        for past in reversed(valid_hist):
            pt, ph = float(past["temperature_c"]), float(past["humidity_pct"])
            if abs(ref_t - pt) >= 3.0 or abs(ref_h - ph) >= 8.0:
                break
            trimmed.append(past)
            ref_t, ref_h = pt, ph
        valid_hist = list(reversed(trimmed))

    # Stage 2: 3-point median + moving average smoothing to suppress 1-step transient gusts on synthetic streams
    _probe_raw = current.get("grain_probe_temp_c")
    _probe_num = float(_probe_raw) if (_probe_raw is not None and math.isfinite(float(_probe_raw))) else None
    _gas_raw = current.get("gas_proxy_ppm")
    _gas_num = float(_gas_raw) if (_gas_raw is not None and math.isfinite(float(_gas_raw))) else None
    is_gust = (not is_hardware_source) and _detect_single_step_gust(
        t_raw, h_raw, valid_hist, probe_val=_probe_num, gas_val=_gas_num
    )
    recent_window = [*valid_hist[-2:], dict(current)]
    if not is_hardware_source and len(recent_window) >= 3:
        eff_t = float(median([float(r["temperature_c"]) for r in recent_window]))
        eff_rh = float(median([float(r["humidity_pct"]) for r in recent_window]))
    else:
        eff_t = t_raw
        eff_rh = h_raw

    ma_window = [*valid_hist[-5:], dict(current)]
    ma_temp = sum(float(r["temperature_c"]) for r in ma_window) / len(ma_window)
    ma_rh = sum(float(r["humidity_pct"]) for r in ma_window) / len(ma_window)

    # Blend 3-pt median with gentle moving average when calm/gusting, keep sharp response on sustained rise
    if is_gust:
        eff_t = round(0.65 * eff_t + 0.35 * ma_temp, 2)
        eff_rh = round(0.65 * eff_rh + 0.35 * ma_rh, 2)
    else:
        eff_t = round(eff_t, 2)
        eff_rh = round(eff_rh, 2)

    # Stage 1: Magnus-Tetens dew point & ASABE Modified Henderson EMC (environmental proxy)
    dew_c = compute_dew_point_c(eff_t, eff_rh)
    margin_c = round(eff_t - dew_c, 2)
    emc_wb = compute_asabe_emc_pct(eff_t, eff_rh, grain_type)
    aw_proxy = round(max(0.01, min(0.999, eff_rh / 100.0)), 3)

    # Cross-zone thermal differential (delta_T)
    peer_temps: list[float] = []
    ceiling_temp: float | None = None
    for p in peer_readings:
        if str(p.get("zone_id")) == zone_id:
            continue
        if _is_valid_numeric_reading(p):
            pt = float(p["temperature_c"])
            peer_temps.append(pt)
            if str(p.get("zone_id")) == "ZONE-UPPER":
                ceiling_temp = pt

    cross_delta = round(eff_t - (sum(peer_temps) / len(peer_temps)), 2) if peer_temps else 0.0

    # Grain probe temperature vs ceiling/ambient delta
    probe_raw = current.get("grain_probe_temp_c")
    probe_delta = 0.0
    if probe_raw is not None:
        try:
            probe_f = float(probe_raw)
            if math.isfinite(probe_f):
                ref_ceiling = ceiling_temp if ceiling_temp is not None else eff_t
                probe_delta = round(probe_f - ref_ceiling, 2)
        except (TypeError, ValueError):
            probe_delta = 0.0

    # CO2 / Gas proxy level & trend
    gas_val = float(current["gas_proxy_ppm"]) if current.get("gas_proxy_ppm") is not None else 440.0
    reg_window = [*valid_hist[-35:], dict(current)]
    # Exclude single-step gust from regression tail so 6h forecast stays stable
    if is_gust and len(valid_hist) >= 2:
        reg_window = list(valid_hist[-35:])

    t0_dt = parse_utc_timestamp(str(reg_window[0]["timestamp"])) if reg_window else curr_dt
    times_hr = [
        (parse_utc_timestamp(str(r["timestamp"])) - t0_dt).total_seconds() / 3600.0
        for r in reg_window
    ]
    temp_vals = [float(r["temperature_c"]) for r in reg_window]
    rh_vals = [float(r["humidity_pct"]) for r in reg_window]
    gas_pairs = [
        (t_hr, float(r["gas_proxy_ppm"]))
        for t_hr, r in zip(times_hr, reg_window, strict=True)
        if r.get("gas_proxy_ppm") is not None
    ]

    temp_slope_hr, forecast_temp_6h = _fit_linear_regression_forecast(
        times_hr, temp_vals, horizon_hr=6.0, min_bound=0.0, max_bound=60.0
    )
    rh_slope_hr, forecast_rh_6h = _fit_linear_regression_forecast(
        times_hr, rh_vals, horizon_hr=6.0, min_bound=10.0, max_bound=100.0
    )
    if len(gas_pairs) >= 2:
        gas_slope_hr, _ = _fit_linear_regression_forecast(
            [p[0] for p in gas_pairs],
            [p[1] for p in gas_pairs],
            horizon_hr=6.0,
            min_bound=300.0,
            max_bound=5000.0,
        )
    else:
        gas_slope_hr = 0.0

    # Stage 3: Cumulative Spoilage Index (CSI) over smoothed series
    csi_series = list(valid_hist[-47:])
    if not is_gust:
        csi_series.append({"temperature_c": eff_t, "humidity_pct": eff_rh})
    csi = _compute_csi(csi_series, grain_type)

    # Weighted Physics Risk Score (0-100)
    cond_comp = max(0.0, min(28.0, (7.0 - margin_c) * 5.6))
    emc_comp = max(0.0, min(30.0, (emc_wb - 12.6) * 10.5))
    thermal_signal = max(
        0.0,
        max(cross_delta - 1.2, 0.0) * 7.0,
        max(probe_delta - 1.5, 0.0) * 6.5,
        max(eff_t - 32.0, 0.0) * 4.0,
    )
    delta_comp = max(0.0, min(24.0, thermal_signal))
    gas_comp = max(
        0.0,
        min(10.0, max(0.0, (gas_val - 520.0) / 38.0) + max(0.0, gas_slope_hr * 0.25)),
    )
    age_csi_comp = max(
        0.0,
        min(8.0, (min(storage_days, 120.0) / 120.0) * 4.5 + (csi / 100.0) * 3.5),
    )
    # Positive trend boost for genuine sustained creep (never for 1-step gusts)
    trend_boost = 0.0
    if not is_gust:
        if rh_slope_hr > 0.35 and eff_rh >= 68.0:
            trend_boost += min(10.0, (rh_slope_hr - 0.35) * 4.5)
        if temp_slope_hr > 0.15 and eff_t >= 29.5:
            trend_boost += min(8.0, (temp_slope_hr - 0.15) * 6.0)

    physics_score = round(
        min(100.0, cond_comp + emc_comp + delta_comp + gas_comp + age_csi_comp + trend_boost),
        2,
    )

    feature_array = [
        eff_t,
        eff_rh,
        dew_c,
        margin_c,
        emc_wb,
        aw_proxy,
        cross_delta,
        probe_delta,
        csi,
        gas_val,
        temp_slope_hr,
        rh_slope_hr,
        forecast_rh_6h,
        storage_days,
    ]

    return {
        "is_gust": is_gust,
        "eff_temp_c": eff_t,
        "eff_rh_pct": eff_rh,
        "dew_point_c": dew_c,
        "condensation_margin_c": margin_c,
        "estimated_emc_pct": emc_wb,
        "water_activity_proxy": aw_proxy,
        "cross_zone_delta_t_c": cross_delta,
        "probe_delta_c": probe_delta,
        "gas_proxy_ppm": gas_val,
        "gas_slope_ppm_per_hr": gas_slope_hr,
        "temp_slope_c_per_hr": temp_slope_hr,
        "rh_slope_pct_per_hr": rh_slope_hr,
        "forecast_temp_6h": forecast_temp_6h,
        "forecast_rh_6h": forecast_rh_6h,
        "cumulative_spoilage_index": csi,
        "physics_score": physics_score,
        "components": {
            "cond_comp": cond_comp,
            "emc_comp": emc_comp,
            "delta_comp": delta_comp,
            "gas_comp": gas_comp,
            "age_csi_comp": age_csi_comp,
            "trend_boost": trend_boost,
        },
        "feature_array": feature_array,
    }


def _predict_ml_prob_12h(
    feature_array: list[float],
    physics_score: float,
    rh_slope_hr: float,
    temp_slope_hr: float,
    *,
    use_rf_artifact: bool = True,
) -> float:
    """Predict 12h elevated spoilage-risk probability via trained RF artifact or calibrated fallback."""
    if use_rf_artifact:
        bundle = load_rf_model()
        if bundle is not None:
            model = bundle["model"]
            X = np.asarray([feature_array], dtype=np.float64)
            proba = model.predict_proba(X)[0]
            classes = list(getattr(model, "classes_", [0, 1]))
            pos_idx = classes.index(1) if 1 in classes else len(classes) - 1
            return round(float(max(0.0, min(1.0, proba[pos_idx]))), 4)

    # Calibrated logistic fallback when RF artifact hasn't been trained yet
    z = (physics_score - 44.0) / 14.0 + 0.35 * max(0.0, rh_slope_hr) + 0.55 * max(0.0, temp_slope_hr)
    prob = 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, z))))
    return round(float(prob), 4)


def _estimate_peer_risk_level(peer: Mapping[str, Any], grain_type: GrainType) -> str:
    """Lightweight risk-level summary for peer zones to assemble the 3-LED hardware_twin."""
    if not _is_valid_numeric_reading(peer):
        return "DATA_UNAVAILABLE"
    t_val = float(peer["temperature_c"])
    h_val = float(peer["humidity_pct"])
    p_raw = peer.get("grain_probe_temp_c")
    p_val = float(p_raw) if p_raw is not None else None
    g_raw = peer.get("gas_proxy_ppm")
    g_val = float(g_raw) if g_raw is not None else 440.0
    if t_val >= 45.0 or (p_val is not None and p_val >= 48.0):
        return "CRITICAL"
    margin = t_val - compute_dew_point_c(t_val, h_val)
    emc = compute_asabe_emc_pct(t_val, h_val, grain_type)
    if (
        t_val >= 38.0
        or (t_val >= 33.5 and h_val >= 72.0)
        or (p_val is not None and p_val >= 40.0)
        or g_val >= 1300.0
        or margin < 3.0
        or emc >= 15.2
    ):
        return "HIGH"
    if (
        t_val >= 34.0
        or h_val >= 68.0
        or g_val >= 900.0
        or (p_val is not None and p_val >= 35.0)
        or margin < 5.0
        or emc >= 13.8
    ):
        return "MODERATE"
    return "LOW"


def evaluate_zone(
    current_reading: SensorReadingPayload | Mapping[str, Any],
    recent_history: Sequence[SensorReadingPayload | Mapping[str, Any]] = (),
    peer_zone_readings: Sequence[SensorReadingPayload | Mapping[str, Any]] = (),
    batch_context: Mapping[str, Any] | None = None,
    *,
    peer_risk_levels: Mapping[str, str] | None = None,
    use_rf_artifact: bool = True,
    force_fallback: bool = False,
    calibration_store: SensorCalibrationStore | None = None,
    mq135_state: MQ135StreamState | None = None,
    reliability_score: float | None = None,
    spc_manager: EWMACusumManager | None = None,
    hotspot_detector: SpatialHotspotDetector | None = None,
    anomaly_scorer: AsyncAnomalyScorer | None = None,
    exposure_hours_high_rh: float = 0.0,
    exposure_degree_hours: float = 0.0,
    predicted_breach_eta_hours: float | None = None,
) -> RiskAssessmentPayload:
    """Run all 8 stages of Smart Storage Guardian's Hybrid Risk & Decision Engine."""
    if force_fallback:
        use_rf_artifact = False
    current = _to_dict(current_reading)
    history = [_to_dict(item) for item in recent_history]
    peers = [_to_dict(item) for item in peer_zone_readings]
    ctx = dict(batch_context) if batch_context is not None else {}

    batch_id = str(ctx.get("batch_id") or current.get("batch_id") or "PADDY-2026-01")
    grain_type: GrainType = "wheat" if ctx.get("grain_type") == "wheat" else "paddy"
    storage_days = float(ctx.get("storage_days", 52.0))
    zone_id: ZoneId = current["zone_id"]
    sensor_id = str(current.get("sensor_id") or f"SENSOR-{zone_id}")
    ts = str(current["timestamp"])
    status = str(current.get("sensor_status", "ok")).lower()
    cal_offset = calibration_store.get_offset(sensor_id) if calibration_store is not None else 0.0
    raw_temp_c = current.get("temperature_c")
    temp_c = (
        round(float(raw_temp_c) + cal_offset, 2)
        if (raw_temp_c is not None and math.isfinite(float(raw_temp_c)))
        else raw_temp_c
    )
    if temp_c is not None:
        current["temperature_c"] = temp_c
    rh_pct = current.get("humidity_pct")
    probe_c = current.get("grain_probe_temp_c")

    # Physical MQ135 ADC -> compensated gas_proxy_ppm conversion if mq135_raw or mq135_ppm is provided
    mq135_warming_up = False
    mq135_rs_r0: float | None = None
    if current.get("mq135_raw") is not None:
        mq_res = process_mq135_reading(
            raw_adc=int(current["mq135_raw"]),
            temp_c=float(temp_c) if (temp_c is not None and math.isfinite(float(temp_c))) else None,
            rh_pct=float(rh_pct) if (rh_pct is not None and math.isfinite(float(rh_pct))) else None,
            timestamp=ts,
            state=mq135_state if mq135_state is not None else MQ135StreamState(),
            config=MQ135CalibrationConfig(),
            uptime_seconds=30.0 if mq135_state is None else None,
        )
        mq135_warming_up = mq_res.warming_up
        mq135_rs_r0 = mq_res.rs_r0_ratio
        if current.get("gas_proxy_ppm") is None and current.get("mq135_ppm") is not None and not mq_res.warming_up:
            current["gas_proxy_ppm"] = float(current["mq135_ppm"])
        elif current.get("gas_proxy_ppm") is None and not mq_res.warming_up and mq_res.compensated_ppm is not None:
            current["gas_proxy_ppm"] = mq_res.compensated_ppm
    elif current.get("gas_proxy_ppm") is None and current.get("mq135_ppm") is not None:
        current["gas_proxy_ppm"] = float(current["mq135_ppm"])

    if isinstance(current.get("sensor_health"), dict):
        if bool(current["sensor_health"].get("mq135_warming_up")):
            mq135_warming_up = True
            current["gas_proxy_ppm"] = None

    # Stage 7 baseline check computed on raw readings
    fixed_triggered = compute_fixed_threshold(temp_c, rh_pct)

    # Derive peer risk levels for hardware_twin
    resolved_peer_levels: dict[str, str] = dict(peer_risk_levels or {})
    for p in peers:
        p_zid = str(p.get("zone_id", ""))
        if p_zid and p_zid != zone_id and p_zid not in resolved_peer_levels:
            resolved_peer_levels[p_zid] = _estimate_peer_risk_level(p, grain_type)

    # =========================================================================
    # STAGE 0: PRE-SCORING SENSOR FAULT GUARD (RUNS FIRST — NEVER SCORES SAFE!)
    # =========================================================================
    if status != "ok":
        q_code = (
            "FLATLINE"
            if status == "stuck"
            else ("OUT_OF_RANGE" if status == "implausible" else "DROPOUT/OFFLINE")
        )
        return build_fault_risk(
            batch_id=batch_id,
            zone_id=zone_id,
            timestamp=ts,
            reason=f"Sensor reported fault status '{status}'.",
            fixed_threshold_triggered=fixed_triggered,
            data_status="DATA_UNAVAILABLE",
            grain_type=grain_type,
            peer_zone_levels=resolved_peer_levels,
            quarantine_reason=q_code,
            reliability_score=reliability_score,
        )

    if temp_c is None or rh_pct is None:
        return build_fault_risk(
            batch_id=batch_id,
            zone_id=zone_id,
            timestamp=ts,
            reason="Null temperature or relative humidity telemetry received.",
            fixed_threshold_triggered=False,
            data_status="DATA_UNAVAILABLE",
            grain_type=grain_type,
            peer_zone_levels=resolved_peer_levels,
            quarantine_reason="DROPOUT/OFFLINE",
            reliability_score=reliability_score,
        )

    t_val = float(temp_c)
    h_val = float(rh_pct)
    source_mode = str(current.get("source_mode", "virtual_silo"))
    is_hardware_source = source_mode in HARDWARE_SOURCE_MODES

    if (
        not math.isfinite(t_val)
        or not math.isfinite(h_val)
        or t_val < MIN_PLAUSIBLE_AIR_TEMP_C
        or t_val > MAX_PLAUSIBLE_AIR_TEMP_C
        or h_val < MIN_PLAUSIBLE_RH_PCT
        or h_val > MAX_PLAUSIBLE_RH_PCT
    ):
        return build_fault_risk(
            batch_id=batch_id,
            zone_id=zone_id,
            timestamp=ts,
            reason=(
                f"Implausible reading (T={t_val:.1f}°C, RH={h_val:.1f}%) outside "
                f"physical warehouse bounds ({MIN_PLAUSIBLE_AIR_TEMP_C:.0f}..{MAX_PLAUSIBLE_AIR_TEMP_C:.0f}°C, "
                f"{MIN_PLAUSIBLE_RH_PCT:.0f}..{MAX_PLAUSIBLE_RH_PCT:.0f}% RH)."
            ),
            fixed_threshold_triggered=fixed_triggered,
            data_status="DATA_UNAVAILABLE",
            grain_type=grain_type,
            peer_zone_levels=resolved_peer_levels,
            quarantine_reason="OUT_OF_RANGE",
            reliability_score=reliability_score,
        )

    if probe_c is not None:
        p_val = float(probe_c)
        if (
            not math.isfinite(p_val)
            or p_val < MIN_PLAUSIBLE_PROBE_TEMP_C
            or p_val > MAX_PLAUSIBLE_PROBE_TEMP_C
        ):
            return build_fault_risk(
                batch_id=batch_id,
                zone_id=zone_id,
                timestamp=ts,
                reason=(
                    f"Implausible grain probe temperature ({p_val:.1f}°C) outside bounds "
                    f"({MIN_PLAUSIBLE_PROBE_TEMP_C:.0f}..{MAX_PLAUSIBLE_PROBE_TEMP_C:.0f}°C)."
                ),
                fixed_threshold_triggered=fixed_triggered,
                data_status="DATA_UNAVAILABLE",
                grain_type=grain_type,
                peer_zone_levels=resolved_peer_levels,
                quarantine_reason="OUT_OF_RANGE",
                reliability_score=reliability_score,
            )

    gas_raw = current.get("gas_proxy_ppm")
    if gas_raw is not None:
        g_val = float(gas_raw)
        if not math.isfinite(g_val) or g_val < MIN_PLAUSIBLE_GAS_PPM or g_val > MAX_PLAUSIBLE_GAS_PPM:
            return build_fault_risk(
                batch_id=batch_id,
                zone_id=zone_id,
                timestamp=ts,
                reason=(
                    f"Implausible CO2/gas proxy reading ({g_val:.1f} ppm) outside bounds "
                    f"({MIN_PLAUSIBLE_GAS_PPM:.0f}..{MAX_PLAUSIBLE_GAS_PPM:.0f} ppm)."
                ),
                fixed_threshold_triggered=fixed_triggered,
                data_status="DATA_UNAVAILABLE",
                grain_type=grain_type,
                peer_zone_levels=resolved_peer_levels,
                quarantine_reason="OUT_OF_RANGE",
                reliability_score=reliability_score,
            )

    # Isolate rolling history by source family (hardware vs virtual), and for hardware streams
    # restrict history to the active continuous sensor session (<=10 min gap, matching sensor_id)
    # so prior demo sessions or test runs in Supabase never contaminate live scoring.
    raw_same_family = [
        r
        for r in history
        if _is_valid_numeric_reading(r)
        and ((str(r.get("source_mode", "virtual_silo")) in HARDWARE_SOURCE_MODES) == is_hardware_source)
    ]
    if is_hardware_source and raw_same_family:
        curr_sensor_id = str(current.get("sensor_id", ""))
        session_tail: list[dict[str, Any]] = []
        ref_dt = parse_utc_timestamp(ts)
        for past in reversed(raw_same_family):
            if curr_sensor_id and str(past.get("sensor_id", "")) != curr_sensor_id:
                break
            past_dt = parse_utc_timestamp(str(past["timestamp"]))
            if abs((ref_dt - past_dt).total_seconds()) > HARDWARE_SESSION_MAX_GAP_SECONDS:
                break
            session_tail.append(past)
            ref_dt = past_dt
        valid_hist = list(reversed(session_tail))
    else:
        valid_hist = raw_same_family

    # Impossible single-step jump check (|dT| > 8.0°C or |dRH| > 25%) — applied to synthetic streams only
    # so interactive Wokwi/ESP32 slider drags and post-fault recovery clear immediately.
    if valid_hist and not is_hardware_source:
        prev = valid_hist[-1]
        dt_sec = abs(
            (parse_utc_timestamp(ts) - parse_utc_timestamp(str(prev["timestamp"]))).total_seconds()
        )
        if dt_sec <= 900.0:
            # Compare calibrated-vs-calibrated (or raw-vs-raw) so calibration offsets never create false spikes.
            prev_raw_t = float(prev["temperature_c"])
            cmp_curr_t = float(raw_temp_c) if (raw_temp_c is not None and math.isfinite(float(raw_temp_c))) else t_val
            jump_t = abs(cmp_curr_t - prev_raw_t)
            jump_rh = abs(h_val - float(prev["humidity_pct"]))
            if jump_t > 8.0 or jump_rh > 25.0:
                return build_fault_risk(
                    batch_id=batch_id,
                    zone_id=zone_id,
                    timestamp=ts,
                    reason=(
                        f"Physically impossible single-step sensor jump detected "
                        f"(|ΔT|={jump_t:.1f}°C, |ΔRH|={jump_rh:.1f}%)."
                    ),
                    fixed_threshold_triggered=fixed_triggered,
                    data_status="DATA_UNAVAILABLE",
                    grain_type=grain_type,
                    peer_zone_levels=resolved_peer_levels,
                    quarantine_reason="SPIKE_ANOMALY",
                    reliability_score=reliability_score,
                )

    # Stuck/frozen sensor statistical 0-variance check:
    # Applied ONLY to synthetic `virtual_silo` streams (which carry Gaussian thermal noise on 5m steps).
    # For `esp32_hardware` / `wokwi_esp32`, untouched Wokwi sliders legitimately emit constant quantized floats
    # indefinitely during live demos; hardware stuck faults trigger strictly when `sensor_status == "stuck"`.
    if not is_hardware_source and len(valid_hist) >= 4:
        curr_cmp = {**current, "temperature_c": float(raw_temp_c)} if (raw_temp_c is not None and math.isfinite(float(raw_temp_c))) else current
        stuck_window = [*valid_hist[-4:], curr_cmp]
        uniq_t = {round(float(r["temperature_c"]), 4) for r in stuck_window}
        uniq_rh = {round(float(r["humidity_pct"]), 4) for r in stuck_window}
        if len(uniq_t) == 1 and len(uniq_rh) == 1:
            return build_fault_risk(
                batch_id=batch_id,
                zone_id=zone_id,
                timestamp=ts,
                reason="Stuck/frozen sensor detected (0 variance over >=5 consecutive readings).",
                fixed_threshold_triggered=fixed_triggered,
                data_status="DATA_UNAVAILABLE",
                grain_type=grain_type,
                peer_zone_levels=resolved_peer_levels,
                quarantine_reason="FLATLINE",
                reliability_score=reliability_score,
            )

    # =========================================================================
    # STAGES 1-4: PHYSICS, SMOOTHING, CROSS-ZONE, CSI & 6H LINEAR FORECAST
    # =========================================================================
    feats = compute_feature_vector(
        current=current,
        valid_hist=valid_hist,
        peer_readings=peers,
        grain_type=grain_type,
        storage_days=storage_days,
    )

    dew_c = feats["dew_point_c"]
    margin_c = feats["condensation_margin_c"]
    emc_wb = feats["estimated_emc_pct"]
    aw_proxy = feats["water_activity_proxy"]
    cross_delta = feats["cross_zone_delta_t_c"]
    probe_delta = feats["probe_delta_c"]
    csi = feats["cumulative_spoilage_index"]
    physics_score = feats["physics_score"]
    forecast_temp_6h = feats["forecast_temp_6h"]
    forecast_rh_6h = feats["forecast_rh_6h"]
    gas_val = feats["gas_proxy_ppm"]
    rh_slope_hr = feats["rh_slope_pct_per_hr"]
    temp_slope_hr = feats["temp_slope_c_per_hr"]
    is_gust = feats["is_gust"]
    comps = feats["components"]

    # =========================================================================
    # STAGE 5: MONOTONIC THERMAL/MOISTURE FLOORS + RANDOM FOREST 12H PROBABILITY
    # =========================================================================
    probe_val = float(probe_c) if probe_c is not None else None
    co2_val = gas_val
    rank_map: dict[RiskLevel, int] = {"LOW": 0, "MODERATE": 1, "HIGH": 2, "CRITICAL": 3, "DATA_UNAVAILABLE": 4}

    if t_val >= 45.0 or (probe_val is not None and probe_val >= 48.0):
        thermal_excess = (
            max(0.0, t_val - 45.0) * 0.75
            + max(0.0, (probe_val if probe_val is not None else t_val) - 48.0) * 0.40
            + max(0.0, h_val - 50.0) * 0.05
        )
        floor_level: RiskLevel = "CRITICAL"
        floor_score = min(100.0, round(88.0 + thermal_excess, 2))
    elif not is_gust and (
        t_val >= 38.0
        or (t_val >= 33.5 and h_val >= 72.0)
        or (probe_val is not None and probe_val >= 40.0)
        or co2_val >= 1300.0
    ):
        high_excess = (
            max(0.0, t_val - 38.0) * 1.9
            + max(0.0, t_val - 33.5) * 0.8
            + max(0.0, h_val - 72.0) * 0.35
            + max(0.0, (probe_val if probe_val is not None else 0.0) - 40.0) * 1.4
            + max(0.0, co2_val - 1300.0) * 0.006
        )
        floor_level = "HIGH"
        floor_score = min(87.5, round(72.0 + high_excess, 2))
    elif not is_gust and (
        t_val >= 34.0
        or h_val >= 68.0
        or co2_val >= 900.0
        or (probe_val is not None and probe_val >= 35.0)
    ):
        mod_excess = (
            max(0.0, t_val - 34.0) * 5.2
            + max(0.0, h_val - 68.0) * 2.2
            + max(0.0, co2_val - 900.0) * 0.04
            + max(0.0, (probe_val if probe_val is not None else 0.0) - 35.0) * 3.2
        )
        floor_level = "MODERATE"
        floor_score = min(71.5, round(45.0 + mod_excess, 2))
    else:
        floor_level = "LOW"
        floor_score = 0.0

    physics_score = round(max(physics_score, floor_score), 2)

    raw_ml_prob = _predict_ml_prob_12h(
        feats["feature_array"],
        physics_score,
        rh_slope_hr,
        temp_slope_hr,
        use_rf_artifact=use_rf_artifact,
    )
    ml_prob = raw_ml_prob
    ml_floor_applied = False
    if is_gust:
        # Suppress nuisance ML spikes during 1-reading ambient gusts
        ml_prob = round(min(ml_prob, 0.34), 4)
    elif t_val >= 34.0 or (probe_val is not None and probe_val >= 38.0):
        # Prevent RF extrapolation dips when extreme heat depresses ASABE EMC
        thermal_ml_floor = min(0.99, round(0.48 + max(0.0, physics_score - 45.0) * 0.0092, 4))
        if thermal_ml_floor > ml_prob:
            ml_prob = round(thermal_ml_floor, 4)
            ml_floor_applied = True

    # =========================================================================
    # STAGE 6: EXPLAINABLE BILINGUAL DECISION TREE + HARDWARE TWIN
    # =========================================================================
    hotspot_flagged = cross_delta > 3.5 or probe_delta > 3.5
    if not is_gust and physics_score >= 88.0:
        tree_level: RiskLevel = "CRITICAL"
    elif (
        not is_gust
        and (
            physics_score >= 62.0
            or margin_c < 3.0
            or hotspot_flagged
            or (ml_prob >= 0.80 and physics_score >= 42.0)
        )
    ):
        tree_level = "HIGH"
    elif (
        not is_gust
        and (
            physics_score >= 35.0
            or emc_wb >= 14.0
            or csi >= 30.0
            or ml_prob >= 0.50
        )
    ):
        tree_level = "MODERATE"
    else:
        tree_level = "LOW"

    risk_level: RiskLevel = tree_level if rank_map[tree_level] >= rank_map[floor_level] else floor_level
    safety_floor_overridden = bool(
        ml_floor_applied or (rank_map[floor_level] > rank_map[tree_level]) or (floor_score > feats["physics_score"] + 5.0)
    )

    # Guarantee strict score-to-level consistency (never HIGH with 27/100 or CRITICAL < 88)
    if risk_level == "CRITICAL":
        physics_score = round(max(physics_score, 88.0), 2)
    elif risk_level == "HIGH":
        physics_score = round(max(physics_score, 72.0), 2)
    elif risk_level == "MODERATE":
        physics_score = round(max(physics_score, 45.0), 2)

    risk_score = round(min(100.0, max(physics_score, 0.78 * physics_score + 22.0 * ml_prob)), 2)
    if risk_level == "CRITICAL":
        risk_score = round(max(risk_score, 88.0), 2)
    elif risk_level == "HIGH":
        risk_score = round(max(risk_score, 72.0), 2)
    elif risk_level == "MODERATE":
        risk_score = round(max(risk_score, 45.0), 2)

    physics_norm = physics_score / 100.0
    disagreement_flag = False
    disagreement_note: str | None = None
    # Check raw RF probability as well so safety-floor overrides don't silently mask ML extrapolation divergence.
    eval_ml_for_disagree = raw_ml_prob if ml_floor_applied else ml_prob
    if abs(eval_ml_for_disagree - physics_norm) >= 0.28 or (
        physics_score < 36.0 and eval_ml_for_disagree >= 0.58
    ) or (physics_score >= 62.0 and eval_ml_for_disagree < 0.35):
        disagreement_flag = True
        if eval_ml_for_disagree > physics_norm:
            disagreement_note = (
                f"Physics score is {physics_score:.1f}/100 while 12h Random Forest forecast "
                f"sees elevated {eval_ml_for_disagree * 100:.1f}% risk probability from rising 6h moisture/heat "
                f"trajectory (6h forecast: {forecast_temp_6h:.1f}°C, {forecast_rh_6h:.1f}% RH)."
            )
        else:
            disagreement_note = (
                f"Physics stress score is elevated ({physics_score:.1f}/100) while raw 12h Random Forest "
                f"probability remains lower ({eval_ml_for_disagree * 100:.1f}%); inspect zone to confirm trend."
            )

    thermal_weight = max(
        0.2,
        comps["delta_comp"],
        max(0.0, (t_val - 32.0) * 3.2),
        max(0.0, ((probe_val if probe_val is not None else t_val) - 34.0) * 2.8),
    )
    raw_parts = [
        (
            "Estimated EMC Environmental Proxy",
            max(0.2, comps["emc_comp"]),
            f"Est. EMC {emc_wb:.1f}% wb (Environmental Proxy) • aw {aw_proxy:.2f}",
        ),
        (
            "Dew-Point Condensation Margin",
            max(0.2, comps["cond_comp"]),
            f"Margin {margin_c:.1f}°C (Dew Point {dew_c:.1f}°C)",
        ),
        (
            "Ambient & Core Thermal Stress",
            thermal_weight,
            (
                f"Air {t_val:.1f}°C • Core {probe_val:.1f}°C • Cross-zone ΔT {cross_delta:+.1f}°C"
                if probe_val is not None
                else f"Air {t_val:.1f}°C • Cross-zone ΔT {cross_delta:+.1f}°C"
            ),
        ),
        (
            "CO2 / Respiration Gas Proxy Trend",
            max(0.2, comps["gas_comp"]),
            f"CO2 proxy {gas_val:.0f} ppm • 6h RH forecast {forecast_rh_6h:.1f}%",
        ),
        (
            "Batch Storage Age & Sustained Exposure (CSI)",
            max(0.2, comps["age_csi_comp"] + comps["trend_boost"]),
            f"{storage_days:.0f} days stored • CSI {csi:.1f}/100",
        ),
    ]
    total_w = sum(w for _, w, _ in raw_parts)
    ranked = sorted(raw_parts, key=lambda x: x[1], reverse=True)[:4]
    ranked_total = sum(w for _, w, _ in ranked) or total_w
    contributors = [
        FeatureContributionPayload(
            factor=label,
            impact_pct=round((weight / ranked_total) * 100.0, 1),
            value_summary=summary,
        )
        for label, weight, summary in ranked
    ]

    zone_en = _ZONE_LABELS_EN.get(zone_id, zone_id)
    zone_te = _ZONE_LABELS_TE.get(zone_id, zone_id)
    ahead_of_static = (t_val <= 35.0) and (h_val <= 75.0)

    if risk_level == "CRITICAL":
        probe_note_en = f", core probe {probe_val:.1f}°C" if probe_val is not None else ""
        alert_en = (
            f"CRITICAL THERMAL/SPOILAGE RISK ({zone_en}): Severe thermal threshold exceeded "
            f"(air {t_val:.1f}°C, RH {h_val:.1f}%{probe_note_en}, risk score {risk_score:.0f}/100). "
            "Action: Activate emergency cooling/ventilation immediately and inspect grain stacks for acute heat damage."
        )
        alert_te = (
            f"తీవ్రమైన ఉష్ణోగ్రత/చెడిపోయే ప్రమాదం ({zone_te}): గిడ్డంగి వేడి ప్రమాదకర స్థాయిని దాటింది "
            f"(గాలి {t_val:.1f}°C, తేమ {h_val:.1f}%, స్కోరు {risk_score:.0f}/100). "
            "చర్య: వెంటనే అత్యవసర వెంటిలేషన్ ప్రారంభించి, ధాన్యం బస్తాలను తనిఖీ చేయండి."
        )
    elif risk_level == "HIGH":
        if not ahead_of_static:
            alert_en = (
                f"HIGH SPOILAGE RISK ({zone_en}): Severe thermal/moisture threshold exceeded "
                f"(air {t_val:.1f}°C, RH {h_val:.1f}%, estimated EMC proxy {emc_wb:.1f}%, score {risk_score:.0f}/100). "
                "Action: Start immediate ventilation and inspect stacks now."
            )
            alert_te = (
                f"అధిక చెడిపోయే ప్రమాదం ({zone_te}): వేడి/తేమ పరిమితి దాటింది "
                f"(గాలి {t_val:.1f}°C, తేమ {h_val:.1f}%, అంచనా EMC పర్యావరణ ప్రాక్సీ {emc_wb:.1f}%). "
                "చర్య: వెంటనే వెంటిలేషన్ ప్రారంభించి ధాన్యం బస్తాలను తనిఖీ చేయండి."
            )
        elif hotspot_flagged:
            alert_en = (
                f"HIGH SPOILAGE RISK ({zone_en}): Localized hot spot detected ahead of static alarms "
                f"(cross-zone ΔT {cross_delta:+.1f}°C, probe Δ {probe_delta:+.1f}°C, "
                f"estimated EMC proxy {emc_wb:.1f}%). Action: Open aeration louvers immediately, "
                "probe middle bags for self-heating, and schedule turning/re-stacking."
            )
            alert_te = (
                f"అధిక చెడిపోయే ప్రమాదం ({zone_te}): ధాన్యం బస్తాల మధ్య స్థానిక వేడి (హాట్ స్పాట్) "
                f"గుర్తించబడింది (ΔT {cross_delta:+.1f}°C, అంచనా EMC పర్యావరణ ప్రాక్సీ {emc_wb:.1f}%). "
                "చర్య: వెంటనే వెంటిలేషన్ తెరిచి, మధ్య బస్తాలను తనిఖీ చేసి గాలి తగిలేలా మార్చండి."
            )
        else:
            alert_en = (
                f"HIGH SPOILAGE RISK ({zone_en}): Severe moisture/condensation stress ahead of static alarms "
                f"(air {t_val:.1f}°C, RH {h_val:.1f}%, estimated EMC proxy {emc_wb:.1f}%, "
                f"dew-point margin {margin_c:.1f}°C). Action: Start dry-air ventilation immediately and inspect gunny stacks."
            )
            alert_te = (
                f"అధిక చెడిపోయే ప్రమాదం ({zone_te}): తీవ్రమైన తేమ మరియు కండెన్సేషన్ ప్రమాదం "
                f"(అంచనా EMC పర్యావరణ ప్రాక్సీ {emc_wb:.1f}%, డ్యూ-పాయింట్ మార్జిన్ {margin_c:.1f}°C). "
                "చర్య: వెంటనే పొడి గాలి వెంటిలేషన్ ప్రారంభించి, ధాన్యం బస్తాల వద్ద తేమను తనిఖీ చేయండి."
            )
    elif risk_level == "MODERATE":
        if ahead_of_static:
            alert_en = (
                f"MODERATE EARLY WARNING ({zone_en}): Rising moisture/thermal risk ahead of static alarms "
                f"(air {t_val:.1f}°C, RH {h_val:.1f}%, estimated EMC proxy {emc_wb:.1f}%, "
                f"dew-point margin {margin_c:.1f}°C, 6h forecast {forecast_rh_6h:.1f}% RH). "
                "Action: Inspect dunnage/stacks and plan dry-hour aeration."
            )
        else:
            alert_en = (
                f"MODERATE THERMAL/MOISTURE ALERT ({zone_en}): Elevated warehouse threshold exceeded "
                f"(air {t_val:.1f}°C, RH {h_val:.1f}%, estimated EMC proxy {emc_wb:.1f}%, "
                f"dew-point margin {margin_c:.1f}°C). Action: Ventilate immediately and inspect grain stacks."
            )
        alert_te = (
            f"మధ్యస్థ హెచ్చరిక ({zone_te}): గాలిలో తేమ లేదా వేడి పెరిగింది "
            f"(గాలి {t_val:.1f}°C, తేమ {h_val:.1f}%, అంచనా EMC పర్యావరణ ప్రాక్సీ {emc_wb:.1f}%). "
            "చర్య: పొడి గాలి ప్రసరణ (వెంటిలేషన్) ఏర్పాటు చేసి బస్తాలను పరిశీలించండి."
        )
    else:
        gust_note = " (Brief door-opening gust filtered cleanly.)" if is_gust else ""
        alert_en = (
            f"LOW ENVIRONMENTAL RISK ({zone_en}): Microclimate within safe storage bounds "
            f"(estimated EMC proxy {emc_wb:.1f}%, dew-point margin {margin_c:.1f}°C).{gust_note} "
            "Action: Continue routine scheduled godown monitoring."
        )
        alert_te = (
            f"తక్కువ పర్యావరణ ప్రమాదం ({zone_te}): నిల్వ వాతావరణం సురక్షిత పరిమితిలో ఉంది "
            f"(అంచనా EMC పర్యావరణ ప్రాక్సీ {emc_wb:.1f}%, డ్యూ-పాయింట్ మార్జిన్ {margin_c:.1f}°C). "
            "చర్య: సాధారణ రోజువారీ గోదాము తనిఖీలను కొనసాగించండి."
        )

    resolved_peer_levels[zone_id] = risk_level
    hardware_twin = build_hardware_twin(resolved_peer_levels)

    # Phase 1 Item 2: RH trend analysis across valid rolling history + current reading
    rh_series = [(str(r["timestamp"]), float(r["humidity_pct"])) for r in valid_hist]
    rh_series.append((ts, h_val))
    rh_trend = compute_rh_trend_analysis(rh_series)

    # Phase 1 Item 3: Grain moisture probe + Chung-Pfost / Modified Henderson EMC sanity check
    zone_measured_mc = current.get("grain_moisture_measured")
    if zone_measured_mc is None:
        if zone_id == "ZONE-MID" and current.get("moisture_mid") is not None:
            zone_measured_mc = current.get("moisture_mid")
        elif zone_id == "ZONE-LOWER" and current.get("moisture_lower") is not None:
            zone_measured_mc = current.get("moisture_lower")
    mc_sanity = evaluate_moisture_emc_sanity(
        measured_moisture_pct=float(zone_measured_mc) if zone_measured_mc is not None else None,
        temp_c=t_val,
        rh_pct=h_val,
        grain_type=grain_type,
    )

    # Phase 3 Item 5: Exact Magnus-Tetens Condensation Risk & Tier
    cond_eval = evaluate_condensation_risk(t_val, h_val)

    # Phase 3 Item 6: Stateful EWMA + CUSUM across Temp, RH, Moisture, Gas
    eff_mc_val = float(zone_measured_mc) if zone_measured_mc is not None else emc_wb
    spc_summary: dict[str, Any] | None = None
    if spc_manager is not None:
        spc_manager.update_zone(
            batch_id=batch_id,
            zone_id=zone_id,
            temperature_c=t_val,
            humidity_pct=h_val,
            moisture_pct=eff_mc_val,
            gas_ppm=gas_val,
            grain_type=grain_type,
        )
        spc_summary = spc_manager.get_zone_summary(batch_id, zone_id)

    # Phase 3 Item 7: 3D Spatial Hotspot Detection (Median, MAD Modified Z-score, Gradients & Persistence)
    spatial_summary: dict[str, Any] | None = None
    hotspot_is_confirmed = bool(hotspot_flagged)
    delta_spatial_val = cross_delta
    if hotspot_detector is not None:
        z_map: dict[str, Mapping[str, Any]] = {zone_id: current}
        for p in peers:
            pz = str(p.get("zone_id", ""))
            if pz and _is_valid_numeric_reading(p):
                z_map[pz] = p
        sp_res = hotspot_detector.evaluate(z_map, batch_id=batch_id, frame_key=ts)
        spatial_summary = hotspot_detector.to_zone_dict(sp_res, zone_id)
        hotspot_is_confirmed = bool(spatial_summary["hotspot_confirmed"])
        delta_spatial_val = float(spatial_summary["delta_spatial_c"])

    # Phase 3 Item 8: Pest & Spoilage Indicators (Domain Rules + Async Isolation Forest)
    ambient_warming = bool(temp_slope_hr > 0.35 and delta_spatial_val < 1.5)
    ps_eval = evaluate_pest_and_spoilage_indicators(
        temp_c=t_val,
        rh_pct=h_val,
        probe_temp_c=probe_val,
        moisture_pct=eff_mc_val,
        gas_ppm=gas_val,
        ambient_warming=ambient_warming,
        hotspot_confirmed=hotspot_is_confirmed,
        delta_spatial_c=delta_spatial_val,
        condensation_tier=cond_eval.risk_tier,
        exposure_hours_high_rh=exposure_hours_high_rh,
        anomaly_scorer=anomaly_scorer,
    )

    exp_meta = build_explainable_alert_metadata(
        zone_id=zone_id,
        grain_type=grain_type,
        risk_level=risk_level,
        is_quarantined=False,
        quarantine_reason=None,
        temp_c=t_val,
        rh_pct=h_val,
        moisture_pct=eff_mc_val,
        gas_ppm=gas_val,
        dew_point_c=dew_c,
        condensation_margin_c=margin_c,
        condensation_tier=cond_eval.risk_tier,
        hotspot_confirmed=hotspot_is_confirmed,
        delta_spatial_c=delta_spatial_val,
        pest_risk_score=ps_eval.pest_risk_score,
        spoilage_risk_score=ps_eval.spoilage_risk_score,
        indicator_flags=ps_eval.indicator_flags,
        ewma_cusum=spc_summary,
        breach_eta_hours=predicted_breach_eta_hours,
        exposure_degree_hours=exposure_degree_hours,
        reliability_score=reliability_score if reliability_score is not None else 100.0,
    )

    return RiskAssessmentPayload(
        batch_id=batch_id,
        zone_id=zone_id,
        timestamp=ts,
        data_status="VALID",
        fault_reason=None,
        is_quarantined=False,
        quarantine_reason=None,
        detected_faults=[],
        reliability_score=reliability_score if reliability_score is not None else 100.0,
        calibrated_temp_c=t_val,
        calibration_offset_c=cal_offset,
        rh_ma_short_pct=rh_trend.ma_short_pct,
        rh_ma_medium_pct=rh_trend.ma_medium_pct,
        rh_slope_1h_pct_per_hr=rh_trend.slope_1h_pct_per_hr,
        rh_slope_6h_pct_per_hr=rh_trend.slope_6h_pct_per_hr,
        rh_slope_24h_pct_per_hr=rh_trend.slope_24h_pct_per_hr,
        rh_trend_label=rh_trend.trend_label,
        rh_trend_label_te=rh_trend.trend_label_te,
        moisture_emc_sanity=MoistureSanityPayload(
            measured_moisture_pct=mc_sanity.measured_moisture_pct,
            emc_henderson_pct=mc_sanity.emc_henderson_pct,
            emc_chung_pfost_pct=mc_sanity.emc_chung_pfost_pct,
            emc_consensus_pct=mc_sanity.emc_consensus_pct,
            divergence_pct=mc_sanity.divergence_pct,
            sanity_status=mc_sanity.sanity_status,
            note_en=mc_sanity.note_en,
            note_te=mc_sanity.note_te,
        ),
        mq135_warming_up=mq135_warming_up,
        mq135_rs_r0_ratio=mq135_rs_r0,
        condensation_risk_tier=cond_eval.risk_tier,
        condensation_risk_tier_te=cond_eval.risk_tier_te,
        ewma_cusum=spc_summary,
        spatial_hotspot=spatial_summary,
        pest_risk_score=ps_eval.pest_risk_score,
        spoilage_risk_score=ps_eval.spoilage_risk_score,
        safe_storage_index=ps_eval.safe_storage_index,
        anomaly_score=ps_eval.anomaly_score,
        indicator_flags=list(ps_eval.indicator_flags),
        predicted_breach_eta_hours=predicted_breach_eta_hours,
        dew_point_c=dew_c,
        condensation_margin_c=margin_c,
        estimated_emc_pct=emc_wb,
        water_activity_proxy=aw_proxy,
        cumulative_spoilage_index=csi,
        cross_zone_delta_t_c=cross_delta,
        physics_score=physics_score,
        physics_risk_score=physics_score,
        risk_score=risk_score,
        model_inputs=list(feats["feature_array"]),
        ml_risk_prob_12h=ml_prob,
        raw_ml_risk_prob_12h=raw_ml_prob,
        safety_floor_overridden=safety_floor_overridden,
        forecast_temp_6h=forecast_temp_6h,
        forecast_rh_6h=forecast_rh_6h,
        risk_level=risk_level,
        disagreement_flag=disagreement_flag,
        disagreement_note=disagreement_note,
        fixed_threshold_triggered=fixed_triggered,
        top_contributors=contributors,
        reason_code=exp_meta.reason_code,
        explanation=BilingualTextPayload(en=exp_meta.explanation_en, te=exp_meta.explanation_te),
        evidence=exp_meta.evidence,
        recommended_action=BilingualTextPayload(
            en=exp_meta.recommended_action_en, te=exp_meta.recommended_action_te
        ),
        alert_english=alert_en,
        alert_telugu=alert_te,
        hardware_twin=hardware_twin,
        disclaimer=HONEST_DISCLAIMER,
    )


def evaluate_history_stream(
    readings: Sequence[SensorReadingPayload | Mapping[str, Any]],
    batch_context: Mapping[str, Any] | None = None,
    *,
    use_rf_artifact: bool = True,
) -> list[RiskAssessmentPayload]:
    """Chronologically evaluate a multi-zone telemetry stream with rolling zone histories."""
    reading_dicts = [_to_dict(item) for item in readings]
    if not reading_dicts:
        return []

    ctx = dict(batch_context) if batch_context is not None else {
        "batch_id": reading_dicts[0].get("batch_id", "PADDY-2026-01"),
        "grain_type": "paddy",
        "storage_days": 52.0,
    }

    per_zone_hist: dict[str, list[dict[str, Any]]] = {z: [] for z in ORDERED_ZONES}
    latest_by_zone: dict[str, dict[str, Any]] = {}
    latest_level_by_zone: dict[str, str] = {}
    outputs: list[RiskAssessmentPayload] = []

    for row in reading_dicts:
        zid = str(row["zone_id"])
        hist = per_zone_hist.get(zid, [])
        peers = [r for z, r in latest_by_zone.items() if z != zid]
        result = evaluate_zone(
            current_reading=row,
            recent_history=hist,
            peer_zone_readings=peers,
            batch_context=ctx,
            peer_risk_levels=latest_level_by_zone,
            use_rf_artifact=use_rf_artifact,
        )
        outputs.append(result)
        hist.append(row)
        per_zone_hist[zid] = hist[-64:]
        latest_by_zone[zid] = row
        latest_level_by_zone[zid] = result.risk_level

    return outputs
