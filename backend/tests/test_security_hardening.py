"""Security, scientific honesty, and analytics bug-fix regression tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.websockets import WebSocketDisconnect

from backend.analytics.arima_forecast import compute_arima_forecast_bundle
from backend.analytics.moisture_emc import compute_chung_pfost_emc_pct
from backend.analytics.mq135_gas import (
    MQ135CalibrationConfig,
    adc_to_mq135_ppm,
    compute_mq135_temp_rh_corr_factor,
)
from backend.analytics.spatial_hotspot import SpatialHotspotDetector
from backend.main import create_app
from backend.planning import Plan, evaluate as evaluate_plan
from backend.schemas import InspectionCreate, ScenarioStatusResponse, SensorReadingPayload
from backend.security import (
    build_cors_settings,
    is_origin_allowed,
    redact_secrets,
    safe_filename_segment,
    sanitize_csv_cell,
)
from backend.traceability.exposure_tracker import BatchExposureState, integrate_reading_exposure


def _utc_iso(offset_seconds: int = 0) -> str:
    dt = datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def _reading_payload(
    *,
    seq_id: int,
    sensor_id: str = "ESP32-HW-M1",
    zone_id: str = "ZONE-MID",
    source_mode: str = "esp32_hardware",
    temp: float | None = 29.0,
    rh: float | None = 62.0,
    status: str = "ok",
    offset_s: int = 0,
) -> dict:
    return {
        "seq_id": seq_id,
        "warehouse_id": "TS-DEMO-01",
        "zone_id": zone_id,
        "batch_id": "PADDY-2026-01",
        "sensor_id": sensor_id,
        "timestamp": _utc_iso(offset_s),
        "temperature_c": temp,
        "humidity_pct": rh,
        "grain_probe_temp_c": None if status == "offline" else (temp + 0.4 if temp is not None else None),
        "gas_proxy_ppm": None if status == "offline" else 460.0,
        "grain_moisture_measured": None,
        "source_mode": source_mode,
        "buffered_offline": False,
        "sensor_status": status,
    }


def test_production_mode_fails_closed_without_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GUARDIAN_ENV", "production")
    monkeypatch.setenv("ENABLE_DEMO_ENDPOINTS", "false")
    app = create_app(database_url="sqlite:///:memory:", device_api_key="", admin_api_key="")
    with TestClient(app) as c:
        r_ingest = c.post("/api/readings", json=_reading_payload(seq_id=1))
        assert r_ingest.status_code == 503

        r_insp = c.post(
            "/api/inspections",
            json={
                "zone_id": "ZONE-MID",
                "batch_id": "PADDY-2026-01",
                "inspector_name": "QA",
                "finding": "Test",
                "action_taken": "Checked",
            },
        )
        assert r_insp.status_code == 503

        r_demo = c.post("/api/simulate/scenario", json={"scenario": "hotspot_mid"})
        assert r_demo.status_code == 403

        r_fleet_demo = c.post("/api/fleet/demo")
        assert r_fleet_demo.status_code == 403

        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/ws/live"):
                pass


def test_production_mode_enforces_keys_and_ws_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GUARDIAN_ENV", "production")
    monkeypatch.setenv("ENABLE_DEMO_ENDPOINTS", "false")
    app = create_app(
        database_url="sqlite:///:memory:",
        device_api_key="prod-device-secret",
        admin_api_key="prod-admin-secret",
    )
    with TestClient(app) as c:
        # Missing / wrong device key rejected
        assert c.post("/api/readings", json=_reading_payload(seq_id=1)).status_code == 401
        assert (
            c.post(
                "/api/readings",
                json=_reading_payload(seq_id=1),
                headers={"X-Device-API-Key": "wrong"},
            ).status_code
            == 401
        )
        # Valid device key accepted
        assert (
            c.post(
                "/api/readings",
                json=_reading_payload(seq_id=1),
                headers={"X-Device-API-Key": "prod-device-secret"},
            ).status_code
            == 201
        )

        # Operator endpoints reject missing/wrong admin key and accept valid key
        assert (
            c.post(
                "/api/sensors/calibration",
                json={"sensor_id": "ESP32-HW-M1", "calibration_offset_c": 0.2},
            ).status_code
            == 401
        )
        assert (
            c.post(
                "/api/sensors/calibration",
                json={"sensor_id": "ESP32-HW-M1", "calibration_offset_c": 0.2},
                headers={"X-Admin-API-Key": "prod-admin-secret"},
            ).status_code
            == 200
        )

        # WebSocket rejects missing/wrong token and accepts valid token
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/ws/live"):
                pass
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/ws/live?token=nope"):
                pass
        with c.websocket_connect("/ws/live?token=prod-admin-secret") as ws:
            msg = ws.receive_json()
            assert msg["event"] == "connected"


def test_dev_api_readings_protects_hardware_sources_but_allows_local_virtual_demo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GUARDIAN_ENV", "development")
    monkeypatch.setenv("ENABLE_DEMO_ENDPOINTS", "true")
    monkeypatch.setenv("ALLOW_UNAUTH_LOCAL_DEMO", "true")
    app = create_app(database_url="sqlite:///:memory:", device_api_key="hw-key-123")
    with TestClient(app) as c:
        # Loopback virtual_silo works for offline judge demo
        r_vsim = c.post(
            "/api/readings",
            json=_reading_payload(seq_id=1, sensor_id="VSIM-ESP32-M1", source_mode="virtual_silo"),
        )
        assert r_vsim.status_code == 201

        # Hardware and Wokwi sources require X-Device-API-Key when configured
        assert (
            c.post(
                "/api/readings",
                json=_reading_payload(seq_id=2, sensor_id="ESP32-HW-M1", source_mode="esp32_hardware"),
            ).status_code
            == 401
        )
        assert (
            c.post(
                "/api/readings",
                json=_reading_payload(seq_id=3, sensor_id="WOKWI-ESP32-M1", source_mode="wokwi_esp32"),
            ).status_code
            == 401
        )
        assert (
            c.post(
                "/api/readings",
                json=_reading_payload(seq_id=4, sensor_id="ESP32-HW-M1", source_mode="esp32_hardware"),
                headers={"X-Device-API-Key": "hw-key-123"},
            ).status_code
            == 201
        )


def test_single_object_hw_post_during_demo_override_returns_200_not_500(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app(database_url="sqlite:///:memory:", device_api_key="hw-key")
    with TestClient(app) as c:
        # Simulate demo override active via hw_lease_state + active simulator status
        app.state.hw_lease_state["paused_for_demo"] = True
        monkeypatch.setattr(
            app.state.simulator_manager,
            "get_status",
            lambda: ScenarioStatusResponse(running=True, scenario="hotspot_mid", message="override"),
        )
        resp = c.post(
            "/api/readings",
            json=_reading_payload(seq_id=50, source_mode="esp32_hardware"),
            headers={"X-Device-API-Key": "hw-key"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["suppressed_by_demo_override"] is True
        assert body["accepted"] == 0
        app.state.hw_lease_state["paused_for_demo"] = False


def test_cors_blocks_wildcard_tunnels_and_invalid_lan_octets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CORS_ALLOWED_ORIGINS", raising=False)
    origins, _ = build_cors_settings()
    assert not is_origin_allowed("https://attacker.trycloudflare.com", origins)
    assert not is_origin_allowed("https://evil.onrender.com", origins)
    assert not is_origin_allowed("http://999.999.999.999:8000", origins)
    assert is_origin_allowed("http://192.168.1.42:5173", origins)


def test_csv_formula_sanitization_filename_safety_and_redaction() -> None:
    assert sanitize_csv_cell("=HYPERLINK(\"http://evil\",\"x\")").startswith("'")
    assert sanitize_csv_cell("  +SUM(A1:A2)").startswith("'")
    assert sanitize_csv_cell("@cmd").startswith("'")
    assert sanitize_csv_cell("Normal note") == "Normal note"
    assert sanitize_csv_cell(42.5) == 42.5
    assert ".." not in safe_filename_segment("../../etc/passwd")
    assert "/" not in safe_filename_segment("../../etc/passwd")
    redacted = redact_secrets("postgresql://user:supersecret@db.example.com:5432/app api_key=abc123")
    assert "supersecret" not in redacted
    assert "abc123" not in redacted


def test_mark_inspected_validates_batch_and_alert_ownership() -> None:
    app = create_app(database_url="sqlite:///:memory:")
    with TestClient(app) as c:
        # Unknown batch -> 404
        r_bad_batch = c.post(
            "/api/inspections/mark-inspected",
            json={
                "batch_id": "NO-SUCH-BATCH",
                "zone_id": "ZONE-MID",
                "inspector_name": "QA",
            },
        )
        assert r_bad_batch.status_code == 404

        # Trigger an alert on ZONE-MID (hotspot frames)
        for i in range(3):
            c.post(
                "/api/readings",
                json=_reading_payload(
                    seq_id=200 + i,
                    sensor_id="VSIM-ESP32-M1",
                    zone_id="ZONE-MID",
                    source_mode="virtual_silo",
                    temp=40.5,
                    rh=80.0,
                    offset_s=i * 60,
                ),
            )
        alerts = c.get("/api/alerts").json()
        assert len(alerts) >= 1
        mid_alert_id = alerts[0]["alert_id"]

        # Mismatched zone_id for alert_id must fail
        r_mismatch = c.post(
            "/api/inspections/mark-inspected",
            json={
                "batch_id": "PADDY-2026-01",
                "zone_id": "ZONE-UPPER",
                "alert_id": mid_alert_id,
                "inspector_name": "QA",
            },
        )
        assert r_mismatch.status_code == 409


def test_schema_honesty_and_photo_base64_validation() -> None:
    base = _reading_payload(seq_id=1, sensor_id="VSIM-ESP32-M1", source_mode="virtual_silo")
    # virtual_silo / wokwi_esp32 cannot claim calibrated moisture_mid or moisture_lower
    with pytest.raises(ValidationError):
        SensorReadingPayload.model_validate({**base, "moisture_mid": 14.5})
    with pytest.raises(ValidationError):
        SensorReadingPayload.model_validate({**base, "moisture_lower": 15.0})

    # String NaN/Infinity rejected
    with pytest.raises(ValidationError):
        SensorReadingPayload.model_validate({**base, "temperature_c": "NaN"})
    with pytest.raises(ValidationError):
        SensorReadingPayload.model_validate({**base, "humidity_pct": "Infinity"})

    # Offline rejects non-null moisture/mq135 extension fields
    with pytest.raises(ValidationError):
        SensorReadingPayload.model_validate(
            {
                **base,
                "temperature_c": None,
                "humidity_pct": None,
                "grain_probe_temp_c": None,
                "gas_proxy_ppm": None,
                "sensor_status": "offline",
                "mq135_raw": 1200,
            }
        )

    # Photo validation rejects malformed base64 and non-canonical image/jpg
    with pytest.raises(ValidationError):
        InspectionCreate(
            zone_id="ZONE-MID",
            inspector_name="QA",
            finding="Check",
            action_taken="Looked",
            photo_data_url="data:image/png;base64,not valid!!",
        )
    with pytest.raises(ValidationError):
        InspectionCreate(
            zone_id="ZONE-MID",
            inspector_name="QA",
            finding="Check",
            action_taken="Looked",
            photo_data_url="data:image/jpg;base64,iVBORw0KGgo=",
        )


def test_fresh_demo_isolates_state_files(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GUARDIAN_FRESH_DEMO", "1")
    app = create_app(database_url=f"sqlite:///{(tmp_path / 'fresh.db').as_posix()}")
    repo_backend = Path(__file__).resolve().parents[1]
    with TestClient(app):
        temp_dir = Path(app.state.ephemeral_state_dir)
        assert temp_dir.exists()
        assert temp_dir.resolve() != repo_backend.resolve()
        assert str(app.state.spc_manager._persist_path).startswith(str(temp_dir))
        assert str(app.state.calibration_store._path).startswith(str(temp_dir))
    # Cleanup ran on shutdown
    assert not temp_dir.exists()


def test_analytics_physics_and_planner_regression_fixes() -> None:
    # 1. MQ-135 curve doesn't double-count +400 ppm baseline and clamps t <= 38.8
    assert compute_mq135_temp_rh_corr_factor(55.0, 60.0) == compute_mq135_temp_rh_corr_factor(38.8, 60.0)
    # Clean-air calibration point Rs/R0 ≈ 1.0 -> ~116 ppm clamped to 350 ppm (NOT 516 or 800 ppm)
    cfg = MQ135CalibrationConfig(rl_kohm=10.0, r0_clean_air_kohm=76.63, vcc_volts=3.3)
    # For Rs ≈ 76.63 kOhm at 3.3V, v_out ≈ 3.3 * 10 / 86.63 ≈ 0.381 V -> adc ≈ 473
    clean_ppm = adc_to_mq135_ppm(raw_adc=473, temp_c=20.0, rh_pct=33.0, config=cfg)
    assert clean_ppm == 350.0

    # 2. Wheat Chung-Pfost constants give realistic ~12-13% wb at 25C, 60% RH
    wheat_emc = compute_chung_pfost_emc_pct(25.0, 60.0, grain_type="wheat")
    assert 11.0 <= wheat_emc <= 14.5

    # 3. ARIMA resamples high-frequency series and produces finite 6h/12h/24h forecasts
    t0 = datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)
    samples = [
        {
            "timestamp": (t0 + timedelta(minutes=5 * i)).isoformat().replace("+00:00", "Z"),
            "temperature_c": 28.0 + 0.05 * i,
            "humidity_pct": 62.0 + 0.1 * i,
            "moisture_pct": 12.2 + 0.01 * i,
            "gas_ppm": 450.0 + 1.0 * i,
            "is_quarantined": False,
        }
        for i in range(36)  # 3 hours span at 5-min step -> resampled onto 0.5h grid
    ]
    bundle = compute_arima_forecast_bundle(zone_id="ZONE-MID", samples=samples, grain_type="paddy")
    for key in ("temperature_c", "humidity_pct", "moisture_pct", "gas_ppm"):
        h = bundle["metrics"][key]["horizons"]
        assert h["6h"]["ci_lower_95"] <= h["6h"]["point"] <= h["6h"]["ci_upper_95"]
        assert h["24h"]["ci_lower_95"] <= h["24h"]["point"] <= h["24h"]["ci_upper_95"]

    # 4. SpatialHotspotDetector increments persistence ONCE per 3-zone frame when frame_key matches
    det = SpatialHotspotDetector(min_persistence_steps=2, delta_threshold_c=3.0)
    frame = {
        "ZONE-UPPER": {"temperature_c": 28.0, "grain_probe_temp_c": 28.2},
        "ZONE-MID": {"temperature_c": 38.0, "grain_probe_temp_c": 39.5},
        "ZONE-LOWER": {"temperature_c": 27.8, "grain_probe_temp_c": 28.0},
    }
    r1 = det.evaluate(frame, batch_id="B1", frame_key="2026-12-20T01:00:00Z")
    r2 = det.evaluate(frame, batch_id="B1", frame_key="2026-12-20T01:00:00Z")
    r3 = det.evaluate(frame, batch_id="B1", frame_key="2026-12-20T01:00:00Z")
    assert not r1.hotspot_confirmed and not r2.hotspot_confirmed and not r3.hotspot_confirmed
    assert r3.persistence_steps == 1
    r_next = det.evaluate(frame, batch_id="B1", frame_key="2026-12-20T01:05:00Z")
    assert r_next.hotspot_confirmed and r_next.persistence_steps == 2

    # 5. Exposure tracker does not triple-count 3 simultaneous zones and resets anchor on quarantine
    exp_state = BatchExposureState(safe_temp_limit_c=30.0)
    for zid in ("ZONE-UPPER", "ZONE-MID", "ZONE-LOWER"):
        integrate_reading_exposure(
            exp_state,
            zone_id=zid,
            timestamp="2026-12-20T00:00:00Z",
            temp_c=32.0,
            rh_pct=65.0,
        )
    for zid in ("ZONE-UPPER", "ZONE-MID", "ZONE-LOWER"):
        snap = integrate_reading_exposure(
            exp_state,
            zone_id=zid,
            timestamp="2026-12-20T01:00:00Z",
            temp_c=32.0,
            rh_pct=65.0,
        )
    assert snap.degree_hours_above_safe_temp == pytest.approx(2.0, abs=0.01)
    # Pre-existing persisted exposure baseline is preserved across 3 simultaneous zones without 3x inflation
    restored_state = BatchExposureState(safe_temp_limit_c=30.0, degree_hours_above_safe_temp=10.0)
    for zid in ("ZONE-UPPER", "ZONE-MID", "ZONE-LOWER"):
        integrate_reading_exposure(restored_state, zone_id=zid, timestamp="2026-12-20T00:00:00Z", temp_c=32.0, rh_pct=65.0)
    for zid in ("ZONE-UPPER", "ZONE-MID", "ZONE-LOWER"):
        rsnap = integrate_reading_exposure(restored_state, zone_id=zid, timestamp="2026-12-20T01:00:00Z", temp_c=32.0, rh_pct=65.0)
    assert rsnap.degree_hours_above_safe_temp == pytest.approx(12.0, abs=0.01)
    # Quarantine clears anchor so recovery step does not integrate across fault gap
    integrate_reading_exposure(
        exp_state,
        zone_id="ZONE-MID",
        timestamp="2026-12-20T01:30:00Z",
        temp_c=None,
        rh_pct=None,
        is_quarantined=True,
    )
    assert "ZONE-MID" not in exp_state.last_valid_by_zone

    # 6. planning.evaluate blocks aeration when outdoor air is warmer than grain (even if dew point is lower)
    fake_info = SimpleNamespace(
        batch_id="PADDY-2026-01",
        qty_mt=100.0,
        zones=[
            SimpleNamespace(
                zone_id=zid,
                is_stale=False,
                is_offline=False,
                latest_reading=SimpleNamespace(temperature_c=28.0, humidity_pct=78.0),
                risk=SimpleNamespace(risk_score=65.0, risk_level="HIGH"),
            )
            for zid in ("ZONE-UPPER", "ZONE-MID", "ZONE-LOWER")
        ],
    )
    plan_res = evaluate_plan(
        fake_info,
        Plan(treatment="air", outdoor_c=34.0, outdoor_rh=20.0, target=60.0),
    )
    assert plan_res["status"] == "AIR_BLOCKED"
