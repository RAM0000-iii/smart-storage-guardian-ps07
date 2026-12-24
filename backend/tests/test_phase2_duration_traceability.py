"""Phase 2 TDD Suite: Storage Duration, Cumulative Exposure Metrics & Immutable Batch Traceability
(`zones`, `sensors`, `sensor_readings`, `batches`, `alerts`, `inspections`, and append-only `event_logs`).
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.schemas import utc_now_iso
from backend.traceability.exposure_tracker import (
    BatchExposureState,
    compute_storage_duration,
    integrate_reading_exposure,
)


def _iso(base: datetime, *, minutes: float = 0.0) -> str:
    return utc_now_iso(base + timedelta(minutes=minutes))


# ============================================================================
# ITEM 10: Storage Duration & Cumulative Exposure Integrator Unit Tests
# ============================================================================


def test_item10_storage_duration_and_cumulative_exposure_integration() -> None:
    start_iso = "2026-11-01T06:00:00Z"
    ref_iso = "2026-12-23T18:00:00Z"
    dur = compute_storage_duration(start_iso, ref_iso)
    assert dur.storage_duration_days == pytest.approx(52.5, abs=0.05)
    assert dur.storage_duration_hours == pytest.approx(52.5 * 24.0, abs=0.5)

    exp = BatchExposureState(
        safe_temp_limit_c=30.0,
        safe_moisture_limit_pct=14.0,
        safe_rh_limit_pct=70.0,
    )
    t0 = datetime(2026, 12, 23, 8, 0, 0, tzinfo=timezone.utc)

    # Step 0: baseline initialization at t0 (34°C -> +4°C above 30°C safe limit; RH 76%; moisture 15.2%; dew spread 1.6°C; gas 980 ppm)
    integrate_reading_exposure(
        exp,
        zone_id="ZONE-MID",
        timestamp=_iso(t0, minutes=0),
        temp_c=34.0,
        rh_pct=76.0,
        moisture_pct=15.2,
        gas_ppm=980.0,
        is_quarantined=False,
    )
    # Step 1: 60 minutes later (1.0 hour elapsed under the same stressed condition)
    snap = integrate_reading_exposure(
        exp,
        zone_id="ZONE-MID",
        timestamp=_iso(t0, minutes=60),
        temp_c=34.0,
        rh_pct=76.0,
        moisture_pct=15.2,
        gas_ppm=980.0,
        is_quarantined=False,
    )
    assert snap.degree_hours_above_safe_temp == pytest.approx(4.0, abs=0.05)
    assert snap.hours_above_safe_moisture == pytest.approx(1.0, abs=0.02)
    assert snap.hours_above_safe_rh == pytest.approx(1.0, abs=0.02)
    assert snap.hours_in_condensation_risk >= 0.0
    assert snap.hours_in_gas_risk == pytest.approx(1.0, abs=0.02)

    # Quarantined sensor fault readings MUST NOT inflate exposure metrics!
    snap_after_fault = integrate_reading_exposure(
        exp,
        zone_id="ZONE-MID",
        timestamp=_iso(t0, minutes=120),
        temp_c=95.0,
        rh_pct=99.0,
        moisture_pct=28.0,
        gas_ppm=3000.0,
        is_quarantined=True,
    )
    assert snap_after_fault.degree_hours_above_safe_temp == pytest.approx(snap.degree_hours_above_safe_temp, abs=1e-6)


# ============================================================================
# ITEM 13: Immutable Batch Traceability Ledger, Auto-Logging & JSON/CSV Export
# ============================================================================


def test_item13_immutable_batch_traceability_timeline_and_csv_json_export(tmp_path: Path) -> None:
    db_file = tmp_path / "phase2_trace.db"
    app = create_app(database_url=f"sqlite:///{db_file.as_posix()}", stale_threshold_seconds=120.0)
    with TestClient(app) as client:
        now = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=2)

        # 1. Seeded batch PADDY-2026-01 has extended metadata + initial BATCH_INTAKE event
        b_res = client.get("/api/batches/PADDY-2026-01")
        assert b_res.status_code == 200
        b_data = b_res.json()
        assert b_data["batch_start_date"] is not None
        assert b_data["initial_moisture"] is not None
        assert b_data["quantity"] == pytest.approx(480.0)
        assert b_data["status"] == "ACTIVE"
        assert b_data["storage_duration_hours"] > 0.0
        assert "exposure_metrics" in b_data

        # 2. Sensor calibration auto-logs a CALIBRATION event
        cal = client.post(
            "/api/sensors/calibration",
            json={
                "sensor_id": "ESP32-HW-M1",
                "calibration_offset_c": -0.4,
                "batch_id": "PADDY-2026-01",
                "actor": "K. Ramesh (Metrologist)",
            },
        )
        assert cal.status_code == 200

        # 3. High-risk telemetry reading updates cumulative exposure & auto-logs ALERT_RAISED
        client.post(
            "/api/readings",
            json={
                "seq_id": 1,
                "warehouse_id": "TS-DEMO-01",
                "zone_id": "ZONE-MID",
                "batch_id": "PADDY-2026-01",
                "sensor_id": "ESP32-HW-M1",
                "timestamp": _iso(now, minutes=0),
                "temperature_c": 35.5,
                "humidity_pct": 78.0,
                "grain_probe_temp_c": 36.2,
                "grain_moisture_measured": 15.4,
                "moisture_mid": 15.4,
                "mq135_raw": 1450,
                "source_mode": "esp32_hardware",
                "buffered_offline": False,
                "sensor_status": "ok",
            },
        )
        r2 = client.post(
            "/api/readings",
            json={
                "seq_id": 2,
                "warehouse_id": "TS-DEMO-01",
                "zone_id": "ZONE-MID",
                "batch_id": "PADDY-2026-01",
                "sensor_id": "ESP32-HW-M1",
                "timestamp": _iso(now, minutes=30),
                "temperature_c": 36.0,
                "humidity_pct": 79.0,
                "grain_probe_temp_c": 36.8,
                "grain_moisture_measured": 15.6,
                "moisture_mid": 15.6,
                "mq135_raw": 1520,
                "source_mode": "esp32_hardware",
                "buffered_offline": False,
                "sensor_status": "ok",
            },
        )
        assert r2.status_code == 201
        alert_id = r2.json()["alert_id"]
        assert isinstance(alert_id, int)

        # 4. Acknowledge alert & log corrective inspection -> auto-logs ALERT_ACK, INSPECTION, CORRECTIVE_ACTION
        ack_res = client.post(
            "/api/inspections",
            json={
                "alert_id": alert_id,
                "batch_id": "PADDY-2026-01",
                "zone_id": "ZONE-MID",
                "inspector_name": "R. Srinivas",
                "finding": "Warm damp pocket in middle paddy tier",
                "action_taken": "Activated exhaust relay and turned top 3 sack layers",
                "alert_status": "ACKNOWLEDGED",
            },
        )
        assert ack_res.status_code == 201

        res_insp = client.post(
            "/api/inspections",
            json={
                "alert_id": alert_id,
                "batch_id": "PADDY-2026-01",
                "zone_id": "ZONE-MID",
                "inspector_name": "R. Srinivas",
                "finding": "Stack cooled after aeration cycle",
                "action_taken": "Verified moisture stability and closed alert",
                "alert_status": "RESOLVED",
            },
        )
        assert res_insp.status_code == 201

        # 5. Traceability JSON endpoint verifies bilingual summaries, exposure accumulation & event types
        tr_json = client.get("/api/batches/PADDY-2026-01/traceability?format=json")
        assert tr_json.status_code == 200
        tr_body = tr_json.json()
        assert tr_body["batch_id"] == "PADDY-2026-01"
        assert tr_body["exposure_metrics"]["degree_hours_above_safe_temp"] > 0.0
        assert tr_body["exposure_metrics"]["hours_above_safe_rh"] > 0.0
        event_types = {ev["event_type"] for ev in tr_body["events"]}
        assert {"BATCH_INTAKE", "CALIBRATION", "ALERT_RAISED", "ALERT_ACK", "INSPECTION", "CORRECTIVE_ACTION"}.issubset(
            event_types
        )
        for ev in tr_body["events"]:
            assert ev["summary_en"]
            assert any("\u0c00" <= ch <= "\u0c7f" for ch in ev["summary_te"])

        # 6. Traceability CSV export endpoint returns downloadable UTF-8 CSV with all events
        tr_csv = client.get("/api/batches/PADDY-2026-01/traceability?format=csv")
        assert tr_csv.status_code == 200
        assert "text/csv" in tr_csv.headers.get("content-type", "")
        parsed_csv = list(csv.DictReader(io.StringIO(tr_csv.text)))
        assert len(parsed_csv) == len(tr_body["events"])
        assert "event_type" in parsed_csv[0] and "summary_te" in parsed_csv[0]
