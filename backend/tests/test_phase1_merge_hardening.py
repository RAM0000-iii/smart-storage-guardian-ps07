"""Phase 1 Hardening Verification Tests:
- `MoistureSample` ORM table, `batch_id` index, uniqueness, and CHECK constraint (0 < moisture_pct < 100)
- `sqlite:///:memory:` StaticPool multi-thread safety (zero `no such table` errors across worker threads)
- Restart persistence for `grain_batches.cum_*` exposure counters and `analytics_states` EWMA/CUSUM state
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

from backend.main import create_app
from backend.models import AnalyticsStateRecord, GrainBatch, MoistureSample
from backend.schemas import utc_now_iso


def _iso(base: datetime, *, minutes: float = 0.0) -> str:
    return utc_now_iso(base + timedelta(minutes=minutes))


def test_moisture_sample_table_index_and_constraints(tmp_path: Path) -> None:
    db_file = tmp_path / "phase1_samples.db"
    app = create_app(database_url=f"sqlite:///{db_file.as_posix()}")
    with TestClient(app):
        insp = inspect(app.state.db_engine)
        assert "moisture_samples" in insp.get_table_names()
        sample_indexes = {ix["name"]: ix["column_names"] for ix in insp.get_indexes("moisture_samples")}
        assert any(cols == ["batch_id"] for cols in sample_indexes.values()), (
            f"Missing batch_id index on moisture_samples: {sample_indexes}"
        )

        with app.state.session_factory() as db:
            valid = MoistureSample(
                batch_id="PADDY-2026-01",
                zone_id="ZONE-MID",
                sample_id="MS-PHASE1-001",
                inspector="R. Srinivas",
                method="Dickey-John Mini GAC",
                moisture_pct=13.8,
                created_at=utc_now_iso(),
            )
            db.add(valid)
            db.commit()

            # Duplicate sample_id must fail unique constraint
            dup = MoistureSample(
                batch_id="PADDY-2026-01",
                zone_id="ZONE-MID",
                sample_id="MS-PHASE1-001",
                inspector="R. Srinivas",
                method="Oven",
                moisture_pct=14.1,
                created_at=utc_now_iso(),
            )
            db.add(dup)
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            # Out-of-bounds moisture_pct must fail CHECK constraint
            bad_low = MoistureSample(
                batch_id="PADDY-2026-01",
                zone_id="ZONE-MID",
                sample_id="MS-PHASE1-BADLOW",
                inspector="R. Srinivas",
                method="Meter",
                moisture_pct=0.0,
                created_at=utc_now_iso(),
            )
            db.add(bad_low)
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()

            bad_high = MoistureSample(
                batch_id="PADDY-2026-01",
                zone_id="ZONE-MID",
                sample_id="MS-PHASE1-BADHIGH",
                inspector="R. Srinivas",
                method="Meter",
                moisture_pct=100.0,
                created_at=utc_now_iso(),
            )
            db.add(bad_high)
            with pytest.raises(IntegrityError):
                db.commit()
            db.rollback()


def test_sqlite_in_memory_static_pool_multi_thread_safety() -> None:
    """`sqlite:///:memory:` must use StaticPool so run_in_threadpool worker threads share all tables."""
    app = create_app(database_url="sqlite:///:memory:", stale_threshold_seconds=120.0)
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["database"]["tables_registered"] == 10

        now = datetime.now(timezone.utc).replace(microsecond=0)
        res = client.post(
            "/api/readings",
            json=[
                {
                    "seq_id": 1,
                    "warehouse_id": "TS-DEMO-01",
                    "zone_id": "ZONE-UPPER",
                    "batch_id": "PADDY-2026-01",
                    "sensor_id": "MEM-U1",
                    "timestamp": _iso(now),
                    "temperature_c": 28.4,
                    "humidity_pct": 62.0,
                    "grain_probe_temp_c": 28.8,
                    "gas_proxy_ppm": 440.0,
                    "source_mode": "wokwi_esp32",
                    "sensor_status": "ok",
                },
                {
                    "seq_id": 1,
                    "warehouse_id": "TS-DEMO-01",
                    "zone_id": "ZONE-MID",
                    "batch_id": "PADDY-2026-01",
                    "sensor_id": "MEM-M1",
                    "timestamp": _iso(now),
                    "temperature_c": 34.5,
                    "humidity_pct": 76.0,
                    "grain_probe_temp_c": 35.4,
                    "gas_proxy_ppm": 890.0,
                    "source_mode": "wokwi_esp32",
                    "sensor_status": "ok",
                },
                {
                    "seq_id": 1,
                    "warehouse_id": "TS-DEMO-01",
                    "zone_id": "ZONE-LOWER",
                    "batch_id": "PADDY-2026-01",
                    "sensor_id": "MEM-L1",
                    "timestamp": _iso(now),
                    "temperature_c": 27.6,
                    "humidity_pct": 64.0,
                    "grain_probe_temp_c": 28.0,
                    "gas_proxy_ppm": 460.0,
                    "source_mode": "wokwi_esp32",
                    "sensor_status": "ok",
                },
            ],
        )
        assert res.status_code == 200, res.text
        assert res.json()["accepted"] == 3

        ov = client.get("/api/dashboard/overview")
        assert ov.status_code == 200
        assert ov.json()["total_readings_ingested"] == 3


def test_exposure_and_analytics_states_persist_across_app_restart(tmp_path: Path) -> None:
    """`grain_batches.cum_*` exposure counters and `analytics_states` EWMA/CUSUM must survive restart."""
    db_file = tmp_path / "phase1_restart.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    t0 = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=3)

    # Instance 1: ingest 3 stressed readings spaced 30 minutes apart -> accumulate exposure + SPC state
    app1 = create_app(database_url=db_url, stale_threshold_seconds=7200.0)
    with TestClient(app1) as c1:
        for step in range(3):
            r = c1.post(
                "/api/readings",
                json={
                    "seq_id": step + 1,
                    "warehouse_id": "TS-DEMO-01",
                    "zone_id": "ZONE-MID",
                    "batch_id": "PADDY-2026-01",
                    "sensor_id": "ESP32-HW-M1",
                    "timestamp": _iso(t0, minutes=step * 30),
                    "temperature_c": 35.0,
                    "humidity_pct": 78.0,
                    "grain_probe_temp_c": 36.0,
                    "gas_proxy_ppm": 920.0,
                    "grain_moisture_measured": 15.5,
                    "source_mode": "esp32_hardware",
                    "sensor_status": "ok",
                },
            )
            assert r.status_code == 201

        ov1 = c1.get("/api/dashboard/overview").json()
        exp1 = ov1["exposure_metrics"]
        assert exp1["degree_hours_above_safe_temp"] == pytest.approx(5.0, abs=0.1)
        assert exp1["hours_above_safe_rh"] == pytest.approx(1.0, abs=0.05)
        assert exp1["hours_above_safe_moisture"] == pytest.approx(1.0, abs=0.05)
        assert exp1["hours_in_gas_risk"] == pytest.approx(1.0, abs=0.05)

        spc_before = app1.state.spc_manager.get_stream_state("PADDY-2026-01", "ZONE-MID", "temperature")
        assert spc_before is not None and spc_before.step_count == 3
        saved_zt = spc_before.z_t
        saved_cplus = spc_before.c_plus

    # Instance 2: brand new FastAPI app instance on the same SQLite DB (simulates full server restart)
    app2 = create_app(database_url=db_url, stale_threshold_seconds=7200.0)
    with TestClient(app2) as c2:
        # Verify DB tables directly hold persisted values
        with app2.state.session_factory() as db:
            batch_row = db.get(GrainBatch, "PADDY-2026-01")
            assert batch_row is not None
            assert batch_row.cum_degree_hours_above_safe == pytest.approx(5.0, abs=0.1)
            assert batch_row.cum_hours_above_safe_rh == pytest.approx(1.0, abs=0.05)
            assert batch_row.cum_hours_above_safe_moisture == pytest.approx(1.0, abs=0.05)
            assert batch_row.cum_hours_gas_risk == pytest.approx(1.0, abs=0.05)

            spc_rows = db.execute(select(AnalyticsStateRecord)).scalars().all()
            assert len(spc_rows) >= 4

        # Verify restored API response + in-memory SPC state match Instance 1 before shutdown
        ov2 = c2.get("/api/dashboard/overview").json()
        exp2 = ov2["exposure_metrics"]
        assert exp2["degree_hours_above_safe_temp"] == pytest.approx(exp1["degree_hours_above_safe_temp"], abs=0.05)
        assert exp2["hours_above_safe_rh"] == pytest.approx(exp1["hours_above_safe_rh"], abs=0.05)
        assert exp2["hours_above_safe_moisture"] == pytest.approx(exp1["hours_above_safe_moisture"], abs=0.05)
        assert exp2["hours_in_gas_risk"] == pytest.approx(exp1["hours_in_gas_risk"], abs=0.05)

        spc_after = app2.state.spc_manager.get_stream_state("PADDY-2026-01", "ZONE-MID", "temperature")
        assert spc_after is not None
        assert spc_after.step_count == 3
        assert spc_after.z_t == pytest.approx(saved_zt, abs=1e-4)
        assert spc_after.c_plus == pytest.approx(saved_cplus, abs=1e-4)
