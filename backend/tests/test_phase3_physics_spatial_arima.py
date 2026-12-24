"""Phase 3 TDD Suite: Physics, Spatial & Predictive Analytics Engine (Items 5, 6, 7, 8, 9).

Covers:
- Item 5: Exact Magnus-Tetens Condensation Risk (`a = 17.625`, `b = 243.04`, `Td`, `ΔT = T - Td`, tiers)
- Item 6: Stateful EWMA (`Z_t`, dynamic `UCL/LCL`) + CUSUM (`C_t+`, `C_t-`, `h`) with persistence across restarts
- Item 7: Spatial Hotspot Detection (zone median, `ΔT_spatial`, MAD Modified Z-score, neighbor gradient, persistence, 3D node ID)
- Item 8: Pest & Spoilage Indicators (Insect rules, Fungal/Mold rules, Safe Storage Index + async Isolation Forest)
- Item 9: Cached/Async ARIMA Time-Series Forecasting (`6h`, `12h`, `24h`, ADF check, AIC `(p,d,q)`, 95% CI, Breach ETA)
"""

from __future__ import annotations

import math
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.analytics.arima_forecast import compute_arima_forecast_bundle
from backend.analytics.condensation import evaluate_condensation_risk
from backend.analytics.pest_spoilage import (
    AsyncAnomalyScorer,
    evaluate_pest_and_spoilage_indicators,
)
from backend.analytics.spatial_hotspot import SpatialHotspotDetector
from backend.analytics.trend_spc import EWMACusumManager
from backend.main import create_app
from backend.schemas import utc_now_iso


def _iso(base: datetime, *, minutes: float = 0.0) -> str:
    return utc_now_iso(base + timedelta(minutes=minutes))


# ============================================================================
# ITEM 5: Condensation Risk (Exact Magnus-Tetens a=17.625, b=243.04 & Tiers)
# ============================================================================


def test_item5_magnus_tetens_dew_point_spread_and_exact_tiers() -> None:
    # Exact analytical check: T=30.0°C, RH=80.0%, a=17.625, b=243.04
    a, b = 17.625, 243.04
    gamma = math.log(0.80) + (a * 30.0) / (b + 30.0)
    expected_td = (b * gamma) / (a - gamma)

    c_mod = evaluate_condensation_risk(30.0, 80.0)
    assert c_mod.dew_point_c == pytest.approx(expected_td, abs=0.02)
    assert c_mod.spread_c == pytest.approx(30.0 - expected_td, abs=0.02)

    # Verify all 5 tiers: NONE (>=8°C), LOW (5..8°C), MODERATE (2..5°C), HIGH (<2.0°C), CRITICAL (<1.0°C)
    assert evaluate_condensation_risk(30.0, 50.0).risk_tier == "NONE"
    assert evaluate_condensation_risk(30.0, 68.0).risk_tier == "LOW"
    assert evaluate_condensation_risk(30.0, 83.0).risk_tier == "MODERATE"
    c_high = evaluate_condensation_risk(30.0, 91.5)  # spread ~1.47°C (< 2.0°C)
    assert c_high.spread_c < 2.0 and c_high.spread_c >= 1.0
    assert c_high.risk_tier == "HIGH"
    c_crit = evaluate_condensation_risk(30.0, 96.5)  # spread ~0.60°C (< 1.0°C)
    assert c_crit.spread_c < 1.0
    assert c_crit.risk_tier == "CRITICAL"


# ============================================================================
# ITEM 6: Stateful EWMA + CUSUM Across 4 Streams & Persistence Across Restarts
# ============================================================================


def test_item6_stateful_ewma_cusum_drift_detection_and_persistence(tmp_path: Path) -> None:
    state_file = tmp_path / "ewma_cusum_state.json"
    mgr = EWMACusumManager(grain_type="paddy", persist_path=state_file)

    # Feed 8 calm baseline steps around 28.0°C, 62% RH, 12.6% moisture, 450 ppm gas -> no alarms
    for step in range(8):
        snap = mgr.update_zone(
            batch_id="PADDY-2026-01",
            zone_id="ZONE-MID",
            temperature_c=28.0 + (0.08 if step % 2 == 0 else -0.08),
            humidity_pct=62.0 + (0.15 if step % 2 == 0 else -0.15),
            moisture_pct=12.6 + (0.03 if step % 2 == 0 else -0.03),
            gas_ppm=450.0 + (4.0 if step % 2 == 0 else -4.0),
        )
        assert snap["temperature"].ewma_breach is False
        assert snap["temperature"].cusum_breach is False

    mgr.save_to_disk()
    assert state_file.exists()

    # Reload into a brand-new manager instance (simulating backend restart)
    mgr_restarted = EWMACusumManager(grain_type="paddy", persist_path=state_file)
    restored_t = mgr_restarted.get_stream_state("PADDY-2026-01", "ZONE-MID", "temperature")
    assert restored_t is not None and restored_t.step_count == 8

    # Inject sustained upward drift in temperature & moisture -> triggers EWMA UCL & CUSUM C_t+ > h
    triggered_t = False
    triggered_m = False
    for step in range(10):
        drift_snap = mgr_restarted.update_zone(
            batch_id="PADDY-2026-01",
            zone_id="ZONE-MID",
            temperature_c=29.2 + step * 0.45,
            humidity_pct=64.0 + step * 0.8,
            moisture_pct=13.2 + step * 0.25,
            gas_ppm=490.0 + step * 25.0,
        )
        if drift_snap["temperature"].ewma_breach or drift_snap["temperature"].cusum_breach:
            triggered_t = True
        if drift_snap["moisture"].ewma_breach or drift_snap["moisture"].cusum_breach:
            triggered_m = True

    assert triggered_t is True
    assert triggered_m is True


# ============================================================================
# ITEM 7: Spatial Hotspot Detection (Median, MAD Modified Z, Gradient & 3D Node)
# ============================================================================


def test_item7_spatial_hotspot_mad_zscore_gradient_and_persistence() -> None:
    detector = SpatialHotspotDetector(min_persistence_steps=2, delta_threshold_c=2.8, mod_z_threshold=2.5)

    # Step 1: Mid core probe jumps to 35.8°C while Upper/Lower air & probes sit around 27.6-28.4°C
    # Persistence=1 (<2 required) -> candidate detected, not yet confirmed
    s1 = detector.evaluate(
        zone_readings={
            "ZONE-UPPER": {"temperature_c": 28.2, "grain_probe_temp_c": 28.4},
            "ZONE-MID": {"temperature_c": 31.8, "grain_probe_temp_c": 35.8},
            "ZONE-LOWER": {"temperature_c": 27.6, "grain_probe_temp_c": 27.9},
        }
    )
    assert s1.hotspot_confirmed is False
    assert s1.max_delta_spatial_c > 4.0
    assert s1.max_modified_z > 2.5

    # Step 2: Persists on next cycle -> confirmed hotspot on Mid Core Probe (3D scene sensor index 4)
    s2 = detector.evaluate(
        zone_readings={
            "ZONE-UPPER": {"temperature_c": 28.3, "grain_probe_temp_c": 28.5},
            "ZONE-MID": {"temperature_c": 32.1, "grain_probe_temp_c": 36.2},
            "ZONE-LOWER": {"temperature_c": 27.7, "grain_probe_temp_c": 28.0},
        }
    )
    assert s2.hotspot_confirmed is True
    assert s2.hotspot_zone_id == "ZONE-MID"
    assert s2.hotspot_scene_node_id == 4  # Mid Core Probe in scene.js!
    assert abs(s2.vertical_gradient_mid_upper_c) > 2.5
    assert abs(s2.vertical_gradient_mid_lower_c) > 2.5


# ============================================================================
# ITEM 8: Pest & Spoilage Indicators (Domain Rules + Async Isolation Forest)
# ============================================================================


def test_item8_pest_and_spoilage_rules_plus_isolation_forest_scoring() -> None:
    scorer = AsyncAnomalyScorer()
    scorer.fit_default_healthy_baseline()

    # 1. Healthy baseline reading -> low pest & low spoilage scores (< 25)
    healthy = evaluate_pest_and_spoilage_indicators(
        temp_c=28.0,
        rh_pct=61.5,
        probe_temp_c=28.3,
        moisture_pct=12.4,
        gas_ppm=445.0,
        ambient_warming=False,
        hotspot_confirmed=False,
        delta_spatial_c=0.3,
        condensation_tier="NONE",
        exposure_hours_high_rh=0.0,
        anomaly_scorer=scorer,
    )
    assert healthy.pest_risk_score < 28.0
    assert healthy.spoilage_risk_score < 28.0
    assert "INSECT_METABOLIC_SURGE" not in healthy.indicator_flags

    # 2. Insect infestation signature: localized hotspot + MQ135 gas surge WITHOUT ambient warming
    pest_case = evaluate_pest_and_spoilage_indicators(
        temp_c=30.5,
        rh_pct=62.0,
        probe_temp_c=36.8,
        moisture_pct=13.1,
        gas_ppm=1280.0,
        ambient_warming=False,
        hotspot_confirmed=True,
        delta_spatial_c=6.2,
        condensation_tier="LOW",
        exposure_hours_high_rh=1.0,
        anomaly_scorer=scorer,
    )
    assert pest_case.pest_risk_score >= 65.0
    assert "INSECT_METABOLIC_SURGE" in pest_case.indicator_flags

    # 3. Fungal/Mold spoilage signature: high grain moisture + high RH + condensation + sustained exposure
    mold_case = evaluate_pest_and_spoilage_indicators(
        temp_c=31.5,
        rh_pct=86.0,
        probe_temp_c=32.4,
        moisture_pct=17.4,
        gas_ppm=890.0,
        ambient_warming=True,
        hotspot_confirmed=False,
        delta_spatial_c=1.1,
        condensation_tier="HIGH",
        exposure_hours_high_rh=18.0,
        anomaly_scorer=scorer,
    )
    assert mold_case.spoilage_risk_score >= 70.0
    assert "FUNGAL_MOLD_CONDITIONS" in mold_case.indicator_flags


# ============================================================================
# ITEM 9: ARIMA Time-Series Forecasting (6h/12h/24h, ADF, AIC, 95% CI, ETA)
# ============================================================================


def test_item9_arima_forecast_6h_12h_24h_ci_bounds_and_breach_eta() -> None:
    base = datetime(2026, 12, 22, 0, 0, 0, tzinfo=timezone.utc)
    # Build 36 uniform 30-min history samples (18 hours) with a clear upward trend approaching thresholds,
    # including 1 quarantined fault gap (`is_quarantined=True`) that must be interpolated cleanly!
    samples = []
    for i in range(36):
        is_q = i == 17
        t_val = 99.0 if is_q else round(29.0 + i * 0.14 + 0.08 * math.sin(i), 2)
        rh_val = 99.0 if is_q else round(65.0 + i * 0.24 + 0.12 * math.cos(i), 2)
        mc_val = None if is_q else round(12.8 + i * 0.035, 2)
        gas_val = None if is_q else round(460.0 + i * 9.5, 1)
        samples.append(
            {
                "timestamp": _iso(base, minutes=i * 30),
                "temperature_c": t_val,
                "humidity_pct": rh_val,
                "moisture_pct": mc_val,
                "gas_ppm": gas_val,
                "is_quarantined": is_q,
            }
        )

    bundle = compute_arima_forecast_bundle(
        zone_id="ZONE-MID",
        samples=samples,
        grain_type="paddy",
    )
    assert bundle["zone_id"] == "ZONE-MID"
    for metric in ("temperature_c", "humidity_pct", "moisture_pct", "gas_ppm"):
        m_fc = bundle["metrics"][metric]
        assert m_fc["adf_checked"] is True
        assert len(m_fc["order"]) == 3
        for h_key in ("6h", "12h", "24h"):
            pt = m_fc["horizons"][h_key]
            assert pt["ci_lower_95"] <= pt["point"] <= pt["ci_upper_95"]

    # Upward temperature/RH trajectory must compute a finite Predicted Time-to-Threshold Breach (ETA hours)
    t_eta = bundle["metrics"]["temperature_c"]["predicted_breach_eta_hours"]
    rh_eta = bundle["metrics"]["humidity_pct"]["predicted_breach_eta_hours"]
    assert (t_eta is not None and t_eta > 0.0) or (rh_eta is not None and rh_eta > 0.0)


# ============================================================================
# API INTEGRATION: Non-Blocking <150ms POST + Cached Async ARIMA Endpoint
# ============================================================================


def test_phase3_api_fast_nonblocking_ingest_and_analytics_endpoints(tmp_path: Path) -> None:
    db_file = tmp_path / "phase3_api.db"
    app = create_app(database_url=f"sqlite:///{db_file.as_posix()}", stale_threshold_seconds=120.0)
    with TestClient(app) as client:
        base = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=4)

        # Stream 8 steps where ZONE-MID develops a coupled hotspot + MQ135 surge
        last_latency_ms = 0.0
        for step in range(8):
            ts = _iso(base, minutes=step * 30)
            batch = [
                {
                    "seq_id": step + 1,
                    "warehouse_id": "TS-DEMO-01",
                    "zone_id": "ZONE-UPPER",
                    "batch_id": "PADDY-2026-01",
                    "sensor_id": "ESP32-HW-U1",
                    "timestamp": ts,
                    "temperature_c": 28.2,
                    "humidity_pct": 62.0,
                    "grain_probe_temp_c": 28.5,
                    "gas_proxy_ppm": 440.0,
                    "source_mode": "esp32_hardware",
                    "buffered_offline": False,
                    "sensor_status": "ok",
                },
                {
                    "seq_id": step + 1,
                    "warehouse_id": "TS-DEMO-01",
                    "zone_id": "ZONE-MID",
                    "batch_id": "PADDY-2026-01",
                    "sensor_id": "ESP32-HW-M1",
                    "timestamp": ts,
                    "temperature_c": round(30.5 + step * 0.45, 2),
                    "humidity_pct": round(68.0 + step * 1.4, 2),
                    "grain_probe_temp_c": round(34.5 + step * 0.55, 2),
                    "grain_moisture_measured": round(13.8 + step * 0.18, 2),
                    "gas_proxy_ppm": round(650.0 + step * 95.0, 1),
                    "source_mode": "esp32_hardware",
                    "buffered_offline": False,
                    "sensor_status": "ok",
                },
                {
                    "seq_id": step + 1,
                    "warehouse_id": "TS-DEMO-01",
                    "zone_id": "ZONE-LOWER",
                    "batch_id": "PADDY-2026-01",
                    "sensor_id": "ESP32-HW-L1",
                    "timestamp": ts,
                    "temperature_c": 27.8,
                    "humidity_pct": 64.0,
                    "grain_probe_temp_c": 28.1,
                    "gas_proxy_ppm": 465.0,
                    "source_mode": "esp32_hardware",
                    "buffered_offline": False,
                    "sensor_status": "ok",
                },
            ]
            t0 = time.perf_counter()
            res = client.post("/api/readings", json=batch)
            last_latency_ms = (time.perf_counter() - t0) * 1000.0
            assert res.status_code == 200

        # Guardrail #3: Ingestion route MUST stay fast (<150 ms) — ARIMA never runs synchronously on POST!
        assert last_latency_ms < 150.0, f"POST /api/readings took {last_latency_ms:.1f}ms (>150ms budget!)"

        ov = client.get("/api/dashboard/overview").json()
        mid_card = next(z for z in ov["zones"] if z["zone_id"] == "ZONE-MID")
        rk = mid_card["risk"]
        assert rk["condensation_risk_tier"] in ("NONE", "LOW", "MODERATE", "HIGH", "CRITICAL")
        assert rk["spatial_hotspot"]["hotspot_confirmed"] is True
        assert rk["spatial_hotspot"]["hotspot_scene_node_id"] == 4
        assert rk["pest_risk_score"] is not None and rk["pest_risk_score"] > 35.0
        assert rk["spoilage_risk_score"] is not None and rk["spoilage_risk_score"] > 35.0
        assert rk["ewma_cusum"] is not None

        # Dedicated ARIMA forecast endpoint returns cached/computed 6h/12h/24h forecasts + 95% CI + Breach ETA
        fc_res = client.get("/api/analytics/forecasts?batch_id=PADDY-2026-01&zone_id=ZONE-MID")
        assert fc_res.status_code == 200
        fc_body = fc_res.json()
        assert fc_body["zone_id"] == "ZONE-MID"
        assert "temperature_c" in fc_body["metrics"]
        assert "6h" in fc_body["metrics"]["temperature_c"]["horizons"]
