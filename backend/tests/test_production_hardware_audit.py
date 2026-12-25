"""Regression tests reproducing all 5 production hardware & dashboard bug areas."""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import event

from backend.main import create_app
from backend.schemas import utc_now_iso


def _hw_frame(
    *,
    seq_id: int,
    zone_id: str,
    timestamp: str,
    temp: float | None,
    rh: float | None,
    probe: float | None = None,
    gas: float | None = 450.0,
    source_mode: str = "esp32_hardware",
    status: str = "ok",
) -> dict:
    suffix = {"ZONE-UPPER": "U1", "ZONE-MID": "M1", "ZONE-LOWER": "L1"}[zone_id]
    prefix = "ESP32-HW" if source_mode == "esp32_hardware" else "VSIM-ESP32"
    return {
        "seq_id": seq_id,
        "warehouse_id": "TS-DEMO-01",
        "zone_id": zone_id,
        "batch_id": "PADDY-2026-01",
        "sensor_id": f"{prefix}-{suffix}",
        "timestamp": timestamp,
        "temperature_c": temp,
        "humidity_pct": rh,
        "grain_probe_temp_c": probe,
        "gas_proxy_ppm": gas,
        "grain_moisture_measured": None,
        "source_mode": source_mode,
        "buffered_offline": False,
        "sensor_status": status,
    }


def test_bug1_health_idle_and_hardware_lease_suppresses_virtual_overwrites(tmp_path: Path) -> None:
    db_file = tmp_path / "bug1.db"
    app = create_app(database_url=f"sqlite:///{db_file.as_posix()}", stale_threshold_seconds=30.0)
    with TestClient(app) as client:
        # 1. Idle /api/health must NOT claim edge_sim_active=True when scenario is not running
        h_idle = client.get("/api/health").json()
        assert h_idle["active_scenario"]["running"] is False
        assert h_idle["edge_simulator"]["edge_sim_active"] is False

        # 2. Start a background scenario, then post live esp32_hardware batch -> auto-pauses simulator
        sim_start = client.post(
            "/api/simulate/scenario",
            json={"scenario": "normal", "speed_sec": 0.25, "steps": 20},
        )
        assert sim_start.status_code == 200

        now = datetime.now(timezone.utc).replace(microsecond=0)
        ts = utc_now_iso(now)
        hw_batch = [
            _hw_frame(seq_id=1, zone_id="ZONE-UPPER", timestamp=ts, temp=53.5, rh=78.0, probe=53.9, gas=520.0),
            _hw_frame(seq_id=1, zone_id="ZONE-MID", timestamp=ts, temp=39.4, rh=53.0, probe=41.0, gas=453.0),
            _hw_frame(seq_id=1, zone_id="ZONE-LOWER", timestamp=ts, temp=27.8, rh=63.0, probe=28.2, gas=480.0),
        ]
        res_hw = client.post("/api/readings", json=hw_batch)
        assert res_hw.status_code == 200
        assert res_hw.json()["accepted"] == 3

        h_after = client.get("/api/health").json()
        assert h_after["active_scenario"]["running"] is False
        assert h_after["edge_simulator"]["edge_sim_active"] is False
        assert h_after["edge_simulator"]["hardware_lease_active"] is True

        # 3. Synthetic virtual_silo POST arriving during active hardware lease must NOT overwrite hardware state
        ts_sim = utc_now_iso(now + timedelta(seconds=10))
        sim_batch = [
            _hw_frame(
                seq_id=99,
                zone_id="ZONE-UPPER",
                timestamp=ts_sim,
                temp=25.9,
                rh=64.9,
                probe=26.3,
                gas=430.0,
                source_mode="virtual_silo",
            ),
            _hw_frame(
                seq_id=99,
                zone_id="ZONE-MID",
                timestamp=ts_sim,
                temp=27.0,
                rh=64.1,
                probe=27.4,
                gas=453.0,
                source_mode="virtual_silo",
            ),
            _hw_frame(
                seq_id=99,
                zone_id="ZONE-LOWER",
                timestamp=ts_sim,
                temp=25.5,
                rh=66.7,
                probe=25.9,
                gas=480.0,
                source_mode="virtual_silo",
            ),
        ]
        client.post("/api/readings", json=sim_batch)

        ov = client.get("/api/dashboard/overview").json()
        by_zone = {z["zone_id"]: z for z in ov["zones"]}
        assert by_zone["ZONE-UPPER"]["latest_reading"]["temperature_c"] == 53.5
        assert by_zone["ZONE-UPPER"]["latest_reading"]["source_mode"] == "esp32_hardware"
        assert by_zone["ZONE-MID"]["latest_reading"]["temperature_c"] == 39.4
        assert by_zone["ZONE-LOWER"]["latest_reading"]["temperature_c"] == 27.8


def test_bug2_drifted_ntp_timestamp_never_hidden_or_marked_stale(tmp_path: Path) -> None:
    db_file = tmp_path / "bug2.db"
    app = create_app(database_url=f"sqlite:///{db_file.as_posix()}", stale_threshold_seconds=30.0)
    with TestClient(app) as client:
        now = datetime.now(timezone.utc).replace(microsecond=0)

        # Pre-existing virtual_silo row with a timestamp 45 minutes in the future
        future_ts = utc_now_iso(now + timedelta(minutes=45))
        client.post(
            "/api/readings",
            json=[
                _hw_frame(seq_id=1, zone_id="ZONE-UPPER", timestamp=future_ts, temp=25.9, rh=64.9, source_mode="virtual_silo"),
                _hw_frame(seq_id=1, zone_id="ZONE-MID", timestamp=future_ts, temp=27.0, rh=64.1, source_mode="virtual_silo"),
                _hw_frame(seq_id=1, zone_id="ZONE-LOWER", timestamp=future_ts, temp=25.5, rh=66.7, source_mode="virtual_silo"),
            ],
        )

        # Wokwi ESP32 sends live batch whose device NTP clock is 12 minutes BEHIND server UTC
        drifted_ts = utc_now_iso(now - timedelta(minutes=12))
        hw_res = client.post(
            "/api/readings",
            json=[
                _hw_frame(seq_id=10, zone_id="ZONE-UPPER", timestamp=drifted_ts, temp=31.2, rh=68.0, probe=31.6),
                _hw_frame(seq_id=10, zone_id="ZONE-MID", timestamp=drifted_ts, temp=33.5, rh=70.0, probe=34.1),
                _hw_frame(seq_id=10, zone_id="ZONE-LOWER", timestamp=drifted_ts, temp=28.4, rh=63.5, probe=28.8),
            ],
        )
        assert hw_res.status_code == 200

        # Simulate process cache loss of in-memory last_ingested_wallclock (must rely on persisted received_at!)
        app.state.last_ingested_wallclock.clear()

        ov = client.get("/api/dashboard/overview").json()
        by_zone = {z["zone_id"]: z for z in ov["zones"]}
        for zid, expected_t in (("ZONE-UPPER", 31.2), ("ZONE-MID", 33.5), ("ZONE-LOWER", 28.4)):
            card = by_zone[zid]
            assert card["latest_reading"]["source_mode"] == "esp32_hardware"
            assert card["latest_reading"]["temperature_c"] == expected_t
            assert card["is_stale"] is False
            assert card["is_offline"] is False
            assert card["risk"]["risk_level"] != "DATA_UNAVAILABLE"


def test_bug3_fault_isolation_untouched_sliders_air_bounds_and_fast_recovery(tmp_path: Path) -> None:
    db_file = tmp_path / "bug3.db"
    app = create_app(database_url=f"sqlite:///{db_file.as_posix()}", stale_threshold_seconds=60.0)
    with TestClient(app) as client:
        base = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=2)

        # 1. 10 cycles (50s) with untouched Wokwi sliders on UPPER and LOWER must NOT flatline
        for step in range(10):
            ts = utc_now_iso(base + timedelta(seconds=step * 5))
            res = client.post(
                "/api/readings",
                json=[
                    _hw_frame(seq_id=step + 1, zone_id="ZONE-UPPER", timestamp=ts, temp=28.5, rh=62.0, probe=28.9),
                    _hw_frame(seq_id=step + 1, zone_id="ZONE-MID", timestamp=ts, temp=29.0 + (step % 3) * 0.2, rh=64.0, probe=29.5),
                    _hw_frame(seq_id=step + 1, zone_id="ZONE-LOWER", timestamp=ts, temp=27.8, rh=63.0, probe=28.2),
                ],
            )
            assert res.status_code == 200
            for item in res.json()["results"]:
                assert item["risk"]["data_status"] == "VALID", f"False fault on {item['reading']['zone_id']} at step {step}: {item['risk']['fault_reason']}"
                assert item["risk"]["risk_level"] != "DATA_UNAVAILABLE"

        # 2. Large valid Wokwi slider drag on UPPER to 53.5°C (>=45°C) must score CRITICAL (not single-step jump fault!)
        ts_high = utc_now_iso(base + timedelta(seconds=55))
        res_high = client.post(
            "/api/readings",
            json=[
                _hw_frame(seq_id=11, zone_id="ZONE-UPPER", timestamp=ts_high, temp=53.5, rh=78.0, probe=54.0),
                _hw_frame(seq_id=11, zone_id="ZONE-MID", timestamp=ts_high, temp=29.4, rh=64.0, probe=29.8),
                _hw_frame(seq_id=11, zone_id="ZONE-LOWER", timestamp=ts_high, temp=27.8, rh=63.0, probe=28.2),
            ],
        )
        assert res_high.status_code == 200
        high_map = {r["reading"]["zone_id"]: r["risk"] for r in res_high.json()["results"]}
        assert high_map["ZONE-UPPER"]["risk_level"] == "CRITICAL"
        assert high_map["ZONE-UPPER"]["physics_score"] >= 88.0
        assert high_map["ZONE-MID"]["risk_level"] == "LOW"
        assert high_map["ZONE-LOWER"]["risk_level"] == "LOW"

        # 3. Sending 80.0°C (or 71.5°C accidental °F) on ZONE-UPPER faults ONLY ZONE-UPPER; MID & LOWER stay live
        ts_fault = utc_now_iso(base + timedelta(seconds=60))
        res_fault = client.post(
            "/api/readings",
            json=[
                _hw_frame(seq_id=12, zone_id="ZONE-UPPER", timestamp=ts_fault, temp=80.0, rh=62.0, probe=28.9),
                _hw_frame(seq_id=12, zone_id="ZONE-MID", timestamp=ts_fault, temp=29.4, rh=64.0, probe=29.8),
                _hw_frame(seq_id=12, zone_id="ZONE-LOWER", timestamp=ts_fault, temp=27.8, rh=63.0, probe=28.2),
            ],
        )
        assert res_fault.status_code == 200
        fault_map = {r["reading"]["zone_id"]: r["risk"] for r in res_fault.json()["results"]}
        assert fault_map["ZONE-UPPER"]["risk_level"] == "DATA_UNAVAILABLE"
        assert fault_map["ZONE-UPPER"]["hardware_twin"]["led_u"] == "AMBER_FAULT"
        assert fault_map["ZONE-MID"]["risk_level"] == "LOW"
        assert fault_map["ZONE-MID"]["hardware_twin"]["led_m"] == "GREEN"
        assert fault_map["ZONE-LOWER"]["risk_level"] == "LOW"
        assert fault_map["ZONE-LOWER"]["hardware_twin"]["led_l"] == "GREEN"

        # 4. Sending 28.5°C on ZONE-UPPER clears Fault Guard IMMEDIATELY (even after prior 53.5°C -> 80.0°C)
        ts_rec = utc_now_iso(base + timedelta(seconds=65))
        res_rec = client.post(
            "/api/readings",
            json=[
                _hw_frame(seq_id=13, zone_id="ZONE-UPPER", timestamp=ts_rec, temp=28.5, rh=62.0, probe=28.9),
                _hw_frame(seq_id=13, zone_id="ZONE-MID", timestamp=ts_rec, temp=29.4, rh=64.0, probe=29.8),
                _hw_frame(seq_id=13, zone_id="ZONE-LOWER", timestamp=ts_rec, temp=27.8, rh=63.0, probe=28.2),
            ],
        )
        assert res_rec.status_code == 200
        rec_map = {r["reading"]["zone_id"]: r["risk"] for r in res_rec.json()["results"]}
        assert rec_map["ZONE-UPPER"]["data_status"] == "VALID"
        assert rec_map["ZONE-UPPER"]["risk_level"] == "LOW"
        assert rec_map["ZONE-UPPER"]["hardware_twin"]["led_u"] == "GREEN"

        # 5. Accidental Fahrenheit air temp (71.5°C > 60°C) or DS18B20 -127.0°C probe triggers Fault Guard isolated to that zone
        ts_f_probe = utc_now_iso(base + timedelta(seconds=70))
        res_probe = client.post(
            "/api/readings",
            json=[
                _hw_frame(seq_id=14, zone_id="ZONE-UPPER", timestamp=ts_f_probe, temp=71.5, rh=62.0, probe=28.9),
                _hw_frame(seq_id=14, zone_id="ZONE-MID", timestamp=ts_f_probe, temp=29.4, rh=64.0, probe=-127.0),
                _hw_frame(seq_id=14, zone_id="ZONE-LOWER", timestamp=ts_f_probe, temp=27.8, rh=63.0, probe=28.2),
            ],
        )
        assert res_probe.status_code == 200
        probe_map = {r["reading"]["zone_id"]: r["risk"] for r in res_probe.json()["results"]}
        assert probe_map["ZONE-UPPER"]["risk_level"] == "DATA_UNAVAILABLE"
        assert probe_map["ZONE-MID"]["risk_level"] == "DATA_UNAVAILABLE"
        assert probe_map["ZONE-LOWER"]["risk_level"] == "LOW"


def test_bug4_batch_ingest_minimizes_db_roundtrips_and_latency(tmp_path: Path) -> None:
    db_file = tmp_path / "bug4.db"
    app = create_app(database_url=f"sqlite:///{db_file.as_posix()}", stale_threshold_seconds=60.0)
    with TestClient(app) as client:
        base = datetime.now(timezone.utc).replace(microsecond=0)
        # Warm cache with 1 initial batch
        ts0 = utc_now_iso(base)
        client.post(
            "/api/readings",
            json=[
                _hw_frame(seq_id=1, zone_id="ZONE-UPPER", timestamp=ts0, temp=28.5, rh=62.0, probe=28.9),
                _hw_frame(seq_id=1, zone_id="ZONE-MID", timestamp=ts0, temp=29.1, rh=63.5, probe=29.5),
                _hw_frame(seq_id=1, zone_id="ZONE-LOWER", timestamp=ts0, temp=27.8, rh=64.0, probe=28.2),
            ],
        )

        statements: list[str] = []

        def _count_sql(_conn, _cursor, statement, _parameters, _context, _executemany):
            statements.append(statement)

        event.listen(app.state.db_engine, "before_cursor_execute", _count_sql)
        try:
            ts1 = utc_now_iso(base + timedelta(seconds=10))
            t0 = time.perf_counter()
            res = client.post(
                "/api/readings",
                json=[
                    _hw_frame(seq_id=2, zone_id="ZONE-UPPER", timestamp=ts1, temp=28.6, rh=62.1, probe=29.0),
                    _hw_frame(seq_id=2, zone_id="ZONE-MID", timestamp=ts1, temp=29.2, rh=63.6, probe=29.6),
                    _hw_frame(seq_id=2, zone_id="ZONE-LOWER", timestamp=ts1, temp=27.9, rh=64.1, probe=28.3),
                ],
            )
            elapsed = time.perf_counter() - t0
        finally:
            event.remove(app.state.db_engine, "before_cursor_execute", _count_sql)

        assert res.status_code == 200
        assert res.json()["accepted"] == 3
        assert elapsed < 0.5, f"3-zone batch took {elapsed:.3f}s"
        # Must use batched queries (<= 5 SQL statements, not 15-27 serial queries!)
        assert len(statements) <= 5, f"Too many serial SQL round-trips ({len(statements)}): {statements}"


def test_bay_c_zone_lower_60_identical_hardware_readings_stay_valid_and_recover_immediately(
    tmp_path: Path,
) -> None:
    """60 consecutive identical esp32_hardware readings on ZONE-LOWER (spanning 60+ minutes) must stay VALID,
    explicit sensor_status='stuck' must still fault, and 80C -> 27.8C must fault then clear on next packet."""
    db_file = tmp_path / "bay_c_flatline.db"
    app = create_app(database_url=f"sqlite:///{db_file.as_posix()}", stale_threshold_seconds=120.0)
    with TestClient(app) as client:
        start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=80)

        # 1. 60 consecutive identical readings on ZONE-LOWER (70s cadence = 70 min span, exceeding old 30-reading / 30-min rule)
        for step in range(60):
            ts = utc_now_iso(start + timedelta(seconds=step * 70))
            res = client.post(
                "/api/readings",
                json=[
                    _hw_frame(seq_id=step + 1, zone_id="ZONE-UPPER", timestamp=ts, temp=29.0, rh=61.0, probe=29.4, gas=420.0),
                    _hw_frame(seq_id=step + 1, zone_id="ZONE-MID", timestamp=ts, temp=28.4, rh=62.5, probe=28.9, gas=493.0),
                    _hw_frame(seq_id=step + 1, zone_id="ZONE-LOWER", timestamp=ts, temp=27.8, rh=63.0, probe=28.5, gas=554.0),
                ],
            )
            assert res.status_code == 200
            by_zone = {it["reading"]["zone_id"]: it["risk"] for it in res.json()["results"]}
            assert by_zone["ZONE-LOWER"]["data_status"] == "VALID", (
                f"ZONE-LOWER falsely faulted at step {step + 1}: {by_zone['ZONE-LOWER']['fault_reason']}"
            )
            assert by_zone["ZONE-LOWER"]["risk_level"] == "LOW"
            assert by_zone["ZONE-LOWER"]["hardware_twin"]["led_l"] == "GREEN"

        # 2. Explicit sensor_status='stuck' on esp32_hardware MUST still trigger DATA_UNAVAILABLE immediately
        ts_stuck = utc_now_iso(start + timedelta(seconds=60 * 70))
        res_stuck = client.post(
            "/api/readings",
            json=[
                _hw_frame(seq_id=61, zone_id="ZONE-UPPER", timestamp=ts_stuck, temp=29.0, rh=61.0, probe=29.4, gas=420.0),
                _hw_frame(seq_id=61, zone_id="ZONE-MID", timestamp=ts_stuck, temp=28.4, rh=62.5, probe=28.9, gas=493.0),
                _hw_frame(
                    seq_id=61,
                    zone_id="ZONE-LOWER",
                    timestamp=ts_stuck,
                    temp=27.8,
                    rh=63.0,
                    probe=28.5,
                    gas=554.0,
                    status="stuck",
                ),
            ],
        )
        assert res_stuck.status_code == 200
        stuck_map = {it["reading"]["zone_id"]: it["risk"] for it in res_stuck.json()["results"]}
        assert stuck_map["ZONE-LOWER"]["risk_level"] == "DATA_UNAVAILABLE"
        assert stuck_map["ZONE-LOWER"]["hardware_twin"]["led_l"] == "AMBER_FAULT"

        # 3. 80.0C out-of-range fault on ZONE-LOWER followed immediately by valid 27.8C clears on the very next packet
        ts_fault = utc_now_iso(start + timedelta(seconds=61 * 70))
        res_fault = client.post(
            "/api/readings",
            json=[
                _hw_frame(seq_id=62, zone_id="ZONE-UPPER", timestamp=ts_fault, temp=29.0, rh=61.0, probe=29.4, gas=420.0),
                _hw_frame(seq_id=62, zone_id="ZONE-MID", timestamp=ts_fault, temp=28.4, rh=62.5, probe=28.9, gas=493.0),
                _hw_frame(seq_id=62, zone_id="ZONE-LOWER", timestamp=ts_fault, temp=80.0, rh=63.0, probe=28.5, gas=554.0),
            ],
        )
        assert res_fault.status_code == 200
        f_map = {it["reading"]["zone_id"]: it["risk"] for it in res_fault.json()["results"]}
        assert f_map["ZONE-LOWER"]["risk_level"] == "DATA_UNAVAILABLE"
        assert f_map["ZONE-LOWER"]["hardware_twin"]["led_l"] == "AMBER_FAULT"
        assert f_map["ZONE-UPPER"]["risk_level"] == "LOW"
        assert f_map["ZONE-MID"]["risk_level"] == "LOW"

        ts_clear = utc_now_iso(start + timedelta(seconds=62 * 70))
        res_clear = client.post(
            "/api/readings",
            json=[
                _hw_frame(seq_id=63, zone_id="ZONE-UPPER", timestamp=ts_clear, temp=29.0, rh=61.0, probe=29.4, gas=420.0),
                _hw_frame(seq_id=63, zone_id="ZONE-MID", timestamp=ts_clear, temp=28.4, rh=62.5, probe=28.9, gas=493.0),
                _hw_frame(seq_id=63, zone_id="ZONE-LOWER", timestamp=ts_clear, temp=27.8, rh=63.0, probe=28.5, gas=554.0),
            ],
        )
        assert res_clear.status_code == 200
        c_map = {it["reading"]["zone_id"]: it["risk"] for it in res_clear.json()["results"]}
        assert c_map["ZONE-LOWER"]["data_status"] == "VALID"
        assert c_map["ZONE-LOWER"]["risk_level"] == "LOW"
        assert c_map["ZONE-LOWER"]["hardware_twin"]["led_l"] == "GREEN"

        ov = client.get("/api/dashboard/overview").json()
        lower_card = next(z for z in ov["zones"] if z["zone_id"] == "ZONE-LOWER")
        assert lower_card["is_offline"] is False
        assert lower_card["is_stale"] is False
        assert lower_card["risk"]["risk_level"] == "LOW"


def test_monotonic_high_temp_risk_scoring_and_accurate_narrative(tmp_path: Path) -> None:
    """Verify monotonic thermal risk floors, consistent risk_score/physics_score/LED/buzzer,
    and accurate static-alarm narrative when T>=35C or RH>=75%."""
    db_file = tmp_path / "monotonic_thermal.db"
    app = create_app(database_url=f"sqlite:///{db_file.as_posix()}", stale_threshold_seconds=120.0)
    rank = {"LOW": 0, "MODERATE": 1, "HIGH": 2, "CRITICAL": 3}

    with TestClient(app) as client:
        base = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=10)

        # 1. Exact live-demo reproduction cases:
        # Step A: Bay A at 33.9C / 74% RH -> HIGH (score >= 72), T<35 & RH<75
        ts1 = utc_now_iso(base)
        r1 = client.post(
            "/api/readings",
            json=[
                _hw_frame(seq_id=1, zone_id="ZONE-UPPER", timestamp=ts1, temp=33.9, rh=74.0, probe=34.3, gas=420.0),
                _hw_frame(seq_id=1, zone_id="ZONE-MID", timestamp=ts1, temp=29.0, rh=60.0, probe=29.4, gas=480.0),
                _hw_frame(seq_id=1, zone_id="ZONE-LOWER", timestamp=ts1, temp=27.8, rh=63.0, probe=28.5, gas=400.0),
            ],
        )
        assert r1.status_code == 200
        m1 = {it["reading"]["zone_id"]: it["risk"] for it in r1.json()["results"]}
        assert m1["ZONE-UPPER"]["risk_level"] == "HIGH"
        assert m1["ZONE-UPPER"]["physics_score"] >= 72.0
        assert m1["ZONE-UPPER"]["risk_score"] >= 72.0

        # Step B: Dragging Bay A hotter to 47.9C / 74% RH, Bay B to 47.9C / 54% RH, Bay C to 56.1C / 63% RH
        ts2 = utc_now_iso(base + timedelta(seconds=10))
        r2 = client.post(
            "/api/readings",
            json=[
                _hw_frame(seq_id=2, zone_id="ZONE-UPPER", timestamp=ts2, temp=47.9, rh=74.0, probe=48.3, gas=420.0),
                _hw_frame(seq_id=2, zone_id="ZONE-MID", timestamp=ts2, temp=47.9, rh=54.0, probe=48.2, gas=480.0),
                _hw_frame(seq_id=2, zone_id="ZONE-LOWER", timestamp=ts2, temp=56.1, rh=63.0, probe=28.5, gas=400.0),
            ],
        )
        assert r2.status_code == 200
        m2 = {it["reading"]["zone_id"]: it["risk"] for it in r2.json()["results"]}

        for zid in ("ZONE-UPPER", "ZONE-MID", "ZONE-LOWER"):
            rk = m2[zid]
            assert rk["risk_level"] == "CRITICAL", f"{zid} expected CRITICAL, got {rk['risk_level']}"
            assert rk["physics_score"] >= 88.0, f"{zid} physics_score={rk['physics_score']} < 88"
            assert rk["risk_score"] >= 88.0, f"{zid} risk_score={rk['risk_score']} < 88"
            assert "ahead of static alarms" not in rk["alert_english"].lower()
            assert rk["fixed_threshold_triggered"] is True
            assert rk["hardware_twin"]["buzzer_active"] is True

        assert m2["ZONE-LOWER"]["hardware_twin"] == {
            "led_u": "RED",
            "led_m": "RED",
            "led_l": "RED",
            "buzzer_active": True,
        }
        assert m2["ZONE-UPPER"]["risk_score"] > m1["ZONE-UPPER"]["risk_score"]
        assert m2["ZONE-LOWER"]["risk_score"] >= m2["ZONE-MID"]["risk_score"]

        # 2. Monotonic temperature sweep at constant 63% RH
        prev_score = -1.0
        prev_rank = -1
        for idx, t_sweep in enumerate((27.5, 34.2, 38.5, 45.2, 51.0, 58.0), start=10):
            ts_s = utc_now_iso(base + timedelta(seconds=idx * 10))
            rs = client.post(
                "/api/readings",
                json=_hw_frame(
                    seq_id=idx,
                    zone_id="ZONE-LOWER",
                    timestamp=ts_s,
                    temp=t_sweep,
                    rh=63.0,
                    probe=28.5,
                    gas=420.0,
                ),
            )
            assert rs.status_code == 201
            rk = rs.json()["risk"]
            cur_rank = rank[rk["risk_level"]]
            cur_score = rk["risk_score"]
            assert cur_rank >= prev_rank, f"Risk level downgraded at {t_sweep}C: {rk['risk_level']}"
            assert cur_score >= prev_score, f"Risk score dropped at {t_sweep}C: {cur_score} < {prev_score}"
            if t_sweep >= 35.0:
                assert "ahead of static alarms" not in rk["alert_english"].lower()
            prev_rank = cur_rank
            prev_score = cur_score

        # 3. High RH >= 75% at 30C also must never claim "ahead of static alarms"
        ts_rh = utc_now_iso(base + timedelta(seconds=300))
        r_rh = client.post(
            "/api/readings",
            json=_hw_frame(
                seq_id=30,
                zone_id="ZONE-MID",
                timestamp=ts_rh,
                temp=30.5,
                rh=78.0,
                probe=31.0,
                gas=510.0,
            ),
        )
        assert r_rh.status_code == 201
        assert "ahead of static alarms" not in r_rh.json()["risk"]["alert_english"].lower()


def test_alarm_race_hardware_lease_override_and_resume(tmp_path: Path) -> None:
    """Explicit Alarm Race scenario override must run cleanly during an active hardware lease,
    and resume_hardware must re-engage the hardware priority lease."""
    db_file = tmp_path / "lease_override.db"
    app = create_app(database_url=f"sqlite:///{db_file.as_posix()}", stale_threshold_seconds=120.0)
    with TestClient(app) as client:
        now = datetime.now(timezone.utc).replace(microsecond=0)
        ts = utc_now_iso(now)

        # 1. Activate 120s hardware lease via live esp32_hardware batch
        hw_res = client.post(
            "/api/readings",
            json=[
                _hw_frame(seq_id=1, zone_id="ZONE-UPPER", timestamp=ts, temp=29.2, rh=61.0, probe=29.6, gas=420.0),
                _hw_frame(seq_id=1, zone_id="ZONE-MID", timestamp=ts, temp=30.1, rh=63.0, probe=30.5, gas=490.0),
                _hw_frame(seq_id=1, zone_id="ZONE-LOWER", timestamp=ts, temp=28.0, rh=62.0, probe=28.4, gas=510.0),
            ],
        )
        assert hw_res.status_code == 200
        assert client.get("/api/health").json()["edge_simulator"]["hardware_lease_active"] is True

        # 2. Unforced scenario trigger stays suppressed by hardware lease
        suppressed = client.post(
            "/api/simulate/scenario",
            json={"scenario": "hotspot_mid", "speed_sec": 0.03, "steps": 3},
        )
        assert suppressed.status_code == 200
        sup_body = suppressed.json()
        assert sup_body["running"] is False
        assert sup_body["suppressed_by_hardware_lease"] is True

        # 3. Explicit override_hardware_lease=True pauses lease and streams scenario cleanly
        forced = client.post(
            "/api/simulate/scenario",
            json={
                "scenario": "hotspot_mid",
                "speed_sec": 0.03,
                "steps": 3,
                "override_hardware_lease": True,
            },
        )
        assert forced.status_code == 200
        forced_body = forced.json()
        assert forced_body["scenario"] == "hotspot_mid"
        assert forced_body["lease_overridden"] is True

        # Wait for the 3 fast steps to complete
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            ov_mid = client.get("/api/dashboard/overview").json()
            if not ov_mid["active_scenario"]["running"]:
                break
            time.sleep(0.04)

        # 4. Resume live hardware re-engages hardware lease and restores esp32_hardware readings
        resumed = client.post(
            "/api/simulate/scenario",
            json={"scenario": "resume_hardware"},
        )
        assert resumed.status_code == 200
        res_body = resumed.json()
        assert res_body["running"] is False
        assert res_body["lease_overridden"] is False
        assert client.get("/api/health").json()["edge_simulator"]["hardware_lease_active"] is True

        ov_after = client.get("/api/dashboard/overview").json()
        by_zone = {z["zone_id"]: z for z in ov_after["zones"]}
        assert by_zone["ZONE-UPPER"]["latest_reading"]["source_mode"] == "esp32_hardware"
        assert by_zone["ZONE-UPPER"]["latest_reading"]["temperature_c"] == 29.2


def test_single_origin_static_dashboard_and_cloud_tunnel_cors(
    tmp_path: Path, monkeypatch
) -> None:
    """FastAPI must serve frontend/dist at '/' without shadowing /api/* or /ws/live,
    and CORS must allow only explicitly configured tunnel/Render origins (never wildcard)."""
    monkeypatch.setenv(
        "CORS_ALLOWED_ORIGINS",
        "https://smart-guardian-demo.trycloudflare.com,https://smart-storage-guardian.onrender.com",
    )
    db_file = tmp_path / "single_origin.db"
    app = create_app(database_url=f"sqlite:///{db_file.as_posix()}", stale_threshold_seconds=120.0)
    with TestClient(app) as client:
        # 1. Root '/' serves index.html and static JS/CSS assets from frontend/dist
        root_res = client.get("/")
        assert root_res.status_code == 200
        assert "text/html" in root_res.headers.get("content-type", "")
        assert "Smart Storage Guardian" in root_res.text
        assert "app.js" in root_res.text

        js_res = client.get("/app.js")
        assert js_res.status_code == 200
        assert "resolveEndpoints" in js_res.text

        css_res = client.get("/style.css")
        assert css_res.status_code == 200
        assert "--nav-height" in css_res.text

        # 2. API and WebSocket routes are NEVER shadowed by StaticFiles mount
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/dashboard/overview").status_code == 200
        assert client.get("/api/batches/NONEXISTENT-999").status_code == 404
        with client.websocket_connect("/ws/live") as ws:
            hello = ws.receive_json()
            assert hello["event"] == "connected"

        # 3. CORS allows same-origin (:8000) and explicitly configured tunnel/Render origins
        allowed_share_origins = [
            "http://127.0.0.1:8000",
            "http://localhost:8000",
            "https://smart-guardian-demo.trycloudflare.com",
            "https://smart-storage-guardian.onrender.com",
        ]
        for origin in allowed_share_origins:
            preflight = client.options(
                "/api/health",
                headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
            )
            assert preflight.status_code == 200
            assert preflight.headers.get("access-control-allow-origin") == origin, (
                f"Expected CORS allow for {origin}, got {preflight.headers}"
            )

        # Unlisted third-party tunnel/Render/external domains MUST be blocked
        for untrusted in (
            "https://evil-attacker.example.org",
            "https://evil-phishing.trycloudflare.com",
            "https://evil-app.onrender.com",
        ):
            blocked = client.options(
                "/api/health",
                headers={
                    "Origin": untrusted,
                    "Access-Control-Request-Method": "GET",
                },
            )
            assert blocked.headers.get("access-control-allow-origin") is None
