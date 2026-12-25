"""CLI ESP32 Hardware Telemetry Simulator for Smart Storage Guardian.

Sends realistic 3-zone HTTP POST frames (matching `backend/esp32_http_snippet.ino`)
to `http://127.0.0.1:8000/api/readings` (or `/api/device/readings` with `X-Device-API-Key`).

Examples:
    python -m backend.test_esp32_sender --scenario humidity_creep --steps 12 --interval 0.5
    python -m backend.test_esp32_sender --endpoint http://127.0.0.1:8000/api/device/readings --api-key MYKEY
"""

from __future__ import annotations

import argparse
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv

ENV_PATH = Path(__file__).resolve().parent / ".env"
if ENV_PATH.exists():
    load_dotenv(dotenv_path=ENV_PATH, override=False)

ZONES = (
    ("ZONE-UPPER", "ESP32-HW-U1", 28.6, 61.5, 435.0),
    ("ZONE-MID", "ESP32-HW-M1", 27.9, 63.0, 455.0),
    ("ZONE-LOWER", "ESP32-HW-L1", 27.1, 65.0, 470.0),
)


def _utc_now_z() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def build_frame(scenario: str, step: int, seq_base: int) -> list[dict[str, Any]]:
    ts = _utc_now_z()
    progress = min(1.0, (step + 1) / 12.0)
    batch: list[dict[str, Any]] = []

    for zone_id, sensor_id, base_t, base_rh, base_gas in ZONES:
        temp_c: float | None = round(base_t + 0.15 * (step % 3), 2)
        rh_pct: float | None = round(base_rh + 0.2 * (step % 3), 2)
        probe_c: float | None = round(float(temp_c) + 0.35, 2)
        gas_ppm: float | None = round(base_gas + step * 1.5, 1)
        status = "ok"

        if scenario == "humidity_creep" and zone_id == "ZONE-LOWER":
            rh_pct = round(min(92.0, 68.5 + progress * 16.5), 2)
            temp_c = round(28.5 + progress * 1.4, 2)
            probe_c = round(float(temp_c) + 0.5, 2)
            gas_ppm = round(480.0 + progress * 190.0, 1)
        elif scenario == "hotspot_mid" and zone_id == "ZONE-MID":
            temp_c = round(31.0 + progress * 6.5, 2)
            probe_c = round(float(temp_c) + 3.2, 2)
            rh_pct = round(67.0 + progress * 6.0, 2)
            gas_ppm = round(540.0 + progress * 310.0, 1)
        elif scenario == "sensor_disconnect" and zone_id == "ZONE-MID" and step >= 2:
            temp_c, rh_pct, probe_c, gas_ppm, status = None, None, None, None, "offline"

        batch.append(
            {
                "seq_id": seq_base + step + 1,
                "warehouse_id": "TS-DEMO-01",
                "zone_id": zone_id,
                "batch_id": "PADDY-2026-01",
                "sensor_id": sensor_id,
                "timestamp": ts,
                "temperature_c": temp_c,
                "humidity_pct": rh_pct,
                "grain_probe_temp_c": probe_c,
                "gas_proxy_ppm": gas_ppm,
                "grain_moisture_measured": None,
                "source_mode": "esp32_hardware",
                "buffered_offline": False,
                "sensor_status": status,
            }
        )
    return batch


def main() -> None:
    parser = argparse.ArgumentParser(description="Send simulated ESP32 readings to Smart Storage Guardian API.")
    parser.add_argument("--endpoint", default="http://127.0.0.1:8000/api/readings", help="Target POST endpoint")
    parser.add_argument(
        "--scenario",
        choices=("normal", "humidity_creep", "hotspot_mid", "sensor_disconnect"),
        default="normal",
        help="Telemetry scenario to stream",
    )
    parser.add_argument("--steps", type=int, default=8, help="Number of 3-zone cycles to send")
    parser.add_argument("--interval", type=float, default=0.5, help="Delay between cycles in seconds")
    parser.add_argument(
        "--api-key",
        default=os.getenv("DEVICE_API_KEY", ""),
        help="Optional X-Device-API-Key header for /api/device/readings",
    )
    args = parser.parse_args()
    if args.steps < 1:
        parser.error("--steps must be >= 1")
    if args.interval < 0:
        parser.error("--interval must be >= 0")

    headers = {"Content-Type": "application/json"}
    if args.api_key:
        headers["X-Device-API-Key"] = args.api_key

    # Monotonic epoch offset fitting comfortably in signed 32-bit int without modulo wrap.
    seq_base = max(1, int(time.time()) - 1_700_000_000)
    print(f"Streaming {args.steps} cycles ({args.scenario}) -> {args.endpoint}")

    with httpx.Client(timeout=10.0, trust_env=False) as client:
        for step in range(args.steps):
            frames = build_frame(args.scenario, step, seq_base)
            resp = client.post(args.endpoint, json=frames, headers=headers)
            resp.raise_for_status()
            body = resp.json()
            summary = ", ".join(
                f"{item['reading']['zone_id']}={item['risk']['risk_level']}"
                for item in body.get("results", [])
            )
            twin = (body.get("results") or [{}])[-1].get("risk", {}).get("hardware_twin", {})
            print(
                f"[step {step + 1}/{args.steps}] HTTP {resp.status_code} | "
                f"accepted={body.get('accepted')} dup_skipped={body.get('duplicates_skipped')} | "
                f"{summary} | twin={twin}"
            )
            if step + 1 < args.steps:
                time.sleep(args.interval)


if __name__ == "__main__":
    main()
