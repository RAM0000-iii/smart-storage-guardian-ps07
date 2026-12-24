"""Phase 2 Verification Tests:
- Portable JSON CART Random Forest (`forest.json`) & exact path-dependent TreeSHAP
- Explicit `safety_floor_overridden` metadata when thermal/moisture safety rules override raw RF output
- Dew-point boundary hardening (`RH=0%`, `RH=105%`, `T=-243.04°C`, unified `17.625/243.04` constants)
- 2-zone offline Spatial Hotspot detection fix & 1-zone false-positive protection
- Configurable EWMA/CUSUM `warmup_steps` (default `12`)
- 24h What-If simulator (`planning.py`) boundary delays, `AIR_BLOCKED`, and `DATA_UNAVAILABLE` withholding
- Reproducible `benchmark_metrics.json`, `paddy_emc.json`, and `api_latency.json` report validation
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from backend.analytics.condensation import evaluate_condensation_risk
from backend.analytics.spatial_hotspot import SpatialHotspotDetector
from backend.analytics.trend_spc import EWMACusumManager
from backend.check_paddy import report as paddy_report
from backend.planning import Plan, dew as plan_dew, evaluate as plan_evaluate
from backend.risk_engine import (
    compute_dew_point_c,
    evaluate_zone,
    explain_risk_prediction,
    get_risk_engine_status,
    load_rf_model,
)
from backend.schemas import (
    DashboardOverviewResponse,
    ScenarioStatusResponse,
    SensorReadingPayload,
    ZoneOverviewCard,
)

REPORTS_DIR = Path(__file__).resolve().parent.parent / "reports"


def test_portable_forest_and_exact_treeshap_with_safety_override() -> None:
    status = get_risk_engine_status()
    assert status["ml_engine_active"] is True
    assert status["forecaster_artifact_loaded"] is True
    assert status["rf_artifact_path"] == "backend/artifacts/forest.json"

    model = load_rf_model()["model"]
    for vec in (
        (28.0, 60.0, 19.5, 8.5, 11.8, 0.60, 0.5, 0.4, 0.0, 440.0, 0.0, 0.0, 60.0, 52.0),
        (34.2, 74.5, 29.1, 5.1, 14.3, 0.745, 4.1, 3.8, 22.0, 890.0, 0.4, 1.1, 79.5, 52.0),
        (46.0, 85.0, 42.9, 3.1, 16.2, 0.85, 9.0, 8.0, 65.0, 1500.0, 1.2, 2.0, 92.0, 90.0),
    ):
        base, phi = model.explain(vec)
        pred = float(model.predict_proba([vec])[0, 1])
        assert abs((base + sum(phi)) - pred) < 1e-6

    # Dry extreme heat: raw RF probability is low because EMC is dry, but safety floor MUST elevate to CRITICAL
    # and explicitly flag `safety_floor_overridden=True` so TreeSHAP never misleads operators.
    hot_dry = {
        "seq_id": 1,
        "warehouse_id": "TS-DEMO-01",
        "zone_id": "ZONE-MID",
        "batch_id": "PADDY-2026-01",
        "sensor_id": "S-HOT-DRY",
        "timestamp": "2026-12-23T12:00:00Z",
        "temperature_c": 47.0,
        "humidity_pct": 30.0,
        "grain_probe_temp_c": 49.0,
        "gas_proxy_ppm": 430.0,
        "source_mode": "wokwi_esp32",
        "sensor_status": "ok",
    }
    risk = evaluate_zone(hot_dry)
    assert risk.risk_level == "CRITICAL"
    assert risk.safety_floor_overridden is True
    assert risk.raw_ml_risk_prob_12h is not None
    assert risk.ml_risk_prob_12h is not None
    assert risk.ml_risk_prob_12h > risk.raw_ml_risk_prob_12h
    assert "model_inputs" not in risk.model_dump()  # Excluded from wire JSON

    exp = explain_risk_prediction(risk)
    assert exp is not None
    assert exp["safety_floor_overridden"] is True
    assert exp["override_note_en"]
    assert exp["override_note_te"]
    assert any("\u0c00" <= ch <= "\u0c7f" for ch in exp["override_note_te"])
    assert abs(exp["raw"] - risk.raw_ml_risk_prob_12h) < 1e-3


def test_dew_point_unified_constants_and_extreme_boundaries() -> None:
    assert plan_dew(30.0, 70.0) == compute_dew_point_c(30.0, 70.0)
    for t, rh in [(25.0, 0.0), (25.0, -5.0), (25.0, 105.0), (-5.0, 80.0), (-243.04, 50.0)]:
        dp1 = compute_dew_point_c(t, rh)
        dp2 = evaluate_condensation_risk(t, rh).dew_point_c
        dp3 = plan_dew(t, rh)
        assert math.isfinite(dp1) and math.isfinite(dp2) and math.isfinite(dp3)
        assert dp1 == dp3
        if t >= -50.0:
            assert dp1 <= t + 0.05


def test_spatial_hotspot_detects_confirmed_hotspot_with_one_zone_offline() -> None:
    # 1 of 3 zones offline (ZONE-LOWER offline): MID is +9.2°C warmer than UPPER -> must confirm on step 2
    det = SpatialHotspotDetector(min_persistence_steps=2, delta_threshold_c=2.8, mod_z_threshold=2.4)
    two_zone_readings = {
        "ZONE-UPPER": {"temperature_c": 28.0, "grain_probe_temp_c": 28.3},
        "ZONE-MID": {"temperature_c": 35.0, "grain_probe_temp_c": 37.5},
    }
    s1 = det.evaluate(two_zone_readings)
    assert s1.hotspot_confirmed is False  # Step 1: persistence not yet met
    s2 = det.evaluate(two_zone_readings)
    assert s2.hotspot_confirmed is True
    assert s2.hotspot_zone_id == "ZONE-MID"
    assert s2.hotspot_scene_node_id == 4

    # 2 of 3 zones offline (only 1 zone active): must NOT false-trigger a cross-zone hotspot
    det_single = SpatialHotspotDetector(min_persistence_steps=2, delta_threshold_c=2.8, mod_z_threshold=2.4)
    for _ in range(3):
        r = det_single.evaluate({"ZONE-MID": {"temperature_c": 36.0, "grain_probe_temp_c": 41.0}})
        assert r.hotspot_confirmed is False


def test_spc_configurable_warmup_steps_prevents_step1_false_alarm() -> None:
    # Default warmup_steps=12 suppresses premature alarm on early steps, then catches persistent drift >=12
    mgr_default = EWMACusumManager(grain_type="paddy", persist_path=None)
    for step in range(11):
        snap = mgr_default.update_zone(
            batch_id="B-WARM",
            zone_id="ZONE-MID",
            temperature_c=31.5,
            humidity_pct=72.0,
            moisture_pct=14.4,
            gas_ppm=620.0,
        )
        assert snap["temperature"].ewma_breach is False
        assert snap["temperature"].cusum_breach is False
        assert snap["temperature"].to_summary_dict()["warmup_complete"] is False

    snap12 = mgr_default.update_zone(
        batch_id="B-WARM",
        zone_id="ZONE-MID",
        temperature_c=31.5,
        humidity_pct=72.0,
        moisture_pct=14.4,
        gas_ppm=620.0,
    )
    assert snap12["temperature"].to_summary_dict()["warmup_complete"] is True
    assert snap12["temperature"].ewma_breach is True or snap12["temperature"].cusum_breach is True

    # Configurable shorter warmup_steps=4
    mgr_short = EWMACusumManager(grain_type="paddy", persist_path=None, warmup_steps=4)
    for step in range(3):
        s = mgr_short.update_zone(
            batch_id="B-SHORT", zone_id="ZONE-MID",
            temperature_c=32.0, humidity_pct=73.0, moisture_pct=14.5, gas_ppm=650.0,
        )
        assert s["temperature"].ewma_breach is False
    s4 = mgr_short.update_zone(
        batch_id="B-SHORT", zone_id="ZONE-MID",
        temperature_c=32.0, humidity_pct=73.0, moisture_pct=14.5, gas_ppm=650.0,
    )
    assert s4["temperature"].ewma_breach is True or s4["temperature"].cusum_breach is True


def test_planning_what_if_boundaries_and_missing_data_suppression() -> None:
    def _mock_ov(fault_zone: str | None = None) -> DashboardOverviewResponse:
        zones = []
        for zid, t, h in [("ZONE-UPPER", 30.0, 68.0), ("ZONE-MID", 35.5, 76.0), ("ZONE-LOWER", 29.0, 66.0)]:
            is_f = zid == fault_zone
            rd = SensorReadingPayload(
                seq_id=1, warehouse_id="TS-DEMO-01", zone_id=zid, batch_id="PADDY-2026-01",
                sensor_id=f"P-{zid}", timestamp="2026-12-23T12:00:00Z",
                temperature_c=None if is_f else t, humidity_pct=None if is_f else h,
                source_mode="wokwi_esp32", sensor_status="offline" if is_f else "ok",
            )
            rk = evaluate_zone(rd)
            zones.append(
                ZoneOverviewCard(
                    zone_id=zid, layer_position="Middle", label=zid, latest_reading=rd,
                    risk=rk, freshness_seconds=2.0, is_stale=False, is_offline=is_f,
                )
            )
        return DashboardOverviewResponse(
            generated_at="2026-12-23T12:00:02Z", warehouse_id="TS-DEMO-01", warehouse_name="Demo",
            district="Medchal", region_office="Hyd", is_simulated=False, batch_id="PADDY-2026-01",
            grain_type="paddy", storage_days=52, qty_mt=480.0, qr_code_payload="SSG:TS-DEMO-01:PADDY-2026-01",
            stale_threshold_seconds=90.0, active_alert_count=1, total_readings_ingested=3,
            active_scenario=ScenarioStatusResponse(running=False, message="idle"),
            zones=zones, simulated_telangana_regions=[],
        )

    ov_ok = _mock_ov()
    p0 = plan_evaluate(ov_ok, Plan(treatment="dry", delay=0))
    p23 = plan_evaluate(ov_ok, Plan(treatment="dry", delay=23))
    assert p0["status"] == "SIMULATED" and len(p0["selected"]["scores"]) == 25
    assert p0["selected"]["scores"][24][1] < p23["selected"]["scores"][24][1]

    air_blocked = plan_evaluate(ov_ok, Plan(treatment="air", outdoor_c=35.0, outdoor_rh=95.0))
    assert air_blocked["status"] == "AIR_BLOCKED"
    assert air_blocked["selected"] == air_blocked["baseline"]

    suppressed = plan_evaluate(_mock_ov("ZONE-LOWER"), Plan(treatment="dry", delay=3))
    assert suppressed["status"] == "DATA_UNAVAILABLE"
    assert suppressed["missing"] == ["ZONE-LOWER"]


def test_regenerated_benchmark_paddy_and_latency_reports_integrity() -> None:
    bench = json.loads((REPORTS_DIR / "benchmark_metrics.json").read_text(encoding="utf-8"))
    assert bench["artifact_path"] == "backend/artifacts/forest.json"
    assert bench["heldout_scenario_suite"]["smart_storage_guardian"]["f1_score"] >= 0.94
    assert bench["heldout_scenario_suite"]["sensor_fault_safety_rate"]["guardian_safe_handling_pct"] == 100.0
    assert bench["fault_engine_ms"]["n"] == 428
    assert bench["fault_engine_ms"]["median"] > 0.0

    paddy_saved = json.loads((REPORTS_DIR / "paddy_emc.json").read_text(encoding="utf-8"))
    assert paddy_saved == paddy_report()
    assert paddy_saved["metrics"]["both"]["n"] == 40
    assert paddy_saved["metrics"]["both"]["mae"] == 0.795

    lat = json.loads((REPORTS_DIR / "api_latency.json").read_text(encoding="utf-8"))
    assert lat["n"] == 100
    assert lat["median_ms"] > 0.0 and lat["p95_ms"] >= lat["median_ms"]
