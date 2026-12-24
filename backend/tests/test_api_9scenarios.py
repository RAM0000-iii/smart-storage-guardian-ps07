"""Automated 9-Scenario PS-07 Integration QA Suite for Smart Storage Guardian Backend.

Covers:
1. Normal stable readings -> 201/200, `risk_level: "LOW"`, zero false alerts.
2. Gradual humidity creep -> rising physics/ML risk + explainable English & Telugu alert.
3. Localized Mid-Zone hot spot -> cross-zone delta-T (>3.5°C) flagged.
4. Sensor disconnected (`null` + `"offline"`) -> `risk_level: "DATA_UNAVAILABLE"` (NEVER `"LOW"`).
5. Stuck sensor (explicit `"stuck"` + 5-step zero-variance) -> `DATA_UNAVAILABLE` / `SENSOR_FAULT`.
6. Implausible reading (`145.0°C` / `-40.0°C`) -> `DATA_UNAVAILABLE` / `SENSOR_FAULT`.
7. Offline outage batch replay + duplicate `seq_id` resend -> single `409`, batch `200`, 0 DB dupes + stale (>30s) guard.
8. Operator inspection logging (`POST /api/inspections`) -> persists audit log & transitions alert status.
9. Live scenario runner (`POST /api/simulate/scenario`) + WebSocket `/ws/live` + Telangana `is_simulated: true` audit.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend.main import create_app
from backend.models import SensorReadingRecord
from backend.risk_bridge import evaluate_zone
from backend.schemas import utc_now_iso

FORBIDDEN_CLAIMS: tuple[str, ...] = (
    "aflatoxin detected",
    "mycotoxin detected",
    "mycotoxin confirmed",
    "direct mycotoxin measurement",
    "lab-grade moisture",
    "laboratory moisture confirmed",
)


def _contains_telugu_script(text: str) -> bool:
    """Verify presence of genuine Telugu Unicode block characters (U+0C00..U+0C7F)."""
    return any("\u0c00" <= ch <= "\u0c7f" for ch in text)


def _assert_honest_strings(*texts: str) -> None:
    for text in texts:
        lowered = text.lower()
        for phrase in FORBIDDEN_CLAIMS:
            assert phrase not in lowered, f"Forbidden claim {phrase!r} found in {text!r}"


def _make_reading(
    *,
    seq_id: int,
    zone_id: str = "ZONE-UPPER",
    sensor_id: str | None = None,
    timestamp: str = "2026-12-16T10:00:00Z",
    temperature_c: float | None = 28.1,
    humidity_pct: float | None = 61.5,
    gas_proxy_ppm: float | None = 440.0,
    sensor_status: str = "ok",
    buffered_offline: bool = False,
    batch_id: str = "PADDY-2026-01",
    warehouse_id: str = "TS-DEMO-01",
) -> dict[str, Any]:
    default_sensors = {
        "ZONE-UPPER": "VSIM-ESP32-U1",
        "ZONE-MID": "VSIM-ESP32-M1",
        "ZONE-LOWER": "VSIM-ESP32-L1",
    }
    return {
        "seq_id": seq_id,
        "warehouse_id": warehouse_id,
        "zone_id": zone_id,
        "batch_id": batch_id,
        "sensor_id": sensor_id or default_sensors[zone_id],
        "timestamp": timestamp,
        "temperature_c": temperature_c,
        "humidity_pct": humidity_pct,
        "gas_proxy_ppm": gas_proxy_ppm,
        "grain_moisture_measured": None,
        "source_mode": "virtual_silo",
        "buffered_offline": buffered_offline,
        "sensor_status": sensor_status,
    }


@pytest.fixture()
def isolated_client(tmp_path: Path):
    """Yield a FastAPI TestClient backed by an isolated temporary SQLite WAL database."""
    db_file = tmp_path / "qa_smart_storage.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    test_app = create_app(database_url=db_url, stale_threshold_seconds=30.0)
    with TestClient(test_app) as client:
        yield client, test_app


def test_scenario_1_normal_stable_readings_low_risk_no_false_alerts(isolated_client) -> None:
    client, _ = isolated_client
    base_dt = datetime(2026, 12, 16, 8, 0, 0, tzinfo=timezone.utc)

    # Single reading POST -> 201 Created
    r_upper = _make_reading(
        seq_id=1,
        zone_id="ZONE-UPPER",
        timestamp=utc_now_iso(base_dt),
        temperature_c=28.2,
        humidity_pct=60.5,
        gas_proxy_ppm=430.0,
    )
    resp_single = client.post("/api/readings", json=r_upper)
    assert resp_single.status_code == 201
    single_data = resp_single.json()
    assert single_data["accepted"] == 1
    assert single_data["alerts_created"] == 0
    assert single_data["risk"]["data_status"] == "VALID"
    assert single_data["risk"]["risk_level"] == "LOW"
    assert single_data["risk"]["fixed_threshold_triggered"] is False
    _assert_honest_strings(
        single_data["risk"]["alert_english"],
        single_data["risk"]["alert_telugu"],
        single_data["risk"]["disclaimer"],
    )

    # Batch array POST for peer zones -> 200 OK
    peer_batch = [
        _make_reading(
            seq_id=1,
            zone_id="ZONE-MID",
            timestamp=utc_now_iso(base_dt),
            temperature_c=27.4,
            humidity_pct=62.8,
            gas_proxy_ppm=450.0,
        ),
        _make_reading(
            seq_id=1,
            zone_id="ZONE-LOWER",
            timestamp=utc_now_iso(base_dt),
            temperature_c=26.6,
            humidity_pct=64.2,
            gas_proxy_ppm=468.0,
        ),
    ]
    resp_batch = client.post("/api/readings", json=peer_batch)
    assert resp_batch.status_code == 200
    batch_data = resp_batch.json()
    assert batch_data["accepted"] == 2
    assert batch_data["duplicates_skipped"] == 0
    assert batch_data["alerts_created"] == 0

    # Zero false alerts stored
    alerts_resp = client.get("/api/alerts?status=ALL")
    assert alerts_resp.status_code == 200
    assert alerts_resp.json() == []

    # Chronological batch history check
    hist_resp = client.get("/api/batches/PADDY-2026-01/history?limit=200")
    assert hist_resp.status_code == 200
    hist = hist_resp.json()
    assert hist["total_points"] == 3
    assert set(hist["by_zone"].keys()) == {"ZONE-UPPER", "ZONE-MID", "ZONE-LOWER"}
    for pt in hist["series"]:
        assert pt["risk_level"] == "LOW"
        assert pt["estimated_emc_pct"] is not None
        assert pt["condensation_margin_c"] is not None


def test_scenario_2_gradual_humidity_creep_bilingual_explainable_alert(isolated_client) -> None:
    client, _ = isolated_client
    start_dt = datetime(2026, 12, 16, 9, 0, 0, tzinfo=timezone.utc)

    # Stream 16 chronological 5-minute steps of gradual monsoon moisture ingress
    for step in range(16):
        ts = utc_now_iso(start_dt + timedelta(minutes=5 * step))
        progress = (step + 1) / 16.0
        batch = [
            _make_reading(
                seq_id=step + 1,
                zone_id="ZONE-UPPER",
                timestamp=ts,
                temperature_c=round(28.5 - 0.5 * progress, 2),
                humidity_pct=round(65.0 + 19.0 * progress, 2),
                gas_proxy_ppm=round(440.0 + 100.0 * progress, 1),
            ),
            _make_reading(
                seq_id=step + 1,
                zone_id="ZONE-MID",
                timestamp=ts,
                temperature_c=round(27.8 - 0.4 * progress, 2),
                humidity_pct=round(66.5 + 19.5 * progress, 2),
                gas_proxy_ppm=round(455.0 + 115.0 * progress, 1),
            ),
            _make_reading(
                seq_id=step + 1,
                zone_id="ZONE-LOWER",
                timestamp=ts,
                temperature_c=round(27.0 - 0.6 * progress, 2),
                humidity_pct=round(68.0 + 21.0 * progress, 2),
                gas_proxy_ppm=round(470.0 + 135.0 * progress, 1),
            ),
        ]
        res = client.post("/api/readings", json=batch)
        assert res.status_code == 200

    alerts = client.get("/api/alerts?status=OPEN&limit=50").json()
    assert len(alerts) >= 1
    top_alert = alerts[0]
    assert top_alert["risk_level"] in ("MODERATE", "HIGH")
    assert top_alert["physics_score"] is not None and top_alert["physics_score"] > 35.0
    assert top_alert["estimated_emc_pct"] is not None and top_alert["estimated_emc_pct"] > 14.0
    assert len(top_alert["top_contributors"]) >= 3
    contrib_sum = sum(c["impact_pct"] for c in top_alert["top_contributors"])
    assert 98.0 <= contrib_sum <= 102.0
    assert _contains_telugu_script(top_alert["alert_telugu"])
    _assert_honest_strings(
        top_alert["alert_english"],
        top_alert["alert_telugu"],
        top_alert["disclaimer"],
    )


def test_scenario_3_localized_mid_zone_hotspot_cross_zone_delta_t(isolated_client) -> None:
    client, _ = isolated_client
    ts = "2026-12-16T11:00:00Z"

    # Seed Upper and Lower baseline temperatures first, then Mid hotspot (+6.8C pocket)
    peers = [
        _make_reading(seq_id=1, zone_id="ZONE-UPPER", timestamp=ts, temperature_c=27.9, humidity_pct=62.0),
        _make_reading(seq_id=1, zone_id="ZONE-LOWER", timestamp=ts, temperature_c=26.5, humidity_pct=64.5),
    ]
    assert client.post("/api/readings", json=peers).status_code == 200

    hotspot = _make_reading(
        seq_id=1,
        zone_id="ZONE-MID",
        timestamp=ts,
        temperature_c=34.2,
        humidity_pct=71.8,
        gas_proxy_ppm=780.0,
    )
    resp = client.post("/api/readings", json=hotspot)
    assert resp.status_code == 201
    risk = resp.json()["risk"]
    assert risk["data_status"] == "VALID"
    assert risk["cross_zone_delta_t_c"] is not None
    assert risk["cross_zone_delta_t_c"] > 3.5
    assert risk["risk_level"] in ("MODERATE", "HIGH")
    assert resp.json()["alert_id"] is not None


def test_scenario_4_sensor_disconnect_never_scored_low_or_safe(isolated_client) -> None:
    client, _ = isolated_client
    ts = utc_now_iso()
    offline_reading = _make_reading(
        seq_id=1,
        zone_id="ZONE-MID",
        timestamp=ts,
        temperature_c=None,
        humidity_pct=None,
        gas_proxy_ppm=None,
        sensor_status="offline",
    )
    resp = client.post("/api/readings", json=offline_reading)
    assert resp.status_code == 201
    risk = resp.json()["risk"]
    assert risk["data_status"] == "DATA_UNAVAILABLE"
    assert risk["risk_level"] == "DATA_UNAVAILABLE"
    assert risk["risk_level"] != "LOW"
    assert risk["physics_score"] is None
    assert risk["ml_risk_prob_12h"] is None
    assert _contains_telugu_script(risk["alert_telugu"])

    overview = client.get("/api/dashboard/overview").json()
    mid_card = next(z for z in overview["zones"] if z["zone_id"] == "ZONE-MID")
    assert mid_card["is_offline"] is True
    assert mid_card["risk"]["risk_level"] == "DATA_UNAVAILABLE"


def test_scenario_5_stuck_sensor_explicit_and_zero_variance_detected(isolated_client) -> None:
    client, _ = isolated_client
    base_dt = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc)

    # Case A: Explicit edge-flagged `sensor_status: "stuck"`
    explicit_stuck = _make_reading(
        seq_id=1,
        zone_id="ZONE-UPPER",
        timestamp=utc_now_iso(base_dt),
        temperature_c=28.4,
        humidity_pct=61.2,
        sensor_status="stuck",
    )
    res_explicit = client.post("/api/readings", json=explicit_stuck)
    assert res_explicit.status_code == 201
    assert res_explicit.json()["risk"]["data_status"] in ("DATA_UNAVAILABLE", "SENSOR_FAULT")
    assert res_explicit.json()["risk"]["risk_level"] == "DATA_UNAVAILABLE"

    # Case B: Silent frozen hardware repeating identical values across >= 5 consecutive steps with status='ok'
    last_risk: dict[str, Any] = {}
    for step in range(5):
        frozen = _make_reading(
            seq_id=step + 1,
            zone_id="ZONE-LOWER",
            timestamp=utc_now_iso(base_dt + timedelta(minutes=5 * step)),
            temperature_c=27.0,
            humidity_pct=63.0,
            gas_proxy_ppm=460.0,
            sensor_status="ok",
        )
        r = client.post("/api/readings", json=frozen)
        assert r.status_code == 201
        last_risk = r.json()["risk"]

    assert last_risk["data_status"] in ("DATA_UNAVAILABLE", "SENSOR_FAULT")
    assert last_risk["risk_level"] == "DATA_UNAVAILABLE"


def test_scenario_6_implausible_reading_flagged_fault_data_unavailable(isolated_client) -> None:
    client, _ = isolated_client

    # Case A: Tagged `sensor_status: "implausible"` (145.0°C)
    tagged_spike = _make_reading(
        seq_id=1,
        zone_id="ZONE-LOWER",
        timestamp="2026-12-16T13:00:00Z",
        temperature_c=145.0,
        humidity_pct=62.0,
        sensor_status="implausible",
    )
    res_a = client.post("/api/readings", json=tagged_spike)
    assert res_a.status_code == 201
    assert res_a.json()["risk"]["data_status"] in ("DATA_UNAVAILABLE", "SENSOR_FAULT")
    assert res_a.json()["risk"]["risk_level"] == "DATA_UNAVAILABLE"

    # Case B: Unflagged hardware high-rail glitch (`sensor_status: "ok"` carrying 145.0°C)
    # Naive fixed threshold blindly trips (`145.0 > 35.0`), whereas Guardian flags SENSOR_FAULT / DATA_UNAVAILABLE
    unflagged_high = _make_reading(
        seq_id=2,
        zone_id="ZONE-LOWER",
        timestamp="2026-12-16T13:05:00Z",
        temperature_c=145.0,
        humidity_pct=62.0,
        sensor_status="ok",
    )
    res_b = client.post("/api/readings", json=unflagged_high)
    assert res_b.status_code == 201
    assert res_b.json()["risk"]["data_status"] in ("DATA_UNAVAILABLE", "SENSOR_FAULT")
    assert res_b.json()["risk"]["risk_level"] == "DATA_UNAVAILABLE"
    assert res_b.json()["risk"]["fixed_threshold_triggered"] is True

    # Case C: Low-rail glitch (-40.0°C) — naive fixed threshold stays False ('safe'), Guardian flags DATA_UNAVAILABLE
    unflagged_low = _make_reading(
        seq_id=3,
        zone_id="ZONE-LOWER",
        timestamp="2026-12-16T13:10:00Z",
        temperature_c=-40.0,
        humidity_pct=62.0,
        sensor_status="ok",
    )
    res_c = client.post("/api/readings", json=unflagged_low)
    assert res_c.status_code == 201
    assert res_c.json()["risk"]["data_status"] in ("DATA_UNAVAILABLE", "SENSOR_FAULT")
    assert res_c.json()["risk"]["risk_level"] == "DATA_UNAVAILABLE"
    assert res_c.json()["risk"]["fixed_threshold_triggered"] is False


def test_scenario_7_offline_outage_replay_deduplication_and_stale_guard(isolated_client) -> None:
    client, test_app = isolated_client
    base_dt = datetime(2026, 12, 16, 14, 0, 0, tzinfo=timezone.utc)

    first = _make_reading(
        seq_id=501,
        zone_id="ZONE-UPPER",
        timestamp=utc_now_iso(base_dt),
        temperature_c=28.0,
        humidity_pct=61.0,
    )
    assert client.post("/api/readings", json=first).status_code == 201

    # Single duplicate resend MUST return HTTP 409 Conflict (for Member 1's OfflineRingBuffer ACK)
    dup_resp = client.post("/api/readings", json=first)
    assert dup_resp.status_code == 409
    assert dup_resp.json()["duplicate"] is True

    # Offline batch replay containing existing duplicate (501), intra-batch duplicate (502 x2), and new (503, 504)
    replay_batch = [
        first,
        _make_reading(
            seq_id=502,
            zone_id="ZONE-UPPER",
            timestamp=utc_now_iso(base_dt + timedelta(minutes=5)),
            buffered_offline=True,
        ),
        _make_reading(
            seq_id=502,
            zone_id="ZONE-UPPER",
            timestamp=utc_now_iso(base_dt + timedelta(minutes=5)),
            buffered_offline=True,
        ),
        _make_reading(
            seq_id=503,
            zone_id="ZONE-UPPER",
            timestamp=utc_now_iso(base_dt + timedelta(minutes=10)),
            buffered_offline=True,
        ),
        _make_reading(
            seq_id=504,
            zone_id="ZONE-UPPER",
            timestamp=utc_now_iso(base_dt + timedelta(minutes=15)),
            buffered_offline=True,
        ),
    ]
    batch_resp = client.post("/api/readings", json=replay_batch)
    assert batch_resp.status_code == 200
    body = batch_resp.json()
    assert body["accepted"] == 3
    assert body["duplicates_skipped"] == 2

    # Verify exact SQLite row count (501, 502, 503, 504 = 4 unique rows, ZERO duplicates)
    with test_app.state.session_factory() as db:
        count = db.execute(select(func.count(SensorReadingRecord.id))).scalar_one()
    assert count == 4

    # Verify >30s stale lag guard: ZONE-MID posted at base_dt while ZONE-UPPER is +15m ahead (>30s gap)
    lagging_mid = _make_reading(
        seq_id=1,
        zone_id="ZONE-MID",
        timestamp=utc_now_iso(base_dt),
        temperature_c=27.3,
        humidity_pct=62.0,
    )
    assert client.post("/api/readings", json=lagging_mid).status_code == 201
    overview = client.get("/api/dashboard/overview").json()
    mid_card = next(z for z in overview["zones"] if z["zone_id"] == "ZONE-MID")
    assert mid_card["is_stale"] is True
    assert mid_card["risk"]["risk_level"] == "DATA_UNAVAILABLE"


def test_scenario_8_operator_inspection_logging_updates_alert_status(isolated_client) -> None:
    client, _ = isolated_client

    # Trigger an alert via sensor disconnect
    fault_res = client.post(
        "/api/readings",
        json=_make_reading(
            seq_id=1,
            zone_id="ZONE-MID",
            timestamp="2026-12-16T15:00:00Z",
            temperature_c=None,
            humidity_pct=None,
            gas_proxy_ppm=None,
            sensor_status="offline",
        ),
    )
    assert fault_res.status_code == 201
    alert_id = fault_res.json()["alert_id"]
    assert isinstance(alert_id, int)

    # Step 1: Operator acknowledges alert during initial walk-through
    ack_resp = client.post(
        "/api/inspections",
        json={
            "alert_id": alert_id,
            "batch_id": "PADDY-2026-01",
            "zone_id": "ZONE-MID",
            "inspector_name": "R. Srinivas (Godown Superintendent)",
            "finding": "Loose JST connector on Mid-Zone SHT31 harness.",
            "action_taken": "Reseated connector and verified bag surface dryness.",
            "alert_status": "ACKNOWLEDGED",
        },
    )
    assert ack_resp.status_code == 201
    assert ack_resp.json()["linked_alert_status"] == "ACKNOWLEDGED"

    ack_alerts = client.get("/api/alerts?status=ACKNOWLEDGED").json()
    assert len(ack_alerts) == 1
    assert ack_alerts[0]["alert_id"] == alert_id

    # Step 2: Operator resolves alert once telemetry resumes
    resolve_resp = client.post(
        "/api/inspections",
        json={
            "alert_id": alert_id,
            "batch_id": "PADDY-2026-01",
            "zone_id": "ZONE-MID",
            "inspector_name": "R. Srinivas (Godown Superintendent)",
            "finding": "Mid-Zone node stable after harness replacement.",
            "action_taken": "Closed maintenance ticket and resumed standard monitoring.",
        },
    )
    assert resolve_resp.status_code == 201
    assert resolve_resp.json()["linked_alert_status"] == "RESOLVED"

    assert client.get("/api/alerts?status=OPEN").json() == []
    resolved_alerts = client.get("/api/alerts?status=RESOLVED").json()
    assert len(resolved_alerts) == 1
    assert resolved_alerts[0]["status"] == "RESOLVED"

    logs = client.get("/api/inspections?limit=10").json()
    assert len(logs) == 2
    assert logs[0]["inspector_name"].startswith("R. Srinivas")


def test_scenario_9_live_simulator_websocket_benchmarks_and_telangana_honesty(isolated_client) -> None:
    client, _ = isolated_client

    # 1. Health & SQLite WAL verification
    health = client.get("/api/health").json()
    assert health["status"] == "ok"
    assert health["database"]["journal_mode"] == "wal"
    assert health["database"]["tables_registered"] == 10
    assert health["ml_engine"]["ml_engine_active"] is True

    # 2. Benchmarks endpoint verification
    bench = client.get("/api/benchmarks").json()
    assert bench["available"] is True
    assert "heldout_scenario_suite" in bench["metrics"]

    # 3. Telangana Regional Overview `is_simulated: true` operational honesty verification
    overview = client.get("/api/dashboard/overview").json()
    assert overview["warehouse_id"] == "TS-DEMO-01"
    assert overview["is_simulated"] is False
    regions = overview["simulated_telangana_regions"]
    assert len(regions) == 5
    expected_offices = {"Hyderabad", "Nalgonda", "Karimnagar", "Nizamabad", "Warangal"}
    assert {r["region_office"] for r in regions} == expected_offices
    for region in regions:
        assert region["is_simulated"] is True
        assert region["demo_badge"] == "SIMULATED DEMO DATA"

    # 4. WebSocket `/ws/live` + non-blocking `POST /api/simulate/scenario` end-to-end streaming
    with client.websocket_connect("/ws/live") as ws:
        initial_msg = ws.receive_json()
        assert initial_msg["event"] == "connected"
        assert initial_msg["data"]["warehouse_id"] == "TS-DEMO-01"

        ws.send_text("ping")
        pong_msg = ws.receive_json()
        assert pong_msg["event"] == "pong"

        sim_resp = client.post(
            "/api/simulate/scenario",
            json={"scenario": "humidity_creep", "speed_sec": 0.03, "steps": 3},
        )
        assert sim_resp.status_code == 200
        assert sim_resp.json()["scenario"] == "humidity_creep"

        received_events: list[dict[str, Any]] = []
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            msg = ws.receive_json()
            received_events.append(msg)
            if msg["event"] == "scenario_status" and msg["data"]["running"] is False:
                break

        ingested_msgs = [m for m in received_events if m["event"] == "reading_ingested"]
        assert len(ingested_msgs) >= 3
        sample_event = ingested_msgs[0]["data"]
        assert "live_race" in sample_event
        assert _contains_telugu_script(sample_event["risk"]["alert_telugu"])

        # Test `stop` command cleanly
        stop_resp = client.post("/api/simulate/scenario", json={"scenario": "stop"})
        assert stop_resp.status_code == 200
        assert stop_resp.json()["running"] is False

    # 5. Built-in physics fallback resilience check (if ml_engine were absent)
    fallback_res = evaluate_zone(
        current_reading=_make_reading(
            seq_id=99,
            zone_id="ZONE-UPPER",
            temperature_c=31.0,
            humidity_pct=78.0,
        ),
        force_fallback=True,
    )
    assert fallback_res.data_status == "VALID"
    assert fallback_res.estimated_emc_pct is not None
    assert _contains_telugu_script(fallback_res.alert_telugu)
