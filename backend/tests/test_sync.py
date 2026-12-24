"""End-to-End Sync & Wokwi Serial Bridge Verification Suite (`test_sync.py`).

Covers:
1. Fast 3-state judge transitions (`Normal -> LOW`, `Hotspot -> HIGH` with 3D spatial hotspot
   confirmed on Mid Core Probe node 4, and `Sensor Fault -> DATA_UNAVAILABLE` with zero false
   spoilage alerts and withheld 24h What-If intervention plans) across REST + `/ws/live`.
2. Live Wokwi 3-zone JSON frame ingestion matching `circuit/sketch.ino` (`source_mode="wokwi_esp32"`,
   Upper bay `gas_proxy_ppm=None`), duplicate `(sensor_id, seq_id)` rejection, 29.5°C -> 42.0°C
   Mid-zone hotspot slider transition, and sensor-fault recovery.
3. `present.py` safe database configuration (`--offline` and `--fresh-demo` isolation without
   deleting `backend/smart_storage.db`).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from backend.main import create_app
from backend.schemas import utc_now_iso
import present


def _drain_ws_ingested(ws: Any, expected_count: int = 3) -> list[dict[str, Any]]:
    """Read WebSocket frames until `expected_count` `reading_ingested` events arrive."""
    received: list[dict[str, Any]] = []
    for _ in range(expected_count * 4 + 6):
        msg = ws.receive_json()
        if msg.get("event") == "reading_ingested":
            received.append(msg["data"])
            if len(received) == expected_count:
                break
    assert len(received) == expected_count, f"Expected {expected_count} WS reading_ingested events, got {len(received)}"
    return received


def _build_quick_demo_frame(
    mode: str,
    *,
    seq_base: int,
    ts_iso: str,
    drift: float = 0.0,
) -> list[dict[str, Any]]:
    tag = "HOT" if mode == "hotspot" else "FLT" if mode == "fault" else "NORM"
    zones = ("ZONE-UPPER", "ZONE-MID", "ZONE-LOWER")
    base_air = (27.4, 27.8, 26.9)
    base_rh = (58.5, 59.0, 60.0)
    base_core = (27.9, 28.3, 27.4)
    base_gas: tuple[float | None, ...] = (None, 442.0, 468.0)

    items: list[dict[str, Any]] = []
    for idx, zid in enumerate(zones):
        is_hot = idx == 1 and mode == "hotspot"
        is_fault = idx == 1 and mode == "fault"
        items.append(
            {
                "seq_id": seq_base + idx + 1,
                "warehouse_id": "TS-DEMO-01",
                "zone_id": zid,
                "batch_id": "PADDY-2026-01",
                "sensor_id": f"QDEMO-{tag}-{'UML'[idx]}1",
                "timestamp": ts_iso,
                "temperature_c": None if is_fault else round((34.8 if is_hot else base_air[idx]) + drift, 2),
                "humidity_pct": None if is_fault else round((76.5 if is_hot else base_rh[idx]) + drift, 2),
                "grain_probe_temp_c": None if is_fault else round((42.0 if is_hot else base_core[idx]) + drift, 2),
                "gas_proxy_ppm": (
                    None
                    if (is_fault or idx == 0)
                    else (1320.0 if is_hot else float(base_gas[idx] or 0.0))
                ),
                "grain_moisture_measured": None,
                "source_mode": "virtual_silo",
                "buffered_offline": False,
                "sensor_status": "offline" if is_fault else "ok",
            }
        )
    return items


def _build_wokwi_serial_frame(
    *,
    seq_base: int,
    ts_iso: str,
    mid_air_c: float | None = 29.0,
    mid_rh_pct: float | None = 62.0,
    mid_core_c: float | None = 29.5,
    mid_co2_ppm: float | None = 462.0,
    mid_offline: bool = False,
) -> list[dict[str, Any]]:
    """Construct an exact 3-zone JSON array matching `circuit/sketch.ino` Serial output."""
    return [
        {
            "warehouse_id": "TS-DEMO-01",
            "zone_id": "ZONE-UPPER",
            "batch_id": "PADDY-2026-01",
            "sensor_id": "ESP32-WOKWI-SHT31-U",
            "seq_id": seq_base + 1,
            "timestamp": ts_iso,
            "temperature_c": 28.40,
            "humidity_pct": 61.50,
            "grain_probe_temp_c": 29.00,
            "gas_proxy_ppm": None,
            "grain_moisture_measured": None,
            "source_mode": "wokwi_esp32",
            "buffered_offline": False,
            "sensor_status": "ok",
        },
        {
            "warehouse_id": "TS-DEMO-01",
            "zone_id": "ZONE-MID",
            "batch_id": "PADDY-2026-01",
            "sensor_id": "ESP32-WOKWI-SHT31-M",
            "seq_id": seq_base + 2,
            "timestamp": ts_iso,
            "temperature_c": None if mid_offline else mid_air_c,
            "humidity_pct": None if mid_offline else mid_rh_pct,
            "grain_probe_temp_c": None if mid_offline else mid_core_c,
            "gas_proxy_ppm": None if mid_offline else mid_co2_ppm,
            "grain_moisture_measured": None,
            "source_mode": "wokwi_esp32",
            "buffered_offline": False,
            "sensor_status": "offline" if mid_offline else "ok",
        },
        {
            "warehouse_id": "TS-DEMO-01",
            "zone_id": "ZONE-LOWER",
            "batch_id": "PADDY-2026-01",
            "sensor_id": "ESP32-WOKWI-SHT31-L",
            "seq_id": seq_base + 3,
            "timestamp": ts_iso,
            "temperature_c": 27.80,
            "humidity_pct": 63.00,
            "grain_probe_temp_c": 28.50,
            "gas_proxy_ppm": 493.0,
            "grain_moisture_measured": None,
            "source_mode": "wokwi_esp32",
            "buffered_offline": False,
            "sensor_status": "ok",
        },
    ]


def test_quick_3state_demo_sync_and_plan_withholding(tmp_path: Path) -> None:
    """Verify 2-frame Normal -> LOW, Hotspot -> HIGH (3D halo confirmed), and Sensor Fault -> DATA_UNAVAILABLE."""
    db_file = tmp_path / "sync_3state.db"
    test_app = create_app(database_url=f"sqlite:///{db_file.as_posix()}")

    t0 = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=30)
    seq = 10_000

    with TestClient(test_app) as client, client.websocket_connect("/ws/live") as ws:
        hello = ws.receive_json()
        assert hello["event"] == "connected"

        # 1. Normal -> LOW across all 3 zones within 2 frames
        for step in range(2):
            seq += 10
            ts = utc_now_iso(t0 + timedelta(seconds=step * 2))
            res = client.post(
                "/api/readings",
                json=_build_quick_demo_frame("normal", seq_base=seq, ts_iso=ts, drift=step * 0.1),
            )
            assert res.status_code == 200, res.text
            assert res.json()["accepted"] == 3
            _drain_ws_ingested(ws, 3)

        ov_norm = client.get("/api/dashboard/overview").json()
        for z in ov_norm["zones"]:
            assert z["risk"]["risk_level"] == "LOW", z
            assert not (z["risk"].get("spatial_hotspot") or {}).get("silo_hotspot_confirmed")

        # 2. Hotspot -> HIGH on ZONE-MID + 3D spatial hotspot confirmed on Mid Core Probe (node 4) within 2 frames
        last_ws_mid: dict[str, Any] = {}
        for step in range(2):
            seq += 10
            ts = utc_now_iso(t0 + timedelta(seconds=6 + step * 2))
            res = client.post(
                "/api/readings",
                json=_build_quick_demo_frame("hotspot", seq_base=seq, ts_iso=ts, drift=step * 0.15),
            )
            assert res.status_code == 200, res.text
            assert res.json()["accepted"] == 3
            ws_batch = _drain_ws_ingested(ws, 3)
            last_ws_mid = next(x for x in ws_batch if x["reading"]["zone_id"] == "ZONE-MID")

        assert last_ws_mid["risk"]["risk_level"] == "HIGH"
        sh = last_ws_mid["risk"]["spatial_hotspot"]
        assert sh["hotspot_confirmed"] is True
        assert sh["hotspot_zone_id"] == "ZONE-MID"
        assert sh["hotspot_scene_node_id"] == 4  # Mid Core Probe in scene.js

        ov_hot = client.get("/api/dashboard/overview").json()
        mid_hot = next(z for z in ov_hot["zones"] if z["zone_id"] == "ZONE-MID")
        assert mid_hot["risk"]["risk_level"] == "HIGH"
        assert mid_hot["risk"]["spatial_hotspot"]["hotspot_confirmed"] is True

        # 24h What-If plan works while all sensors are valid
        plan_ok = client.post("/api/plan", json={"treatment": "dry", "delay": 2}).json()
        assert plan_ok["status"] != "DATA_UNAVAILABLE"

        # 3. Sensor Fault -> DATA_UNAVAILABLE on ZONE-MID, 0 false spoilage alerts, and withheld What-If plan
        alerts_before = client.get("/api/alerts?status=ALL&limit=100").json()
        spoilage_ids_before = {
            a["alert_id"]
            for a in alerts_before
            if a["zone_id"] == "ZONE-MID" and a["risk_level"] in ("MODERATE", "HIGH", "CRITICAL")
        }

        for step in range(2):
            seq += 10
            ts = utc_now_iso(t0 + timedelta(seconds=14 + step * 2))
            res = client.post(
                "/api/readings",
                json=_build_quick_demo_frame("fault", seq_base=seq, ts_iso=ts, drift=step * 0.1),
            )
            assert res.status_code == 200, res.text
            assert res.json()["accepted"] == 3
            ws_batch = _drain_ws_ingested(ws, 3)
            mid_ev = next(x for x in ws_batch if x["reading"]["zone_id"] == "ZONE-MID")
            assert mid_ev["risk"]["risk_level"] == "DATA_UNAVAILABLE"
            assert mid_ev["risk"]["data_status"] == "DATA_UNAVAILABLE"

        alerts_after = client.get("/api/alerts?status=ALL&limit=100").json()
        spoilage_ids_after = {
            a["alert_id"]
            for a in alerts_after
            if a["zone_id"] == "ZONE-MID" and a["risk_level"] in ("MODERATE", "HIGH", "CRITICAL")
        }
        assert spoilage_ids_after == spoilage_ids_before, "Sensor fault must never emit false spoilage alerts!"

        ov_flt = client.get("/api/dashboard/overview").json()
        mid_flt = next(z for z in ov_flt["zones"] if z["zone_id"] == "ZONE-MID")
        assert mid_flt["risk"]["risk_level"] == "DATA_UNAVAILABLE"
        assert mid_flt["is_offline"] is True

        station_flt = client.get("/api/station").json()
        st_mid = next(z for z in station_flt["zones"] if z["zone"] == "ZONE-MID")
        assert st_mid["risk"]["risk_level"] == "DATA_UNAVAILABLE"

        # What-If planner must withhold projections when ZONE-MID is DATA_UNAVAILABLE
        plan_flt = client.post("/api/plan", json={"treatment": "dry", "delay": 2}).json()
        assert plan_flt["status"] == "DATA_UNAVAILABLE"
        assert "ZONE-MID" in plan_flt["missing"]

        # 4. Rapid return to Normal (within 1s of Hotspot/Fault) -> all 3 zones recover to LOW within 2 frames
        for step in range(2):
            seq += 10
            ts = utc_now_iso(t0 + timedelta(seconds=18 + step))
            res = client.post(
                "/api/readings",
                json=_build_quick_demo_frame("normal", seq_base=seq, ts_iso=ts, drift=step * 0.1),
            )
            assert res.status_code == 200, res.text
            _drain_ws_ingested(ws, 3)

        ov_rec = client.get("/api/dashboard/overview").json()
        for z in ov_rec["zones"]:
            assert z["risk"]["risk_level"] == "LOW", z
        st_rec = client.get("/api/station").json()
        for z in st_rec["zones"]:
            assert z["risk"]["risk_level"] == "LOW", z


def test_wokwi_3zone_serial_payload_slider_hotspot_duplicates_and_recovery(tmp_path: Path) -> None:
    """Verify exact `circuit/sketch.ino` 3-zone JSON frames, Chrome Bridge POST headers, duplicates, and recovery."""
    db_file = tmp_path / "sync_wokwi.db"
    test_app = create_app(database_url=f"sqlite:///{db_file.as_posix()}")

    t0 = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=20)
    seq = 550_000
    ext_headers = {"Origin": "chrome-extension://abcdefghijklmnopabcdefghijklmnop"}

    with TestClient(test_app) as client, client.websocket_connect("/ws/live") as ws:
        assert ws.receive_json()["event"] == "connected"

        # 1. Baseline Wokwi frame (Mid DS18B20 = 29.5°C) -> HTTP 200, all 3 zones LOW, source_mode="wokwi_esp32"
        frame_1 = _build_wokwi_serial_frame(seq_base=seq, ts_iso=utc_now_iso(t0))
        r1 = client.post("/api/readings", headers=ext_headers, json=frame_1)
        assert r1.status_code == 200, r1.text
        body1 = r1.json()
        assert body1["accepted"] == 3
        assert body1["duplicates_skipped"] == 0
        ws_1 = _drain_ws_ingested(ws, 3)
        assert all(item["reading"]["source_mode"] == "wokwi_esp32" for item in ws_1)
        assert all(item["risk"]["risk_level"] == "LOW" for item in ws_1)

        # 2. Exact duplicate 3-zone batch frame -> HTTP 200 with accepted=0, duplicates_skipped=3
        r_dup_batch = client.post("/api/readings", headers=ext_headers, json=frame_1)
        assert r_dup_batch.status_code == 200
        assert r_dup_batch.json()["accepted"] == 0
        assert r_dup_batch.json()["duplicates_skipped"] == 3

        # Single-reading duplicate -> HTTP 409 Conflict
        r_dup_single = client.post("/api/readings", headers=ext_headers, json=frame_1[1])
        assert r_dup_single.status_code == 409

        # 3. Wokwi Mid DS18B20 slider moved 29.5°C -> 42.0°C (2 frames) -> HIGH + 3D hotspot confirmed
        for step in range(2):
            seq += 3
            hot_frame = _build_wokwi_serial_frame(
                seq_base=seq,
                ts_iso=utc_now_iso(t0 + timedelta(seconds=4 * (step + 1))),
                mid_air_c=29.0,
                mid_rh_pct=62.0,
                mid_core_c=42.0,
                mid_co2_ppm=462.0,
            )
            r_hot = client.post("/api/readings", headers=ext_headers, json=hot_frame)
            assert r_hot.status_code == 200, r_hot.text
            assert r_hot.json()["accepted"] == 3
            ws_hot = _drain_ws_ingested(ws, 3)

        mid_hot = next(x for x in ws_hot if x["reading"]["zone_id"] == "ZONE-MID")
        assert mid_hot["risk"]["risk_level"] == "HIGH"
        assert mid_hot["risk"]["spatial_hotspot"]["hotspot_confirmed"] is True
        assert mid_hot["risk"]["spatial_hotspot"]["hotspot_scene_node_id"] == 4

        # 4. Wokwi DS18B20 fault sentinel (-127.0°C) -> HTTP 200, DATA_UNAVAILABLE
        seq += 3
        probe_fault_frame = _build_wokwi_serial_frame(
            seq_base=seq,
            ts_iso=utc_now_iso(t0 + timedelta(seconds=12)),
            mid_core_c=-127.0,
        )
        r_flt = client.post("/api/readings", headers=ext_headers, json=probe_fault_frame)
        assert r_flt.status_code == 200, r_flt.text
        ws_flt = _drain_ws_ingested(ws, 3)
        mid_flt = next(x for x in ws_flt if x["reading"]["zone_id"] == "ZONE-MID")
        assert mid_flt["risk"]["risk_level"] == "DATA_UNAVAILABLE"

        # 5. Wokwi slider restored to 29.5°C -> immediate recovery back to LOW
        seq += 3
        rec_frame = _build_wokwi_serial_frame(
            seq_base=seq,
            ts_iso=utc_now_iso(t0 + timedelta(seconds=16)),
            mid_core_c=29.5,
        )
        r_rec = client.post("/api/readings", headers=ext_headers, json=rec_frame)
        assert r_rec.status_code == 200, r_rec.text
        ws_rec = _drain_ws_ingested(ws, 3)
        mid_rec = next(x for x in ws_rec if x["reading"]["zone_id"] == "ZONE-MID")
        assert mid_rec["risk"]["risk_level"] == "LOW"


def test_present_launcher_fresh_demo_isolates_temp_sqlite(monkeypatch: Any) -> None:
    """Ensure `present.py --fresh-demo` writes only to an isolated temp file and cleans up."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    desc, temp_dir = present.configure_database_env(offline=True, fresh_demo=True)
    try:
        assert temp_dir is not None and temp_dir.exists()
        assert "fresh_demo.db" in desc
        configured = present.os.environ["DATABASE_URL"]
        assert configured.startswith("sqlite:///")
        assert "backend/smart_storage.db" not in configured
    finally:
        present._cleanup_temp_dir(temp_dir)
    assert temp_dir is not None and not temp_dir.exists()
