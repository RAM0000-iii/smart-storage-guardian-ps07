"""Comprehensive End-to-End Verification Suite for Smart Storage Guardian Backend."""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.database import create_db_runtime, normalize_database_url
from backend.main import create_app


def _iso_step(base: datetime, minutes: int) -> str:
    return (base + timedelta(minutes=minutes)).astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _make_reading(
    *,
    seq_id: int,
    zone_id: str,
    sensor_id: str,
    timestamp: str,
    temp: float | None = 28.2,
    rh: float | None = 62.5,
    probe: float | None = 28.6,
    gas: float | None = 445.0,
    status: str = "ok",
    source_mode: str = "virtual_silo",
    buffered_offline: bool = False,
) -> dict:
    return {
        "seq_id": seq_id,
        "warehouse_id": "TS-DEMO-01",
        "zone_id": zone_id,
        "batch_id": "PADDY-2026-01",
        "sensor_id": sensor_id,
        "timestamp": timestamp,
        "temperature_c": temp,
        "humidity_pct": rh,
        "grain_probe_temp_c": probe,
        "gas_proxy_ppm": gas,
        "grain_moisture_measured": None,
        "source_mode": source_mode,
        "buffered_offline": buffered_offline,
        "sensor_status": status,
    }


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_guardian.db"
    app = create_app(
        database_url=f"sqlite:///{db_file.as_posix()}",
        stale_threshold_seconds=3600.0,
        device_api_key="test-secret-esp32-key",
    )
    with TestClient(app) as test_client:
        yield test_client


def test_database_url_normalization_and_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    norm_pg = normalize_database_url("postgres://user:pass@aws-1-eu-west-1.pooler.supabase.com:5432/postgres")
    assert norm_pg.startswith("postgresql+psycopg://")
    assert "sslmode=require" in norm_pg

    norm_pg2 = normalize_database_url("postgresql://user:pass@host:6543/postgres")
    assert norm_pg2.startswith("postgresql+psycopg://")
    assert "sslmode=require" in norm_pg2

    # Unreachable Postgres with ALLOW_SQLITE_FALLBACK=true falls back cleanly & redacts password
    fallback_db = tmp_path / "fallback.db"
    monkeypatch.setattr("backend.database.resolve_sqlite_url", lambda: f"sqlite:///{fallback_db.as_posix()}")
    rt = create_db_runtime(
        "postgresql://user:SuperSecret123@127.0.0.1:59999/postgres?sslmode=require",
        allow_sqlite_fallback=True,
    )
    try:
        assert rt.db_mode == "sqlite_local"
        assert rt.db_fallback_reason is not None
        assert "SuperSecret123" not in rt.db_fallback_reason
    finally:
        rt.engine.dispose()


def test_health_seed_and_qr(client: TestClient):
    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["db_mode"] == "sqlite_local"
    assert body["database"]["tables_registered"] == 10
    assert body["database"]["journal_mode"] == "wal"

    ov = client.get("/api/dashboard/overview")
    assert ov.status_code == 200
    ov_data = ov.json()
    assert ov_data["warehouse_id"] == "TS-DEMO-01"
    assert ov_data["is_simulated"] is False
    assert ov_data["batch_id"] == "PADDY-2026-01"
    assert ov_data["qr_code_payload"] == "SSG:TS-DEMO-01:PADDY-2026-01"
    assert [z["zone_id"] for z in ov_data["zones"]] == ["ZONE-UPPER", "ZONE-MID", "ZONE-LOWER"]
    assert all(z["label"] for z in ov_data["zones"])

    regions = ov_data["simulated_telangana_regions"]
    assert len(regions) == 5
    offices = {r["region_office"] for r in regions}
    assert offices == {"Hyderabad", "Nalgonda", "Karimnagar", "Nizamabad", "Warangal"}
    assert all(r["is_simulated"] is True for r in regions)
    assert all("simulated_red_count" in r and "simulated_orange_count" in r and "simulated_fault_count" in r for r in regions)

    # QR batch lookup by both batch_id and full QR payload
    b1 = client.get("/api/batches/PADDY-2026-01")
    assert b1.status_code == 200
    assert b1.json()["qr_code_payload"] == "SSG:TS-DEMO-01:PADDY-2026-01"

    b2 = client.get("/api/batches/SSG:TS-DEMO-01:PADDY-2026-01")
    assert b2.status_code == 200
    assert b2.json()["batch_id"] == "PADDY-2026-01"

    b404 = client.get("/api/batches/UNKNOWN-BATCH-999")
    assert b404.status_code == 404


def test_normal_flow_and_overview(client: TestClient):
    now = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=15)
    for step in range(3):
        ts = _iso_step(now, step * 5)
        batch = [
            _make_reading(seq_id=step + 1, zone_id="ZONE-UPPER", sensor_id="S-U1", timestamp=ts, temp=28.3, rh=61.5, probe=28.6),
            _make_reading(seq_id=step + 1, zone_id="ZONE-MID", sensor_id="S-M1", timestamp=ts, temp=27.8, rh=62.5, probe=28.2),
            _make_reading(seq_id=step + 1, zone_id="ZONE-LOWER", sensor_id="S-L1", timestamp=ts, temp=27.1, rh=63.8, probe=27.5),
        ]
        r = client.post("/api/readings", json=batch)
        assert r.status_code == 200
        data = r.json()
        assert data["accepted"] == 3
        for item in data["results"]:
            risk = item["risk"]
            assert risk["data_status"] == "VALID"
            assert risk["risk_level"] == "LOW"
            assert risk["fixed_threshold_triggered"] is False
            assert risk["forecast_temp_6h"] is not None
            assert risk["forecast_rh_6h"] is not None
            assert 0.0 <= risk["ml_risk_prob_12h"] <= 1.0

    ov = client.get("/api/dashboard/overview").json()
    assert ov["total_readings_ingested"] == 9
    assert ov["hardware_twin"] == {
        "led_u": "GREEN",
        "led_m": "GREEN",
        "led_l": "GREEN",
        "buzzer_active": False,
    }

    hist = client.get("/api/batches/PADDY-2026-01/history?limit=50")
    assert hist.status_code == 200
    hdata = hist.json()
    assert hdata["total_points"] == 9
    assert len(hdata["by_zone"]["ZONE-MID"]) == 3


def test_humidity_creep_early_warning(client: TestClient):
    now = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=80)
    guardian_warned_before_fixed = False

    for step in range(12):
        ts = _iso_step(now, step * 5)
        rh = round(67.0 + step * 0.72, 2)  # Reaches 74.92% RH (< 75.0% static alarm!)
        temp = round(28.0 + step * 0.08, 2)
        gas = round(480.0 + step * 18.0, 1)
        resp = client.post(
            "/api/readings",
            json=_make_reading(
                seq_id=100 + step,
                zone_id="ZONE-LOWER",
                sensor_id="CREEP-L1",
                timestamp=ts,
                temp=temp,
                rh=rh,
                probe=temp + 0.4,
                gas=gas,
            ),
        )
        assert resp.status_code == 201
        risk = resp.json()["risk"]
        if risk["risk_level"] in ("MODERATE", "HIGH") and not risk["fixed_threshold_triggered"]:
            guardian_warned_before_fixed = True
            assert len(risk["top_contributors"]) >= 3
            assert any("\u0c00" <= ch <= "\u0c7f" for ch in risk["alert_telugu"])

    assert guardian_warned_before_fixed, "Guardian must warn during sustained humidity creep before 75% RH static threshold"

    alerts = client.get("/api/alerts?status=OPEN&limit=20").json()
    assert len(alerts) >= 1
    assert alerts[0]["zone_id"] == "ZONE-LOWER"
    assert alerts[0]["forecast_rh_6h"] is not None


def test_hotspot_mid_and_probe_delta(client: TestClient):
    now = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=10)
    ts = _iso_step(now, 0)
    # Seed cool upper & lower peer zones
    client.post(
        "/api/readings",
        json=[
            _make_reading(seq_id=201, zone_id="ZONE-UPPER", sensor_id="HS-U1", timestamp=ts, temp=27.8, rh=62.0, probe=28.0),
            _make_reading(seq_id=201, zone_id="ZONE-LOWER", sensor_id="HS-L1", timestamp=ts, temp=27.4, rh=63.0, probe=27.8),
        ],
    )
    # Mid zone self-heating: T=33.2°C (below 35°C static!), ΔT > 5°C, grain probe=36.5°C
    res = client.post(
        "/api/readings",
        json=_make_reading(
            seq_id=201,
            zone_id="ZONE-MID",
            sensor_id="HS-M1",
            timestamp=ts,
            temp=33.2,
            rh=69.5,
            probe=36.5,
            gas=790.0,
        ),
    )
    assert res.status_code == 201
    risk = res.json()["risk"]
    assert risk["cross_zone_delta_t_c"] > 3.5
    assert risk["risk_level"] == "HIGH"
    assert risk["fixed_threshold_triggered"] is False
    assert risk["hardware_twin"]["led_m"] == "RED"
    assert risk["hardware_twin"]["buzzer_active"] is True


def test_transient_spikes_rejection(client: TestClient):
    now = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=30)
    # 4 calm readings in ZONE-UPPER
    for step in range(4):
        ts = _iso_step(now, step * 5)
        r = client.post(
            "/api/readings",
            json=_make_reading(
                seq_id=300 + step,
                zone_id="ZONE-UPPER",
                sensor_id="GUST-U1",
                timestamp=ts,
                temp=28.4,
                rh=61.5 + step * 0.1,
                probe=28.7,
            ),
        )
        assert r.status_code == 201
        assert r.json()["risk"]["risk_level"] == "LOW"

    # Single 1-step door-opening humid gust crossing 75% RH (within physical jump limit <=25%)
    gust_res = client.post(
        "/api/readings",
        json=_make_reading(
            seq_id=304,
            zone_id="ZONE-UPPER",
            sensor_id="GUST-U1",
            timestamp=_iso_step(now, 20),
            temp=31.6,
            rh=77.5,
            probe=28.9,
        ),
    )
    assert gust_res.status_code == 201
    risk = gust_res.json()["risk"]
    assert risk["fixed_threshold_triggered"] is True
    assert risk["risk_level"] == "LOW"


def test_all_sensor_faults_data_unavailable(client: TestClient):
    now = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=60)

    # 1. Sensor disconnect (offline / null)
    r_disc = client.post(
        "/api/readings",
        json=_make_reading(
            seq_id=401,
            zone_id="ZONE-MID",
            sensor_id="FLT-M1",
            timestamp=_iso_step(now, 0),
            temp=None,
            rh=None,
            probe=None,
            gas=None,
            status="offline",
        ),
    )
    assert r_disc.status_code == 201
    disc_risk = r_disc.json()["risk"]
    assert disc_risk["data_status"] == "DATA_UNAVAILABLE"
    assert disc_risk["risk_level"] == "DATA_UNAVAILABLE"
    assert disc_risk["physics_score"] is None
    assert disc_risk["ml_risk_prob_12h"] is None
    assert disc_risk["hardware_twin"]["led_m"] == "AMBER_FAULT"
    assert disc_risk["hardware_twin"]["buzzer_active"] is True

    # 2. Sensor implausible (T=145°C even with sensor_status="ok")
    r_imp = client.post(
        "/api/readings",
        json=_make_reading(
            seq_id=402,
            zone_id="ZONE-LOWER",
            sensor_id="FLT-L1",
            timestamp=_iso_step(now, 5),
            temp=145.0,
            rh=99.0,
            probe=145.0,
            status="ok",
        ),
    )
    assert r_imp.status_code == 201
    imp_risk = r_imp.json()["risk"]
    assert imp_risk["data_status"] == "DATA_UNAVAILABLE"
    assert imp_risk["risk_level"] == "DATA_UNAVAILABLE"
    assert imp_risk["physics_score"] is None
    assert imp_risk["ml_risk_prob_12h"] is None

    # 3. Stuck/frozen sensor (5 identical readings with sensor_status="ok")
    last_stuck_risk = None
    for idx in range(5):
        r_stk = client.post(
            "/api/readings",
            json=_make_reading(
                seq_id=500 + idx,
                zone_id="ZONE-UPPER",
                sensor_id="FLT-U1",
                timestamp=_iso_step(now, 10 + idx * 5),
                temp=29.0,
                rh=63.0,
                probe=29.2,
                status="ok",
            ),
        )
        assert r_stk.status_code == 201
        last_stuck_risk = r_stk.json()["risk"]

    assert last_stuck_risk is not None
    assert last_stuck_risk["data_status"] == "DATA_UNAVAILABLE"
    assert last_stuck_risk["risk_level"] == "DATA_UNAVAILABLE"
    assert last_stuck_risk["physics_score"] is None
    assert last_stuck_risk["ml_risk_prob_12h"] is None

    # 4. Impossible single-step jump (|dT| > 8°C)
    r_jump = client.post(
        "/api/readings",
        json=_make_reading(
            seq_id=505,
            zone_id="ZONE-UPPER",
            sensor_id="FLT-U1",
            timestamp=_iso_step(now, 35),
            temp=41.5,
            rh=64.0,
            probe=30.0,
            status="ok",
        ),
    )
    assert r_jump.status_code == 201
    jump_risk = r_jump.json()["risk"]
    assert jump_risk["data_status"] == "DATA_UNAVAILABLE"
    assert jump_risk["risk_level"] == "DATA_UNAVAILABLE"
    assert jump_risk["physics_score"] is None
    assert jump_risk["ml_risk_prob_12h"] is None


def test_duplicate_seq_id_and_device_alias(client: TestClient):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    payload = _make_reading(
        seq_id=601,
        zone_id="ZONE-UPPER",
        sensor_id="DUP-U1",
        timestamp=_iso_step(now, 0),
        temp=28.0,
        rh=62.0,
    )
    r1 = client.post("/api/readings", json=payload)
    assert r1.status_code == 201

    # Single duplicate -> 409 Conflict
    r_dup = client.post("/api/readings", json=payload)
    assert r_dup.status_code == 409
    assert r_dup.json()["duplicate"] is True

    # Batch with 1 duplicate + 1 new -> 200 OK, skips duplicate cleanly
    payload_new = _make_reading(
        seq_id=602,
        zone_id="ZONE-UPPER",
        sensor_id="DUP-U1",
        timestamp=_iso_step(now, 5),
        temp=28.2,
        rh=62.5,
    )
    r_batch = client.post("/api/readings", json=[payload, payload_new])
    assert r_batch.status_code == 200
    assert r_batch.json()["accepted"] == 1
    assert r_batch.json()["duplicates_skipped"] == 1

    # Device alias enforces DEVICE_API_KEY
    dev_payload = _make_reading(
        seq_id=603,
        zone_id="ZONE-MID",
        sensor_id="ESP32-M1",
        timestamp=_iso_step(now, 10),
        source_mode="esp32_hardware",
    )
    r_unauth = client.post("/api/device/readings", json=dev_payload)
    assert r_unauth.status_code == 401

    r_auth = client.post(
        "/api/device/readings",
        json=dev_payload,
        headers={"X-Device-API-Key": "test-secret-esp32-key"},
    )
    assert r_auth.status_code == 201


def test_inspections_and_photo_cap(client: TestClient):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    # Trigger a fault alert first
    r_fault = client.post(
        "/api/readings",
        json=_make_reading(
            seq_id=701,
            zone_id="ZONE-MID",
            sensor_id="INSP-M1",
            timestamp=_iso_step(now, 0),
            temp=None,
            rh=None,
            probe=None,
            gas=None,
            status="offline",
        ),
    )
    alert_id = r_fault.json()["alert_id"]
    assert alert_id is not None

    # Reject > 2 MB photo_data_url
    oversized = "data:image/jpeg;base64," + ("A" * (2 * 1024 * 1024 + 64))
    r_big = client.post(
        "/api/inspections",
        json={
            "alert_id": alert_id,
            "batch_id": "PADDY-2026-01",
            "zone_id": "ZONE-MID",
            "inspector_name": "K. Lakshmi",
            "finding": "Loose sensor plug",
            "action_taken": "Re-seated connector",
            "photo_data_url": oversized,
            "alert_status": "RESOLVED",
        },
    )
    assert r_big.status_code == 422

    # Accept valid photo_data_url & resolve alert
    small_photo = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB"
    r_ok = client.post(
        "/api/inspections",
        json={
            "alert_id": alert_id,
            "batch_id": "PADDY-2026-01",
            "zone_id": "ZONE-MID",
            "inspector_name": "K. Lakshmi",
            "finding": "Loose sensor plug on middle rack",
            "action_taken": "Re-seated connector and verified dry bags",
            "photo_data_url": small_photo,
            "alert_status": "RESOLVED",
        },
    )
    assert r_ok.status_code == 201
    created = r_ok.json()
    assert created["linked_alert_status"] == "RESOLVED"
    assert created["photo_data_url"] == small_photo

    logs = client.get("/api/inspections").json()
    assert len(logs) >= 1
    assert logs[0]["inspection_id"] == created["inspection_id"]

    resolved = client.get("/api/alerts?status=RESOLVED").json()
    assert any(a["alert_id"] == alert_id for a in resolved)


def test_scientific_honesty_claims(client: TestClient):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    r = client.post(
        "/api/readings",
        json=_make_reading(
            seq_id=801,
            zone_id="ZONE-LOWER",
            sensor_id="HON-L1",
            timestamp=_iso_step(now, 0),
            temp=34.0,
            rh=82.0,
            probe=35.5,
            gas=720.0,
        ),
    )
    assert r.status_code == 201
    blobs = [
        json.dumps(client.get("/api/health").json(), ensure_ascii=False),
        json.dumps(client.get("/api/dashboard/overview").json(), ensure_ascii=False),
        json.dumps(r.json(), ensure_ascii=False),
        json.dumps(client.get("/api/alerts").json(), ensure_ascii=False),
        json.dumps(client.get("/api/benchmarks").json(), ensure_ascii=False),
    ]
    combined = "\n".join(blobs).lower()

    assert "does not directly detect mycotoxins or replace lab testing" in combined
    forbidden_claims = (
        "directly detects mycotoxins",
        "mycotoxin detected",
        "aflatoxin confirmed",
        "replaces lab testing",
        "guaranteed mycotoxin-free",
    )
    for phrase in forbidden_claims:
        assert phrase not in combined, f"Forbidden scientific claim found: {phrase}"


def test_cors_private_lan(client: TestClient):
    allowed_origins = [
        "http://localhost:5173",
        "http://127.0.0.1:3000",
        "http://192.168.1.42:5173",
        "http://10.0.0.15:3000",
        "http://172.16.8.20:5173",
    ]
    for origin in allowed_origins:
        res = client.options(
            "/api/health",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
            },
        )
        assert res.status_code == 200
        assert res.headers.get("access-control-allow-origin") == origin

    blocked = client.options(
        "/api/health",
        headers={
            "Origin": "https://untrusted-external.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert blocked.headers.get("access-control-allow-origin") is None


def test_benchmarks_and_scenario_simulator(client: TestClient):
    bench = client.get("/api/benchmarks")
    assert bench.status_code == 200
    bdata = bench.json()
    assert bdata["available"] is True
    assert bdata["source_file"] == "backend/reports/benchmark_metrics.json"
    suite = bdata["metrics"]["heldout_scenario_suite"]
    assert suite["sensor_fault_safety_rate"]["guardian_safe_handling_pct"] == 100.0
    assert suite["detection_lead_time"]["humidity_creep"]["lead_time_hours"] > 0
    assert suite["detection_lead_time"]["hotspot_mid"]["lead_time_hours"] > 0
    assert suite["smart_storage_guardian"]["f1_score"] > suite["fixed_threshold_baseline"]["f1_score"]

    # Trigger short normal scenario and stop cleanly
    start_res = client.post(
        "/api/simulate/scenario",
        json={"scenario": "normal", "speed_sec": 0.05, "steps": 3},
    )
    assert start_res.status_code == 200
    assert start_res.json()["scenario"] == "normal"

    time.sleep(0.25)
    stop_res = client.post("/api/simulate/scenario", json={"scenario": "stop"})
    assert stop_res.status_code == 200
    assert stop_res.json()["running"] is False


def test_websocket_live_stream(client: TestClient):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    with client.websocket_connect("/ws/live") as ws:
        connected = ws.receive_json()
        assert connected["event"] == "connected"
        assert "hardware_twin" in connected["data"]

        ws.send_text("ping")
        pong = ws.receive_json()
        assert pong["event"] == "pong"

        # Post high-risk reading while WS client is connected
        post_res = client.post(
            "/api/readings",
            json=_make_reading(
                seq_id=901,
                zone_id="ZONE-LOWER",
                sensor_id="WS-L1",
                timestamp=_iso_step(now, 0),
                temp=33.8,
                rh=83.0,
                probe=35.0,
                gas=760.0,
            ),
        )
        assert post_res.status_code == 201

        msg1 = ws.receive_json()
        assert msg1["event"] == "reading_ingested"
        assert msg1["data"]["reading"]["sensor_id"] == "WS-L1"
        assert msg1["data"]["risk"]["risk_level"] == "HIGH"
        assert "hardware_twin" in msg1["data"]
        assert "live_race" in msg1["data"]

        msg2 = ws.receive_json()
        assert msg2["event"] == "alert_created"
        assert msg2["data"]["risk_level"] == "HIGH"
        assert any("\u0c00" <= ch <= "\u0c7f" for ch in msg2["data"]["alert_telugu"])
