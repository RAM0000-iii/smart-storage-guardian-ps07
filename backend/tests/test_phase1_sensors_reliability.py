"""Phase 1 TDD Suite: Physical Sensor Validation, RH Trends, Grain Moisture + EMC Sanity,
Physical MQ135 Calibration, and Sensor Reliability & Fault Quarantine (Items 1, 2, 3, 4, 14).
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.analytics.moisture_emc import (
    adc_to_grain_moisture_pct,
    compute_chung_pfost_emc_pct,
    compute_modified_henderson_emc_pct,
    evaluate_moisture_emc_sanity,
)
from backend.analytics.mq135_gas import (
    MQ135CalibrationConfig,
    MQ135StreamState,
    adc_to_mq135_ppm,
    compute_mq135_temp_rh_corr_factor,
    process_mq135_reading,
)
from backend.analytics.reliability import (
    SensorReliabilityTracker,
    detect_fault_taxonomy,
)
from backend.analytics.rh_trends import compute_rh_trend_analysis
from backend.analytics.sensor_validation import (
    SensorCalibrationStore,
    validate_temperature_reading,
)
from backend.main import create_app
from backend.schemas import utc_now_iso


def _iso(base: datetime, *, seconds: float = 0.0) -> str:
    return utc_now_iso(base + timedelta(seconds=seconds))


# ============================================================================
# ITEM 1: Temperature Sensor Validation (-20°C..85°C, spike rejection, offsets)
# ============================================================================


def test_item1_temperature_plausibility_calibration_offset_and_spike_rejection(tmp_path: Path) -> None:
    cfg_path = tmp_path / "sensor_calibration.json"
    store = SensorCalibrationStore(cfg_path)
    store.set_offset("ESP32-HW-U1", offset_c=-0.6)

    base = datetime(2026, 12, 23, 10, 0, 0, tzinfo=timezone.utc)

    # 1. Valid reading within [-20, 85]°C applies calibration offset
    v1 = validate_temperature_reading(
        sensor_id="ESP32-HW-U1",
        raw_temp_c=29.6,
        timestamp=_iso(base, seconds=0),
        prev_valid_temp_c=None,
        prev_valid_timestamp=None,
        calibration_store=store,
    )
    assert v1.is_valid is True
    assert v1.calibrated_temp_c == pytest.approx(29.0, abs=1e-3)
    assert v1.calibration_offset_c == pytest.approx(-0.6, abs=1e-3)
    assert v1.rejection_code is None

    # 2. Out-of-range hardware values (< -20°C or > 85°C) rejected immediately
    v_low = validate_temperature_reading(
        sensor_id="ESP32-HW-U1",
        raw_temp_c=-25.0,
        timestamp=_iso(base, seconds=10),
        prev_valid_temp_c=29.0,
        prev_valid_timestamp=_iso(base, seconds=0),
        calibration_store=store,
    )
    assert v_low.is_valid is False
    assert v_low.rejection_code == "OUT_OF_RANGE"

    v_high = validate_temperature_reading(
        sensor_id="ESP32-HW-U1",
        raw_temp_c=86.2,
        timestamp=_iso(base, seconds=10),
        prev_valid_temp_c=29.0,
        prev_valid_timestamp=_iso(base, seconds=0),
        calibration_store=store,
    )
    assert v_high.is_valid is False
    assert v_high.rejection_code == "OUT_OF_RANGE"

    # 3. Rate-of-change spike rejection on impossible short-window jump (e.g. +14°C in 10s on non-demo stream)
    v_spike = validate_temperature_reading(
        sensor_id="VSIM-ESP32-U1",
        raw_temp_c=43.5,
        timestamp=_iso(base, seconds=10),
        prev_valid_temp_c=29.0,
        prev_valid_timestamp=_iso(base, seconds=0),
        calibration_store=store,
        enforce_roc_spike=True,
    )
    assert v_spike.is_valid is False
    assert v_spike.rejection_code == "SPIKE_ANOMALY"


# ============================================================================
# ITEM 2: Relative Humidity Trend Analysis (MA, 1h/6h/24h slopes, labels)
# ============================================================================


def test_item2_rh_trend_moving_averages_slopes_and_bilingual_labels() -> None:
    base = datetime(2026, 12, 23, 0, 0, 0, tzinfo=timezone.utc)

    # Case A: Rapidly rising RH (+3.2% per hour over last 1h, sustained over 6h/24h)
    rising_rapid_pts = []
    for m in range(0, 24 * 60 + 1, 15):
        hr = m / 60.0
        if hr < 18.0:
            rh = 60.0 + 0.15 * hr
        elif hr < 23.0:
            rh = 62.7 + 0.8 * (hr - 18.0)
        else:
            rh = 66.7 + 3.5 * (hr - 23.0)
        rising_rapid_pts.append((_iso(base, seconds=m * 60), rh))

    res_rapid = compute_rh_trend_analysis(rising_rapid_pts)
    assert res_rapid.trend_label == "Rising Rapidly"
    assert any("\u0c00" <= ch <= "\u0c7f" for ch in res_rapid.trend_label_te)
    assert res_rapid.slope_1h_pct_per_hr is not None and res_rapid.slope_1h_pct_per_hr >= 2.0
    assert res_rapid.slope_6h_pct_per_hr is not None and res_rapid.slope_6h_pct_per_hr > 0.5
    assert res_rapid.slope_24h_pct_per_hr is not None and res_rapid.slope_24h_pct_per_hr > 0.1
    assert res_rapid.ma_short_pct is not None and res_rapid.ma_medium_pct is not None

    # Case B: Moderate rising (+0.9% / hr)
    rising_pts = [(_iso(base, seconds=m * 60), 62.0 + 0.9 * (m / 60.0)) for m in range(0, 361, 15)]
    res_rising = compute_rh_trend_analysis(rising_pts)
    assert res_rising.trend_label == "Rising"

    # Case C: Stable (~0.0% / hr)
    stable_pts = [(_iso(base, seconds=m * 60), 63.0 + 0.02 * math.sin(m)) for m in range(0, 361, 15)]
    res_stable = compute_rh_trend_analysis(stable_pts)
    assert res_stable.trend_label == "Stable"

    # Case D: Falling (-1.1% / hr)
    falling_pts = [(_iso(base, seconds=m * 60), 74.0 - 1.1 * (m / 60.0)) for m in range(0, 361, 15)]
    res_falling = compute_rh_trend_analysis(falling_pts)
    assert res_falling.trend_label == "Falling"


# ============================================================================
# ITEM 3: Capacitive Grain-Moisture ADC Calibration & EMC Sanity Cross-Check
# ============================================================================


def test_item3_capacitive_moisture_adc_calibration_and_emc_sanity_crosscheck() -> None:
    # Capacitive soil/grain probe on ESP32 12-bit ADC (dry air ~3200 -> ~9% MC, wet grain ~1350 -> ~24% MC)
    dry_mc = adc_to_grain_moisture_pct(3100)
    mid_mc = adc_to_grain_moisture_pct(2450)
    wet_mc = adc_to_grain_moisture_pct(1500)
    assert dry_mc is not None and mid_mc is not None and wet_mc is not None
    assert 8.0 <= dry_mc < mid_mc < wet_mc <= 26.0
    assert adc_to_grain_moisture_pct(0) is None  # shorted/disconnected ADC guard
    assert adc_to_grain_moisture_pct(4095) is None  # open-rail ADC guard

    # Chung-Pfost and Modified Henderson EMC models agree closely at 28°C, 65% RH for paddy (~12.4-13.5% wb)
    emc_hend = compute_modified_henderson_emc_pct(28.0, 65.0, "paddy")
    emc_cp = compute_chung_pfost_emc_pct(28.0, 65.0, "paddy")
    assert 11.0 <= emc_hend <= 14.5
    assert 11.0 <= emc_cp <= 14.8

    # Sanity cross-check: measured 13.1% vs equilibrium ~12.8% -> CONSISTENT
    sanity_ok = evaluate_moisture_emc_sanity(
        measured_moisture_pct=13.1,
        temp_c=28.0,
        rh_pct=65.0,
        grain_type="paddy",
    )
    assert sanity_ok.sanity_status == "CONSISTENT"
    assert abs(sanity_ok.divergence_pct or 0.0) < 3.0

    # Large divergence (e.g. wet grain pocket 21.5% in 52% RH dry headspace air) -> DIVERGENT_WET_GRAIN
    sanity_div = evaluate_moisture_emc_sanity(
        measured_moisture_pct=21.5,
        temp_c=29.0,
        rh_pct=52.0,
        grain_type="paddy",
    )
    assert sanity_div.sanity_status in ("DIVERGENT_WET_KERNEL", "CHECK_PROBE_CALIBRATION")
    assert (sanity_div.divergence_pct or 0.0) > 4.0


# ============================================================================
# ITEM 4: Physical MQ135 Integration (MA filter, warm-up, Rs/R0, T/RH comp)
# ============================================================================


def test_item4_mq135_moving_average_warmup_rs_r0_temp_rh_compensation() -> None:
    cfg = MQ135CalibrationConfig(
        rl_kohm=10.0,
        r0_clean_air_kohm=76.63,
        vcc_volts=3.3,
        warmup_seconds=20.0,
        ma_window=4,
    )
    state = MQ135StreamState()
    t0 = datetime(2026, 12, 23, 10, 0, 0, tzinfo=timezone.utc)

    # 1. During warm-up (< 20s since boot/first frame), reading is flagged warming_up=True
    w1 = process_mq135_reading(
        raw_adc=1150,
        temp_c=28.0,
        rh_pct=62.0,
        timestamp=_iso(t0, seconds=0),
        state=state,
        config=cfg,
        uptime_seconds=5.0,
    )
    assert w1.warming_up is True
    assert w1.rs_r0_ratio is not None and w1.rs_r0_ratio > 0

    # 2. Post warm-up: higher ADC voltage -> lower Rs -> lower Rs/R0 -> higher compensated gas ppm
    p_low = adc_to_mq135_ppm(raw_adc=750, temp_c=28.0, rh_pct=60.0, config=cfg)
    p_high = adc_to_mq135_ppm(raw_adc=2100, temp_c=28.0, rh_pct=60.0, config=cfg)
    assert p_low is not None and p_high is not None
    assert p_high > p_low >= 350.0

    # 3. Temp/RH compensation factor decreases Rs/R0 denominator distortion at higher T & RH
    cf_cool_dry = compute_mq135_temp_rh_corr_factor(20.0, 33.0)
    cf_hot_humid = compute_mq135_temp_rh_corr_factor(35.0, 85.0)
    assert cf_cool_dry > cf_hot_humid > 0.5

    # 4. Moving average smooths single noisy ADC jitter
    for step, raw_val in enumerate((900, 910, 905, 1300), start=1):
        out = process_mq135_reading(
            raw_adc=raw_val,
            temp_c=28.0,
            rh_pct=62.0,
            timestamp=_iso(t0, seconds=30 + step * 5),
            state=state,
            config=cfg,
            uptime_seconds=35.0 + step * 5,
        )
    unfiltered_1300 = adc_to_mq135_ppm(raw_adc=1300, temp_c=28.0, rh_pct=62.0, config=cfg)
    assert out.warming_up is False
    assert out.compensated_ppm is not None and unfiltered_1300 is not None
    assert out.compensated_ppm < unfiltered_1300


# ============================================================================
# ITEM 14: Sensor Reliability, 6-Fault Taxonomy & Analytics Quarantine
# ============================================================================


def test_item14_six_fault_modes_reliability_score_and_quarantine() -> None:
    tracker = SensorReliabilityTracker(expected_interval_sec=300.0)
    base = datetime(2026, 12, 23, 8, 0, 0, tzinfo=timezone.utc)

    # 5 healthy baseline packets -> score near 100
    for i in range(5):
        rep = tracker.record_reading(
            sensor_id="S-MID",
            zone_id="ZONE-MID",
            seq_id=i + 1,
            timestamp=_iso(base, seconds=i * 300),
            temp_c=28.0 + 0.12 * (i % 3),
            rh_pct=63.0 + 0.25 * (i % 2),
            probe_temp_c=28.3 + 0.12 * (i % 3),
            sensor_status="ok",
            source_mode="virtual_silo",
        )
        assert rep.is_quarantined is False
        assert rep.reliability_score >= 95.0

    # 1. OUT_OF_RANGE
    r_oor = tracker.record_reading(
        sensor_id="S-MID",
        zone_id="ZONE-MID",
        seq_id=6,
        timestamp=_iso(base, seconds=5 * 300),
        temp_c=118.0,
        rh_pct=63.0,
        probe_temp_c=28.4,
        sensor_status="ok",
        source_mode="virtual_silo",
    )
    assert r_oor.is_quarantined is True
    assert "OUT_OF_RANGE" in r_oor.detected_faults

    # 2. SPIKE_ANOMALY
    r_spk = tracker.record_reading(
        sensor_id="S-MID",
        zone_id="ZONE-MID",
        seq_id=7,
        timestamp=_iso(base, seconds=6 * 300),
        temp_c=42.5,
        rh_pct=63.2,
        probe_temp_c=28.5,
        sensor_status="ok",
        source_mode="virtual_silo",
    )
    assert r_spk.is_quarantined is True
    assert "SPIKE_ANOMALY" in r_spk.detected_faults

    # 3. DROPOUT/OFFLINE (seq jump + offline null)
    r_drop = tracker.record_reading(
        sensor_id="S-MID",
        zone_id="ZONE-MID",
        seq_id=10,  # missed seq 8, 9 -> lowers packet_delivery_rate_pct
        timestamp=_iso(base, seconds=9 * 300),
        temp_c=None,
        rh_pct=None,
        probe_temp_c=None,
        sensor_status="offline",
        source_mode="virtual_silo",
    )
    assert r_drop.is_quarantined is True
    assert "DROPOUT/OFFLINE" in r_drop.detected_faults
    assert r_drop.packet_delivery_rate_pct < 100.0
    assert r_drop.completeness_pct < 100.0

    # 4. FLATLINE (zero variance across consecutive virtual readings)
    flat_faults = detect_fault_taxonomy(
        temp_c=28.0,
        rh_pct=63.0,
        probe_temp_c=28.2,
        sensor_status="ok",
        source_mode="virtual_silo",
        recent_valid_temps=[28.0, 28.0, 28.0, 28.0, 28.0],
        recent_valid_rhs=[63.0, 63.0, 63.0, 63.0, 63.0],
        dt_seconds=300.0,
    )
    assert "FLATLINE" in flat_faults

    # 5. EXCESSIVE_NOISE (rapid alternating +/-4.5°C sawtooth oscillation)
    noise_faults = detect_fault_taxonomy(
        temp_c=32.5,
        rh_pct=63.0,
        probe_temp_c=28.5,
        sensor_status="ok",
        source_mode="virtual_silo",
        recent_valid_temps=[28.0, 32.4, 27.9, 32.6, 28.1],
        recent_valid_rhs=[63.0, 63.2, 62.9, 63.1, 63.0],
        dt_seconds=300.0,
    )
    assert "EXCESSIVE_NOISE" in noise_faults

    # 6. CROSS_SENSOR_DRIFT (colocated air sensor vs core/sibling probe diverges implausibly > 18°C)
    drift_faults = detect_fault_taxonomy(
        temp_c=24.0,
        rh_pct=62.0,
        probe_temp_c=47.5,
        sensor_status="ok",
        source_mode="virtual_silo",
        recent_valid_temps=[24.1, 24.0, 24.2],
        recent_valid_rhs=[62.0, 62.1, 61.9],
        dt_seconds=300.0,
        colocated_peer_temp_c=24.2,
    )
    assert "CROSS_SENSOR_DRIFT" in drift_faults


# ============================================================================
# API INTEGRATION: Backward-Compatible Payload + Validation/Reliability Routes
# ============================================================================


def test_phase1_api_backward_compatible_payload_and_live_endpoints(tmp_path: Path) -> None:
    db_file = tmp_path / "phase1_api.db"
    app = create_app(database_url=f"sqlite:///{db_file.as_posix()}", stale_threshold_seconds=120.0)
    with TestClient(app) as client:
        now = datetime.now(timezone.utc).replace(microsecond=0)

        # 1. Configure per-sensor calibration offset via live validation endpoint
        cal_res = client.post(
            "/api/sensors/calibration",
            json={"sensor_id": "ESP32-HW-M1", "calibration_offset_c": -0.5},
        )
        assert cal_res.status_code == 200
        assert cal_res.json()["calibration_offset_c"] == -0.5

        # 2. Ingest upgraded 8-sensor ESP32 payload with optional moisture_mid, moisture_lower, mq135_raw, mq135_ppm, sensor_health
        hw_batch = [
            {
                "seq_id": 1,
                "warehouse_id": "TS-DEMO-01",
                "zone_id": "ZONE-UPPER",
                "batch_id": "PADDY-2026-01",
                "sensor_id": "ESP32-HW-U1",
                "timestamp": _iso(now, seconds=0),
                "temperature_c": 28.8,
                "humidity_pct": 62.0,
                "grain_probe_temp_c": 29.1,
                "gas_proxy_ppm": None,
                "grain_moisture_measured": None,
                "mq135_raw": 980,
                "mq135_ppm": 462.5,
                "sensor_health": {"dht_upper": "ok", "ds18b20_upper": "ok", "mq135_warmup": False},
                "source_mode": "esp32_hardware",
                "buffered_offline": False,
                "sensor_status": "ok",
            },
            {
                "seq_id": 1,
                "warehouse_id": "TS-DEMO-01",
                "zone_id": "ZONE-MID",
                "batch_id": "PADDY-2026-01",
                "sensor_id": "ESP32-HW-M1",
                "timestamp": _iso(now, seconds=0),
                "temperature_c": 29.5,
                "humidity_pct": 64.5,
                "grain_probe_temp_c": 29.8,
                "gas_proxy_ppm": 475.0,
                "grain_moisture_measured": 13.4,
                "moisture_mid": 13.4,
                "mq135_raw": 1020,
                "mq135_ppm": 475.0,
                "sensor_health": {"dht_mid": "ok", "moisture_mid_adc": 2410},
                "source_mode": "esp32_hardware",
                "buffered_offline": False,
                "sensor_status": "ok",
            },
            {
                "seq_id": 1,
                "warehouse_id": "TS-DEMO-01",
                "zone_id": "ZONE-LOWER",
                "batch_id": "PADDY-2026-01",
                "sensor_id": "ESP32-HW-L1",
                "timestamp": _iso(now, seconds=0),
                "temperature_c": 27.9,
                "humidity_pct": 65.2,
                "grain_probe_temp_c": 28.2,
                "gas_proxy_ppm": 488.0,
                "grain_moisture_measured": 13.7,
                "moisture_lower": 13.7,
                "mq135_raw": 1060,
                "mq135_ppm": 488.0,
                "source_mode": "esp32_hardware",
                "buffered_offline": False,
                "sensor_status": "ok",
            },
        ]
        r_post = client.post("/api/readings", json=hw_batch)
        assert r_post.status_code == 200
        post_body = r_post.json()
        assert post_body["accepted"] == 3

        # Verify additive RH trend, moisture EMC sanity, and reliability fields in risk response
        mid_res = next(it for it in post_body["results"] if it["reading"]["zone_id"] == "ZONE-MID")
        assert mid_res["risk"]["rh_trend_label"] in ("Rising Rapidly", "Rising", "Stable", "Falling")
        assert mid_res["risk"]["moisture_emc_sanity"] is not None
        assert mid_res["risk"]["reliability_score"] is not None
        assert 0.0 <= mid_res["risk"]["reliability_score"] <= 100.0

        # 3. Faulty spike / out-of-range reading gets quarantined as maintenance alert (NOT spoilage HIGH/CRITICAL!)
        fault_res = client.post(
            "/api/readings",
            json={
                "seq_id": 2,
                "warehouse_id": "TS-DEMO-01",
                "zone_id": "ZONE-MID",
                "batch_id": "PADDY-2026-01",
                "sensor_id": "ESP32-HW-M1",
                "timestamp": _iso(now, seconds=10),
                "temperature_c": 94.0,
                "humidity_pct": 64.5,
                "grain_probe_temp_c": 29.8,
                "source_mode": "esp32_hardware",
                "buffered_offline": False,
                "sensor_status": "ok",
            },
        )
        assert fault_res.status_code == 201
        f_risk = fault_res.json()["risk"]
        assert f_risk["risk_level"] == "DATA_UNAVAILABLE"
        assert f_risk["is_quarantined"] is True
        assert f_risk["quarantine_reason"] == "OUT_OF_RANGE"

        # 4. Live sensor validation & reliability endpoints return real tracked metrics
        val_ep = client.get("/api/sensors/validation")
        assert val_ep.status_code == 200
        val_data = val_ep.json()
        assert "sensors" in val_data
        assert any(s["sensor_id"] == "ESP32-HW-M1" for s in val_data["sensors"])

        rel_ep = client.get("/api/sensors/reliability")
        assert rel_ep.status_code == 200
        rel_data = rel_ep.json()
        assert "sensors" in rel_data
        mid_rel = next(s for s in rel_data["sensors"] if s["sensor_id"] == "ESP32-HW-M1")
        assert mid_rel["fault_count"] >= 1
        assert mid_rel["reliability_score"] < 100.0
