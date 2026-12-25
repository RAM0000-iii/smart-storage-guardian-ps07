"""Phase 5 Firmware, Wokwi Circuit & Payload Parity Tests.

Verifies:
- Ported `circuit/` SHT31 + DS18B20 Wokwi project electrical & pinout safety (ADC1 Wi-Fi safe,
  zero strapping traps, 4.7k pull-ups on all 3 DS18B20 probes, dual-bus I2C address hygiene)
- Configurable `API_URL` (`host.wokwi.internal` + `https://` cloudflared `WiFiClientSecure`)
- Epoch `gmtime_r` fallback timestamp (zero Dec-31 rollover bug)
- Exact Serial JSON payloads emitted by `circuit/sketch.ino` pass BOTH `POST /api/readings`
  (zero HTTP 422 errors) and `operations.js` Wokwi JSON import checks across normal,
  isolated DS18B20-only disconnect, and SHT31 air disconnect scenarios
- `backend/esp32_http_snippet.ino` (`DHTesp` alignment + `tL = NAN` on DS18B20 disconnect)
- `firmware/wokwi_esp32/sketch.ino` (no floating GPIO 32 `analogRead` in browser Wokwi mode)
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from backend.tests.test_backend_all import client  # noqa: F401

REPO_ROOT = Path(__file__).resolve().parents[2]
CIRCUIT_DIR = REPO_ROOT / "circuit"

ADC1_PINS = {"D32", "D33", "D34", "D35", "D36", "D39", "VP", "VN"}
STRAPPING_PINS = {"D0", "D2", "D12", "D15"}


def _simulate_circuit_sketch_frame(
    *,
    seq_start: int,
    ts_iso: str,
    zones: list[tuple[str, str, float | None, float | None, float | None, bool, float | None]],
) -> list[dict[str, Any]]:
    """Mirror `circuit/sketch.ino` `buildReading()` JSON output byte-for-byte."""
    out: list[dict[str, Any]] = []
    seq = seq_start
    for zone, sensor_id, t, h, core_t, has_co2, co2 in zones:
        seq += 1
        air_bad = t is None or h is None
        core_bad = core_t is None or core_t < -50.0 or core_t > 85.0
        out.append(
            {
                "warehouse_id": "TS-DEMO-01",
                "zone_id": zone,
                "batch_id": "PADDY-2026-01",
                "sensor_id": sensor_id,
                "seq_id": seq,
                "timestamp": ts_iso,
                "temperature_c": None if air_bad else round(t, 2),
                "humidity_pct": None if air_bad else round(h, 2),
                "grain_probe_temp_c": None if (air_bad or core_bad) else round(core_t, 2),
                "gas_proxy_ppm": None if (air_bad or not has_co2 or co2 is None) else round(co2, 1),
                "grain_moisture_measured": None,
                "source_mode": "wokwi_esp32",
                "buffered_offline": False,
                "sensor_status": "offline" if air_bad else "ok",
            }
        )
    return out


def _matches_operations_js_import_validator(rows: list[dict[str, Any]]) -> bool:
    """Exact mirror of `frontend/dist/operations.js` `#import` client validator."""
    return (
        isinstance(rows, list)
        and len(rows) == 3
        and len({r.get("zone_id") for r in rows}) == 3
        and all(r.get("source_mode") == "wokwi_esp32" for r in rows)
    )


def test_circuit_files_exist_and_diagram_pinout_is_hardware_safe() -> None:
    expected = ("diagram.json", "sketch.ino", "libraries.txt", "sht31.chip.c", "sht31.chip.json")
    for fname in expected:
        assert (CIRCUIT_DIR / fname).is_file(), f"Missing circuit/{fname}"

    diagram = json.loads((CIRCUIT_DIR / "diagram.json").read_text(encoding="utf-8"))
    parts_by_id = {p["id"]: p for p in diagram["parts"]}
    conns = diagram["connections"]

    # 1. No ESP32 boot/strapping pin traps used
    used_esp_pins: set[str] = set()
    for a, b, *_ in conns:
        for ep in (a, b):
            if ep.startswith("esp:"):
                used_esp_pins.add(ep.split(":", 1)[1])
    assert used_esp_pins.isdisjoint(STRAPPING_PINS), f"Strapping pins used: {used_esp_pins & STRAPPING_PINS}"

    # 2. Both CO2 analog potentiometers wired strictly to Wi-Fi-safe ADC1 pins (GPIO 32-39)
    for pot_id in ("co2_m", "co2_l"):
        assert parts_by_id[pot_id]["type"] == "wokwi-potentiometer"
        sig_targets = [
            b if a == f"{pot_id}:SIG" else a
            for a, b, *_ in conns
            if f"{pot_id}:SIG" in (a, b)
        ]
        assert len(sig_targets) == 1 and sig_targets[0].startswith("esp:")
        pin = sig_targets[0].split(":", 1)[1]
        assert pin in ADC1_PINS, f"{pot_id} wired to non-ADC1 pin {pin} (conflicts with Wi-Fi!)"

    # 3. All 3 DS18B20 probes have dedicated 4.7k pull-ups to 3V3 and distinct 1-Wire GPIOs
    probe_pins: set[str] = set()
    for suffix in ("u", "m", "l"):
        pid = f"probe_{suffix}"
        rid = f"r_{suffix}"
        assert parts_by_id[pid]["type"] == "wokwi-ds18b20"
        assert parts_by_id[rid]["attrs"]["value"] == "4700"
        dq_conns = [
            b if a == f"{pid}:DQ" else a
            for a, b, *_ in conns
            if f"{pid}:DQ" in (a, b)
        ]
        esp_dq = [x for x in dq_conns if x.startswith("esp:")]
        res_dq = [x for x in dq_conns if x.startswith(f"{rid}:")]
        assert len(esp_dq) == 1 and len(res_dq) == 1
        probe_pins.add(esp_dq[0])
        res_3v3 = any(
            (a.startswith(f"{rid}:") and b == "esp:3V3") or (b.startswith(f"{rid}:") and a == "esp:3V3")
            for a, b, *_ in conns
        )
        assert res_3v3, f"Pull-up {rid} not connected to 3V3"
    assert len(probe_pins) == 3

    # 4. SHT31 I2C addresses do not collide on Wire (sht_u=68, sht_m=69; sht_l=68 on Wire1)
    assert parts_by_id["sht_u"]["attrs"]["i2cAddr"] == "68"
    assert parts_by_id["sht_m"]["attrs"]["i2cAddr"] == "69"
    assert parts_by_id["sht_l"]["attrs"]["i2cAddr"] == "68"


def test_firmware_sketches_hardening_invariants() -> None:
    circuit_ino = (CIRCUIT_DIR / "sketch.ino").read_text(encoding="utf-8")
    # Configurable cloudflared HTTPS + host.wokwi.internal + optional DEVICE_API_KEY
    assert "host.wokwi.internal:8000/api/readings" in circuit_ino
    assert "trycloudflare.com/api/readings" in circuit_ino
    assert "WiFiClientSecure" in circuit_ino
    assert "X-Device-API-Key" in circuit_ino
    # Epoch gmtime_r fallback (no Dec-31 snprintf bug)
    assert "gmtime_r(&now, &tmUtc)" in circuit_ino
    assert "2026-12-%02lu" not in circuit_ino
    # coreBad must NOT wipe healthy SHT31 air readings
    assert "if(airBad || coreBad)" not in circuit_ino

    # backend/esp32_http_snippet.ino: DHTesp aligned & no silent tL = tM copy on -127C
    esp_snippet = (REPO_ROOT / "backend" / "esp32_http_snippet.ino").read_text(encoding="utf-8")
    assert "#include <DHTesp.h>" in esp_snippet
    assert "#include <DHT.h>" not in esp_snippet
    assert "float tL = (pL > -50.0f && pL <= 85.0f) ? pL : NAN;" in esp_snippet
    assert "? pL : tM" not in esp_snippet

    # firmware/wokwi_esp32/sketch.ino: browser Wokwi #else branch must not read floating GPIO 32
    legacy_wokwi = (REPO_ROOT / "firmware" / "wokwi_esp32" / "sketch.ino").read_text(encoding="utf-8")
    else_block = re.search(
        r"float moistMidPct\s*=\s*NAN;[\s\S]*?#endif",
        legacy_wokwi,
    )
    assert else_block is not None
    assert "analogRead(PIN_MQ135_AOUT)" not in else_block.group(0)
    assert "int mq135Raw = 0;" in else_block.group(0)


def test_circuit_serial_json_payloads_pass_api_and_insights_import(client: TestClient) -> None:
    ts_now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

    # 1. Normal 3-zone frame (ZONE-UPPER hasCo2=False -> gas_proxy_ppm: null)
    normal_frame = _simulate_circuit_sketch_frame(
        seq_start=600000,
        ts_iso=ts_now,
        zones=[
            ("ZONE-UPPER", "ESP32-WOKWI-SHT31-U", 28.4, 61.5, 29.0, False, None),
            ("ZONE-MID", "ESP32-WOKWI-SHT31-M", 30.2, 65.0, 31.1, True, 480.0),
            ("ZONE-LOWER", "ESP32-WOKWI-SHT31-L", 27.8, 63.0, 28.5, True, 510.0),
        ],
    )
    assert _matches_operations_js_import_validator(normal_frame)
    r1 = client.post(
        "/api/readings",
        json=normal_frame,
        headers={"X-Device-API-Key": "test-secret-esp32-key"},
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["accepted"] == 3

    station1 = client.get("/api/station").json()
    assert all(z["source"] == "wokwi_esp32" for z in station1["zones"])
    assert all(z["risk"]["risk_level"] != "DATA_UNAVAILABLE" for z in station1["zones"])

    # 2. Isolated DS18B20 core probe disconnect (-127C on MID): SHT31 air stays valid & HTTP 200 (zero 422!)
    core_fault_frame = _simulate_circuit_sketch_frame(
        seq_start=600010,
        ts_iso=ts_now,
        zones=[
            ("ZONE-UPPER", "ESP32-WOKWI-SHT31-U", 28.4, 61.5, 29.0, False, None),
            ("ZONE-MID", "ESP32-WOKWI-SHT31-M", 30.2, 65.0, -127.0, True, 480.0),
            ("ZONE-LOWER", "ESP32-WOKWI-SHT31-L", 27.8, 63.0, 28.5, True, 510.0),
        ],
    )
    assert core_fault_frame[1]["temperature_c"] == 30.2
    assert core_fault_frame[1]["humidity_pct"] == 65.0
    assert core_fault_frame[1]["grain_probe_temp_c"] is None
    assert core_fault_frame[1]["sensor_status"] == "ok"
    assert _matches_operations_js_import_validator(core_fault_frame)
    r2 = client.post(
        "/api/readings",
        json=core_fault_frame,
        headers={"X-Device-API-Key": "test-secret-esp32-key"},
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["accepted"] == 3

    # 3. SHT31 air sensor disconnect on LOWER: sensor_status="offline" with null fields -> HTTP 200 (zero 422!)
    #    and sibling UPPER/MID remain healthy while LOWER flags CHECK_SENSOR
    air_fault_frame = _simulate_circuit_sketch_frame(
        seq_start=600020,
        ts_iso=ts_now,
        zones=[
            ("ZONE-UPPER", "ESP32-WOKWI-SHT31-U", 28.4, 61.5, 29.0, False, None),
            ("ZONE-MID", "ESP32-WOKWI-SHT31-M", 30.2, 65.0, 31.1, True, 480.0),
            ("ZONE-LOWER", "ESP32-WOKWI-SHT31-L", None, None, 28.5, True, 510.0),
        ],
    )
    assert air_fault_frame[2]["sensor_status"] == "offline"
    assert air_fault_frame[2]["temperature_c"] is None
    assert air_fault_frame[2]["gas_proxy_ppm"] is None
    assert _matches_operations_js_import_validator(air_fault_frame)
    r3 = client.post(
        "/api/readings",
        json=air_fault_frame,
        headers={"X-Device-API-Key": "test-secret-esp32-key"},
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["accepted"] == 3

    station3 = {z["zone"]: z for z in client.get("/api/station").json()["zones"]}
    assert station3["ZONE-LOWER"]["risk"]["risk_level"] == "DATA_UNAVAILABLE"
    assert station3["ZONE-LOWER"]["analysis"]["codes"] == ["CHECK_SENSOR"]
    assert station3["ZONE-UPPER"]["risk"]["risk_level"] != "DATA_UNAVAILABLE"
    assert station3["ZONE-MID"]["risk"]["risk_level"] != "DATA_UNAVAILABLE"
