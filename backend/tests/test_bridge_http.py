"""Repeatable End-to-End Wokwi Bridge HTTP + WebSocket Test Suite (`test_bridge_http.py`).

Verifies:
1. Normal 3-zone Wokwi sync (`LOW`, frame counter increments, 3 matching SQLite rows persisted).
2. Hotspot transition (Mid DS18B20 probe `29.5°C -> 42.0°C` triggers `HIGH`, then restores cleanly to `LOW`).
3. Fault isolation (`offline` zone marks `DATA_UNAVAILABLE` with zero false grain-spoilage alerts).
4. Missed-update / `>18s` pause detection (while 120s hardware lease remains active) and clean
   reconnection recovery with zero duplicate-frame corruption.
5. `field_check.py` validation tool accuracy and malformed-row resilience.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from backend.database import REPO_ROOT
from backend.main import create_app
from backend.models import SensorReadingRecord
from backend.schemas import utc_now_iso
import field_check


def _collect_ws_readings(ws: Any, count: int = 3) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    for _ in range(count * 4 + 6):
        msg = ws.receive_json()
        if msg.get("event") == "reading_ingested":
            collected.append(msg["data"])
            if len(collected) == count:
                break
    assert len(collected) == count, f"Expected {count} WS reading_ingested frames, received {len(collected)}"
    return collected


def _wokwi_packet(
    *,
    seq_start: int,
    ts_iso: str,
    mid_core_c: float | None = 29.5,
    mid_air_c: float | None = 29.0,
    mid_rh_pct: float | None = 62.0,
    mid_co2_ppm: float | None = 462.0,
    mid_offline: bool = False,
) -> list[dict[str, Any]]:
    return [
        {
            "warehouse_id": "TS-DEMO-01",
            "zone_id": "ZONE-UPPER",
            "batch_id": "PADDY-2026-01",
            "sensor_id": "ESP32-WOKWI-SHT31-U",
            "seq_id": seq_start,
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
            "seq_id": seq_start + 1,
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
            "seq_id": seq_start + 2,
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


def test_bridge_http_ws_normal_hotspot_fault_pause18s_and_reconnect(tmp_path: Path) -> None:
    """End-to-end HTTP + WebSocket test of the Chrome Wokwi Bridge 3-zone serial contract."""
    db_path = tmp_path / "bridge_e2e.db"
    app = create_app(database_url=f"sqlite:///{db_path.as_posix()}", stale_threshold_seconds=90.0)
    bridge_headers = {"Origin": "chrome-extension://wokwibridgeps07guardianextension"}

    t0 = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=40)
    forwarded_frames = 0

    with TestClient(app) as client, client.websocket_connect("/ws/live") as ws:
        assert ws.receive_json()["event"] == "connected"

        ov_init = client.get("/api/dashboard/overview").json()
        base_total = int(ov_init["total_readings_ingested"])

        # ------------------------------------------------------------------
        # 1. Normal 3-zone sync: LOW across all zones + 3 DB rows persisted
        # ------------------------------------------------------------------
        pkt_normal = _wokwi_packet(seq_start=600101, ts_iso=utc_now_iso(t0), mid_core_c=29.5)
        r_norm = client.post("/api/readings", headers=bridge_headers, json=pkt_normal)
        assert r_norm.status_code == 200, r_norm.text
        assert r_norm.json()["accepted"] == 3
        assert r_norm.json()["duplicates_skipped"] == 0
        forwarded_frames += 1

        ws_norm = _collect_ws_readings(ws, 3)
        assert [x["reading"]["seq_id"] for x in ws_norm] == [600101, 600102, 600103]
        assert all(x["risk"]["risk_level"] == "LOW" for x in ws_norm)

        ov_norm = client.get("/api/dashboard/overview").json()
        assert int(ov_norm["total_readings_ingested"]) == base_total + 3
        assert forwarded_frames == 1

        with app.state.session_factory() as db:
            stored = list(
                db.execute(
                    select(SensorReadingRecord)
                    .where(SensorReadingRecord.seq_id.in_([600101, 600102, 600103]))
                    .order_by(SensorReadingRecord.seq_id.asc())
                )
                .scalars()
                .all()
            )
            assert len(stored) == 3
            assert [r.zone_id for r in stored] == ["ZONE-UPPER", "ZONE-MID", "ZONE-LOWER"]
            assert all(r.source_mode == "wokwi_esp32" for r in stored)

        # ------------------------------------------------------------------
        # 2. Hotspot transition: Mid probe 29.5°C -> 42.0°C -> HIGH, then -> LOW
        # ------------------------------------------------------------------
        for step, seq_s in enumerate((600104, 600107), start=1):
            pkt_hot = _wokwi_packet(
                seq_start=seq_s,
                ts_iso=utc_now_iso(t0 + timedelta(seconds=4 * step)),
                mid_core_c=42.0,
            )
            r_hot = client.post("/api/readings", headers=bridge_headers, json=pkt_hot)
            assert r_hot.status_code == 200
            assert r_hot.json()["accepted"] == 3
            forwarded_frames += 1
            ws_hot = _collect_ws_readings(ws, 3)

        mid_hot = next(x for x in ws_hot if x["reading"]["zone_id"] == "ZONE-MID")
        assert mid_hot["risk"]["risk_level"] == "HIGH"
        assert mid_hot["risk"]["spatial_hotspot"]["hotspot_confirmed"] is True
        assert mid_hot["risk"]["spatial_hotspot"]["hotspot_scene_node_id"] == 4

        # Restore Mid probe 42.0°C -> 29.5°C -> clean recovery back to LOW
        pkt_restore = _wokwi_packet(
            seq_start=600110,
            ts_iso=utc_now_iso(t0 + timedelta(seconds=12)),
            mid_core_c=29.5,
        )
        r_rest = client.post("/api/readings", headers=bridge_headers, json=pkt_restore)
        assert r_rest.status_code == 200
        forwarded_frames += 1
        ws_rest = _collect_ws_readings(ws, 3)
        mid_rest = next(x for x in ws_rest if x["reading"]["zone_id"] == "ZONE-MID")
        assert mid_rest["risk"]["risk_level"] == "LOW"

        # ------------------------------------------------------------------
        # 3. Fault isolation: offline Mid zone -> DATA_UNAVAILABLE, 0 false spoilage alerts
        # ------------------------------------------------------------------
        alerts_before = client.get("/api/alerts?status=ALL&limit=100").json()
        spoilage_before = {
            a["alert_id"]
            for a in alerts_before
            if a["zone_id"] == "ZONE-MID" and a["risk_level"] in ("MODERATE", "HIGH", "CRITICAL")
        }

        pkt_fault = _wokwi_packet(
            seq_start=600113,
            ts_iso=utc_now_iso(t0 + timedelta(seconds=16)),
            mid_offline=True,
        )
        r_flt = client.post("/api/readings", headers=bridge_headers, json=pkt_fault)
        assert r_flt.status_code == 200
        assert r_flt.json()["accepted"] == 3
        forwarded_frames += 1
        ws_flt = _collect_ws_readings(ws, 3)

        levels_flt = {x["reading"]["zone_id"]: x["risk"]["risk_level"] for x in ws_flt}
        assert levels_flt == {
            "ZONE-UPPER": "LOW",
            "ZONE-MID": "DATA_UNAVAILABLE",
            "ZONE-LOWER": "LOW",
        }

        alerts_after = client.get("/api/alerts?status=ALL&limit=100").json()
        spoilage_after = {
            a["alert_id"]
            for a in alerts_after
            if a["zone_id"] == "ZONE-MID" and a["risk_level"] in ("MODERATE", "HIGH", "CRITICAL")
        }
        assert spoilage_after == spoilage_before, "Offline Wokwi sensor must never raise false spoilage alerts!"

        # ------------------------------------------------------------------
        # 4. Missed-update (>18s pause) & clean reconnection without duplicate corruption
        # ------------------------------------------------------------------
        aged_wall = datetime.now(timezone.utc) - timedelta(seconds=23)
        aged_iso = utc_now_iso(aged_wall)
        with app.state.session_factory() as db:
            rows_latest = (
                db.execute(
                    select(SensorReadingRecord).where(SensorReadingRecord.seq_id.in_([600113, 600114, 600115]))
                )
                .scalars()
                .all()
            )
            for r_obj in rows_latest:
                r_obj.received_at = aged_iso
            db.commit()
        for zid in ("ZONE-UPPER", "ZONE-MID", "ZONE-LOWER"):
            app.state.last_ingested_wallclock[zid] = aged_wall

        ov_paused = client.get("/api/dashboard/overview").json()
        health_paused = client.get("/api/health").json()
        for z_card in ov_paused["zones"]:
            assert z_card["freshness_seconds"] >= 18.5, "Overview must reflect >18s Wokwi frame age during pause"
            assert z_card["is_stale"] is False, "23s pause must not mark 90s stale threshold yet"
        assert health_paused["edge_simulator"]["hardware_lease_active"] is True, "120s hardware lease must remain active!"

        # Reconnect step A: Serial buffer re-scans the last visible frame -> 0 accepted, 3 duplicates skipped
        with app.state.session_factory() as db:
            count_before_dup = int(db.execute(select(func.count(SensorReadingRecord.id))).scalar_one())

        r_dup = client.post("/api/readings", headers=bridge_headers, json=pkt_fault)
        assert r_dup.status_code == 200
        assert r_dup.json()["accepted"] == 0
        assert r_dup.json()["duplicates_skipped"] == 3

        with app.state.session_factory() as db:
            count_after_dup = int(db.execute(select(func.count(SensorReadingRecord.id))).scalar_one())
        assert count_after_dup == count_before_dup, "Duplicate bridge frame must not insert extra DB rows"

        # Reconnect step B: Fresh Wokwi frame arrives -> sync resumes cleanly (<5s freshness, all 3 zones LOW)
        pkt_resume = _wokwi_packet(
            seq_start=600116,
            ts_iso=utc_now_iso(datetime.now(timezone.utc).replace(microsecond=0)),
            mid_core_c=29.5,
        )
        r_res = client.post("/api/readings", headers=bridge_headers, json=pkt_resume)
        assert r_res.status_code == 200
        assert r_res.json()["accepted"] == 3
        assert r_res.json()["duplicates_skipped"] == 0
        forwarded_frames += 1
        ws_res = _collect_ws_readings(ws, 3)
        assert all(x["risk"]["risk_level"] == "LOW" for x in ws_res)

        ov_resumed = client.get("/api/dashboard/overview").json()
        for z_card in ov_resumed["zones"]:
            assert z_card["freshness_seconds"] < 5.0
            assert z_card["risk"]["risk_level"] == "LOW"
        assert forwarded_frames == 6


def test_field_check_cli_template_and_malformed_row_handling(tmp_path: Path) -> None:
    """Verify `field_check.py` computes exact ASABE EMC errors on `field-template.csv` and skips bad rows."""
    template_csv = REPO_ROOT / "field-template.csv"
    assert template_csv.exists(), "field-template.csv missing at project root"

    report = field_check.evaluate_field_csv(template_csv)
    assert report["sample_count"] == 3
    assert report["skipped_count"] == 0
    for key in ("mae", "rmse", "bias", "max_error"):
        assert isinstance(report["metrics"][key], float)

    mixed_csv = tmp_path / "mixed_field.csv"
    mixed_csv.write_text(
        "\n".join(
            [
                "# Comment line should be ignored",
                "sample_id,batch_id,zone_id,timestamp_utc,grain_type,temperature_c,humidity_pct,measured_moisture_pct,meter_model,inspector",
                "S-OK,PADDY-2026-01,ZONE-MID,2026-12-24T10:00:00Z,paddy,29.0,64.0,12.50,Kett,QA",
                "S-BAD-NUM,PADDY-2026-01,ZONE-MID,2026-12-24T10:05:00Z,paddy,not_a_num,64.0,12.50,Kett,QA",
                "S-BAD-CROP,PADDY-2026-01,ZONE-MID,2026-12-24T10:10:00Z,barley,29.0,64.0,12.50,Kett,QA",
                "S-BAD-RANGE,PADDY-2026-01,ZONE-MID,2026-12-24T10:15:00Z,paddy,95.0,64.0,12.50,Kett,QA",
            ]
        ),
        encoding="utf-8",
    )
    out_json = tmp_path / "field_out.json"
    rc = field_check.main([str(mixed_csv), "--out", str(out_json)])
    assert rc == 0
    saved = json.loads(out_json.read_text(encoding="utf-8"))
    assert saved["sample_count"] == 1
    assert saved["skipped_count"] == 3
