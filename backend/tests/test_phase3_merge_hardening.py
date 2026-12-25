"""Phase 3 Merge & Hardening Tests:
- Non-blocking sync-DB routes & thread-safe concurrent ingestion
- Secondary fleet feeds (`POST/GET /api/fleet`), `DEVICE_API_KEY` enforcement,
  `buffered_offline=True` support, 3-zone seeding, and isolated demo endpoint (`POST /api/fleet/demo`)
- Cached Medchal Open-Meteo weather proxy (`GET /api/weather/medchal`) & paddy validation
- Station Insights (`GET /api/station`), manual moisture samples (`POST /api/samples`),
  batch trace export (`GET /api/trace`), and 24h What-If planner (`POST /api/plan`)
- Security hardening: inspection `photo_data_url` XSS blocking, 404/409 integrity checks,
  `WH-*` routing guard on `/api/readings`, and CORS `allow_credentials=False`.
"""

from __future__ import annotations

import inspect
import io
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

from fastapi.testclient import TestClient

from backend import operations
from backend.main import create_app
from backend.models import StorageZone
from backend.tests.test_backend_all import _iso_step, _make_reading, client  # noqa: F401


def _fleet_packet(
    warehouse_id: str = "WH-01",
    batch_id: str = "A1",
    source_mode: str = "virtual_silo",
    seq: int = 1,
    *,
    timestamp_iso: str | None = None,
    buffered_offline: bool = False,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    ts = timestamp_iso or _iso_step(now, 0)
    rows = [
        _make_reading(
            seq_id=seq,
            zone_id=f"ZONE-{z}",
            sensor_id=f"S-{z}",
            timestamp=ts,
            source_mode=source_mode,
            temp=37.0 if i == 1 else 26.0,
        )
        for i, z in enumerate(("UPPER", "MID", "LOWER"))
    ]
    for r in rows:
        r.update(
            warehouse_id=warehouse_id,
            batch_id=batch_id,
            buffered_offline=buffered_offline,
        )
    return {
        "start": now.date().isoformat(),
        "grain": "paddy",
        "tonnes": 180.0,
        "readings": rows,
    }


def test_fleet_auth_split_isolation_and_offline_buffering(client: TestClient) -> None:
    headers = {"X-Device-API-Key": "test-secret-esp32-key"}
    pkt = _fleet_packet()

    # External POST /api/fleet requires DEVICE_API_KEY when configured
    assert client.post("/api/fleet", json=pkt).status_code == 401
    assert client.post("/api/fleet", json=pkt, headers={"X-Device-API-Key": "wrong"}).status_code == 401

    # Valid key succeeds (both X-Device-API-Key and Authorization: Bearer)
    assert client.post("/api/fleet", json=pkt, headers=headers).status_code == 201
    # Duplicate timestamp rejected with 409
    assert client.post("/api/fleet", json=pkt, headers=headers).status_code == 409

    # Bearer token works for second warehouse
    bearer_headers = {"Authorization": "Bearer test-secret-esp32-key"}
    assert (
        client.post(
            "/api/fleet",
            json=_fleet_packet("WH-02", "A1", "wokwi_esp32", seq=2),
            headers=bearer_headers,
        ).status_code
        == 201
    )

    # Buffered offline frame (>90s old) is accepted when buffered_offline=True
    old_ts = _iso_step(datetime.now(timezone.utc), -600)
    assert (
        client.post(
            "/api/fleet",
            json=_fleet_packet("WH-03", "B1", "esp32_hardware", seq=3, timestamp_iso=old_ts, buffered_offline=True),
            headers=headers,
        ).status_code
        == 201
    )
    # Non-buffered stale frame (>90s old) is rejected with 422
    assert (
        client.post(
            "/api/fleet",
            json=_fleet_packet("WH-04", "B1", "esp32_hardware", seq=4, timestamp_iso=old_ts, buffered_offline=False),
            headers=headers,
        ).status_code
        == 422
    )

    # All 3 storage zones (UPPER, MID, LOWER) are registered for secondary warehouses
    with client.app.state.session_factory() as db:
        wh1_zones = {
            z.zone_id for z in db.query(StorageZone).filter(StorageZone.warehouse_id == "WH-01").all()
        }
        assert wh1_zones == {"WH-01:UPPER", "WH-01:MID", "WH-01:LOWER"}

    # GET /api/fleet lists primary + 3 secondary warehouses with real risk scores
    fleet = client.get("/api/fleet").json()
    assert len(fleet) == 4
    assert all(z["score"] is None for z in fleet[0]["zones"])
    assert all(z["score"] is not None for site in fleet[1:] for z in site["zones"])

    # Secondary WH-* stations NEVER pollute the 5 simulated Telangana regions
    overview = client.get("/api/dashboard/overview").json()
    assert len(overview["simulated_telangana_regions"]) == 5

    # Primary /api/readings rejects WH-* frames with 422
    assert client.post("/api/readings", json=pkt["readings"]).status_code == 422

    # Mixed-warehouse packet rejected on /api/fleet with 422
    bad_pkt = _fleet_packet("WH-05", "C1", seq=5)
    bad_pkt["readings"][0]["warehouse_id"] = "WH-02"
    assert client.post("/api/fleet", json=bad_pkt, headers=headers).status_code == 422

    # Dedicated UI demo route works WITHOUT DEVICE_API_KEY even when key is configured,
    # and handles rapid consecutive clicks cleanly without 409 collisions
    r1 = client.post("/api/fleet/demo")
    assert r1.status_code == 201
    assert r1.json()["accepted"] == 6
    r2 = client.post("/api/fleet/demo")
    assert r2.status_code == 201
    assert r2.json()["accepted"] == 6


def test_weather_ttl_cache_and_paddy_validation(client: TestClient, monkeypatch: Any) -> None:
    operations.reset_weather_cache()
    call_count = {"n": 0}

    def _fake_open_fresh(*_a: Any, **_k: Any) -> io.BytesIO:
        call_count["n"] += 1
        body = json.dumps(
            {"current": {"temperature_2m": 25.5, "relative_humidity_2m": 61.0, "time": time.time()}}
        ).encode()
        return io.BytesIO(body)

    monkeypatch.setattr(operations, "urlopen", _fake_open_fresh)
    res1 = client.get("/api/weather/medchal")
    assert res1.status_code == 200
    assert res1.json()["temp"] == 25.5
    assert call_count["n"] == 1

    # Second call served from 5-minute TTL cache without re-fetching
    res2 = client.get("/api/weather/medchal")
    assert res2.status_code == 200
    assert call_count["n"] == 1

    # Explicit refresh=true bypasses TTL cache
    res3 = client.get("/api/weather/medchal?refresh=true")
    assert res3.status_code == 200
    assert call_count["n"] == 2

    # Stale timestamp returns 503 when cache bypassed/cleared
    operations.reset_weather_cache()
    monkeypatch.setattr(
        operations,
        "urlopen",
        lambda *_a, **_k: io.BytesIO(
            json.dumps({"current": {"temperature_2m": 25.0, "relative_humidity_2m": 60.0, "time": 1}}).encode()
        ),
    )
    assert client.get("/api/weather/medchal").status_code == 503
    operations.reset_weather_cache()

    # Paddy sorption validation report endpoint
    val = client.get("/api/validation/paddy")
    assert val.status_code == 200
    assert val.json()["metrics"]["both"]["n"] == 40
    assert abs(val.json()["metrics"]["both"]["mae"] - 0.795) < 0.01


def test_samples_trace_station_and_plan_end_to_end(client: TestClient) -> None:
    # 1. Manual moisture samples + trace validation
    sample = {
        "batch_id": "PADDY-2026-01",
        "zone_id": "ZONE-MID",
        "sample_id": "LAB-M1",
        "inspector": "Ramesh",
        "method": "Digital Grain Meter",
        "moisture_pct": 14.2,
    }
    assert client.post("/api/samples", json={**sample, "moisture_pct": -1.0}).status_code == 422
    assert client.post("/api/samples", json={**sample, "batch_id": "UNKNOWN-BATCH"}).status_code == 404
    assert client.post("/api/samples", json=sample).status_code == 201
    assert client.post("/api/samples", json=sample).status_code == 409

    assert client.get("/api/trace?code=missing-batch").status_code == 404
    trace = client.get("/api/trace?code=SSG:TS-DEMO-01:PADDY-2026-01").json()
    assert trace["samples"][0]["sample_id"] == "LAB-M1"

    # 2. Plan with no readings -> DATA_UNAVAILABLE
    assert client.post("/api/plan", json={}).json()["status"] == "DATA_UNAVAILABLE"

    # 3. Ingest 20 readings with an isolated middle fault + dry extreme heat in MID to verify:
    #    - gap-tolerant trend analysis (does not wipe history on 1 past fault)
    #    - TreeSHAP present & safety_floor_overridden detected on dry extreme heat
    #    - offline LOWER sensor reports CHECK_SENSOR
    t0 = datetime.now(timezone.utc)
    for step in range(18):
        ts = _iso_step(t0, step * 5)
        batch_rows = [
            _make_reading(
                seq_id=100 + step * 3 + 0,
                zone_id="ZONE-UPPER",
                sensor_id="SHT31-UPPER",
                timestamp=ts,
                source_mode="wokwi_esp32",
                temp=26.5 + step * 0.05,
                rh=55.0 + step * 0.9,
                probe=26.8,
                gas=430.0,
            ),
            _make_reading(
                seq_id=100 + step * 3 + 1,
                zone_id="ZONE-MID",
                sensor_id="SHT31-MID",
                timestamp=ts,
                source_mode="wokwi_esp32",
                temp=44.0 if step == 17 else 35.0 + step * 0.3,
                rh=42.0 if step == 17 else 50.0,
                probe=45.0 if step == 17 else 35.5 + step * 0.3,
                gas=460.0,
            ),
            _make_reading(
                seq_id=100 + step * 3 + 2,
                zone_id="ZONE-LOWER",
                sensor_id="SHT31-LOWER",
                timestamp=ts,
                source_mode="wokwi_esp32",
                temp=26.0,
                rh=58.0,
                probe=26.2,
                gas=420.0,
                status="offline" if step == 17 else "ok",
            ),
        ]
        # Inject an isolated historical sensor glitch in UPPER at step 6
        if step == 6:
            batch_rows[0]["sensor_status"] = "offline"
            batch_rows[0]["temperature_c"] = None
            batch_rows[0]["humidity_pct"] = None
            batch_rows[0]["grain_probe_temp_c"] = None
            batch_rows[0]["gas_proxy_ppm"] = None
        if step == 17:
            batch_rows[2].update(
                temperature_c=None,
                humidity_pct=None,
                grain_probe_temp_c=None,
                gas_proxy_ppm=None,
            )
        resp = client.post(
            "/api/readings",
            json=batch_rows,
            headers={"X-Device-API-Key": "test-secret-esp32-key"},
        )
        assert resp.status_code == 200
        last_ingest = resp.json()

    station = client.get("/api/station").json()
    zones_by_id = {z["zone"]: z for z in station["zones"]}
    assert station["zones"][0]["zone"] == "ZONE-MID"
    assert zones_by_id["ZONE-MID"]["analysis"]["shap"]["effects"]
    assert zones_by_id["ZONE-MID"]["analysis"]["shap"]["safety_floor_overridden"] is True
    assert "SAFETY_FLOOR_OVERRIDDEN" in zones_by_id["ZONE-MID"]["analysis"]["codes"]
    assert zones_by_id["ZONE-LOWER"]["analysis"]["codes"] == ["CHECK_SENSOR"]
    # UPPER kept its valid chronological series despite the single offline fault at step 6
    assert zones_by_id["ZONE-UPPER"]["analysis"]["valid"] == 17
    assert "HUMIDITY_RISE" in zones_by_id["ZONE-UPPER"]["analysis"]["codes"]
    assert zones_by_id["ZONE-UPPER"]["source"] == "wokwi_esp32"

    # 4. What-If 24h plan: while ZONE-LOWER is offline, planning MUST withhold advice (DATA_UNAVAILABLE)
    assert (
        client.post("/api/plan", json={"treatment": "air", "outdoor_c": 35.0, "outdoor_rh": 95.0}).json()["status"]
        == "DATA_UNAVAILABLE"
    )

    # Restore ZONE-LOWER online at step 18; now humid air is AIR_BLOCKED and drying reduces 24h score
    ts18 = _iso_step(t0, 18 * 5)
    restore_rows = [
        _make_reading(
            seq_id=200 + j,
            zone_id=f"ZONE-{z}",
            sensor_id=f"SHT31-{z}",
            timestamp=ts18,
            source_mode="wokwi_esp32",
            temp=36.0 if z == "MID" else 27.0,
            rh=70.0 if z == "MID" else 60.0,
            probe=36.8 if z == "MID" else 27.2,
            gas=460.0,
        )
        for j, z in enumerate(("UPPER", "MID", "LOWER"))
    ]
    assert (
        client.post(
            "/api/readings",
            json=restore_rows,
            headers={"X-Device-API-Key": "test-secret-esp32-key"},
        ).status_code
        == 200
    )

    air = client.post("/api/plan", json={"treatment": "air", "outdoor_c": 35.0, "outdoor_rh": 95.0}).json()
    assert air["status"] == "AIR_BLOCKED" and air["selected"] == air["baseline"]

    dry = client.post("/api/plan", json={"treatment": "dry", "delay_hours": 0}).json()
    assert dry["status"] == "SIMULATED"
    assert len(dry["selected"]["scores"]) == 25
    assert dry["selected"]["scores"][24][1] < dry["baseline"]["scores"][24][1]

    # 5. Inspection security & integrity guards: XSS photo_data_url, 404 unknown batch, 409 zone mismatch
    mid_alert_id = last_ingest["results"][1]["alert_id"]
    assert mid_alert_id is not None

    base_insp = {
        "batch_id": "PADDY-2026-01",
        "zone_id": "ZONE-MID",
        "alert_id": mid_alert_id,
        "inspector_name": "Demo Inspector",
        "finding": "Warm grain core",
        "action_taken": "Supervisor notified",
    }
    # XSS payload blocked with 422
    assert (
        client.post(
            "/api/inspections",
            json={**base_insp, "photo_data_url": 'x" onerror="alert(1)'},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/inspections",
            json={**base_insp, "photo_data_url": "data:image/svg+xml;base64,PHN2Zz4="},
        ).status_code
        == 422
    )
    # Unknown batch -> 404
    assert (
        client.post("/api/inspections", json={**base_insp, "batch_id": "NO-SUCH-BATCH", "alert_id": None}).status_code
        == 404
    )
    # Alert zone mismatch -> 409
    assert (
        client.post("/api/inspections", json={**base_insp, "zone_id": "ZONE-LOWER"}).status_code == 409
    )
    # Valid PNG data URL + matching zone -> 201
    ok_insp = client.post(
        "/api/inspections",
        json={**base_insp, "photo_data_url": "data:image/png;base64,iVBORw0KGgo="},
    )
    assert ok_insp.status_code == 201
    assert len(client.get("/api/trace").json()["inspections"]) == 1


def test_sync_db_routes_are_non_blocking_and_concurrent_ingest_safe(tmp_path: Any) -> None:
    app = create_app(database_url="sqlite:///:memory:", stale_threshold_seconds=3600.0)

    # Verify all sync-DB routes are regular `def` (executed in FastAPI's worker threadpool, never blocking loop)
    sync_paths = {
        ("/api/health", "GET"),
        ("/api/dashboard/overview", "GET"),
        ("/api/alerts", "GET"),
        ("/api/inspections", "GET"),
        ("/api/benchmarks", "GET"),
        ("/api/station", "GET"),
        ("/api/trace", "GET"),
        ("/api/samples", "POST"),
        ("/api/plan", "POST"),
        ("/api/fleet", "GET"),
        ("/api/fleet", "POST"),
        ("/api/fleet/demo", "POST"),
        ("/api/weather/medchal", "GET"),
        ("/api/validation/paddy", "GET"),
    }
    found: set[tuple[str, str]] = set()
    for route in app.routes:
        path = getattr(route, "path", None)
        methods = getattr(route, "methods", set()) or set()
        endpoint = getattr(route, "endpoint", None)
        for m in methods:
            if (path, m) in sync_paths:
                assert not inspect.iscoroutinefunction(endpoint), f"Route {m} {path} must not block event loop as async def"
                found.add((path, m))
    assert found == sync_paths

    # Verify CORS does not combine allow_origins=['*'] with allow_credentials=True
    cors_mw = [mw for mw in app.user_middleware if "CORSMiddleware" in str(mw.cls)]
    assert cors_mw and cors_mw[0].kwargs.get("allow_credentials") is False

    # 1. Verify :memory: StaticPool app serves health + overview cleanly across FastAPI threadpool
    with TestClient(app) as tc:
        assert tc.get("/api/health").status_code == 200
        assert tc.get("/api/dashboard/overview").status_code == 200

    # 2. Concurrent multi-threaded ingestion + overview reads under file-backed SQLite WAL
    wal_db = tmp_path / "concurrent_wal.db"
    wal_app = create_app(database_url=f"sqlite:///{wal_db.as_posix()}", stale_threshold_seconds=3600.0)
    with TestClient(wal_app) as tc_wal:
        t1 = datetime.now(timezone.utc)

        def _wal_worker(idx: int) -> tuple[int, int]:
            ts = _iso_step(t1, idx * 5)
            rows = [
                _make_reading(
                    seq_id=700 + idx * 3 + j,
                    zone_id=f"ZONE-{z}",
                    sensor_id=f"S-WAL-{z}",
                    timestamp=ts,
                    source_mode="wokwi_esp32",
                    temp=27.0 + (idx % 4),
                    rh=62.0 + (idx % 5),
                )
                for j, z in enumerate(("UPPER", "MID", "LOWER"))
            ]
            r_post = tc_wal.post("/api/readings", json=rows)
            r_get = tc_wal.get("/api/dashboard/overview")
            return r_post.status_code, r_get.status_code

        with ThreadPoolExecutor(max_workers=6) as pool:
            wal_statuses = list(pool.map(_wal_worker, range(12)))
        assert all(s == (200, 200) for s in wal_statuses), f"Unexpected WAL statuses: {wal_statuses}"
