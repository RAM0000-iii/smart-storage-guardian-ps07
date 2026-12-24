"""Comprehensive Pytest Verification Suite for Smart Storage Guardian (Member 1).

Verifies all 6 mandatory engineering & scientific honesty gates:
1. All 9 deterministic scenarios + contract_example.json validate against Pydantic v2.
2. Per-sensor `seq_id` persists across restarts and never resets to 1.
3. Offline outages buffer to SQLite (up to 5,000-row ring cap), retain on HTTP 503/timeout,
   and replay in strict FIFO order with `buffered_offline: true` and ZERO duplicates.
4. Sensor disconnect emits `null` numeric values + `sensor_status: "offline"` (never 0.0).
5. 14-day CSV export completes cleanly with monotonic UTC 'Z' timestamps and all labels.
6. `firmware/wokwi_esp32/diagram.json`, `libraries.txt`, and `sketch.ino` pass static
   pin, resistor, and telemetry contract checks.
"""

from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from edge_sim.buffer import DEFAULT_MAX_ROWS, OfflineRingBuffer
from edge_sim.generator import (
    CSV_BENCHMARK_COLUMNS,
    SiloTelemetryGenerator,
    compute_dew_point_c,
    export_benchmark_csv,
)
from edge_sim.runner import run_stream
from edge_sim.schema import (
    CONTRACT_FIELDS,
    SCENARIO_NAMES,
    SensorReading,
    export_contract_example,
)
from edge_sim.tests.mock_receiver import MockTelemetryServer

REPO_ROOT = Path(__file__).resolve().parents[2]
WOKWI_DIR = REPO_ROOT / "firmware" / "wokwi_esp32"


# ============================================================================
# GATE 1: Frozen Telemetry Contract & All 9 Scenarios
# ============================================================================


def test_contract_example_json_matches_frozen_schema(tmp_path: Path) -> None:
    out_file = tmp_path / "contract_example.json"
    export_contract_example(out_file)

    raw_text = out_file.read_text(encoding="utf-8")
    raw_obj = json.loads(raw_text)
    assert tuple(raw_obj.keys()) == CONTRACT_FIELDS
    assert raw_obj["grain_moisture_measured"] is None
    assert raw_obj["timestamp"].endswith("Z")

    validated = SensorReading.model_validate_json(raw_text)
    assert validated.seq_id == 1042
    assert validated.warehouse_id == "TS-DEMO-01"
    assert validated.zone_id == "ZONE-UPPER"
    assert validated.sensor_id == "VSIM-ESP32-U1"
    assert validated.sensor_status == "ok"


@pytest.mark.parametrize("scenario_name", SCENARIO_NAMES)
def test_every_scenario_emits_pydantic_valid_readings(scenario_name: str) -> None:
    gen = SiloTelemetryGenerator(scenario=scenario_name, seed=101)
    for cycle in gen.iter_cycles(25):
        assert len(cycle.items) == 3
        for item in cycle.items:
            json_str = item.reading.model_dump_json()
            reparsed = SensorReading.model_validate_json(json_str)
            assert reparsed == item.reading
            assert reparsed.grain_moisture_measured is None
            assert reparsed.timestamp.endswith("Z")


def test_scenario_physics_hotspot_humidity_creep_transient_and_stuck() -> None:
    # 1. hotspot_mid: ZONE-MID must exceed ZONE-UPPER and ZONE-LOWER by > 4.0 C
    hotspot_gen = SiloTelemetryGenerator(scenario="hotspot_mid", seed=42)
    for cycle in hotspot_gen.iter_cycles(10):
        by_zone = {it.reading.zone_id: it.reading for it in cycle.items}
        t_mid = by_zone["ZONE-MID"].temperature_c
        t_up = by_zone["ZONE-UPPER"].temperature_c
        t_low = by_zone["ZONE-LOWER"].temperature_c
        assert t_mid is not None and t_up is not None and t_low is not None
        assert (t_mid - t_up) > 4.0
        assert (t_mid - t_low) > 4.0

    # 2. transient_spikes: exactly 20 brief door-opening gusts over 60 cycles
    gust_gen = SiloTelemetryGenerator(scenario="transient_spikes", seed=42)
    gust_cycles = [
        c.cycle_index
        for c in gust_gen.iter_cycles(60)
        if any(it.scenario_label == "transient_spikes" for it in c.items)
    ]
    assert len(gust_cycles) == 20

    # 3. humidity_creep: dew-point margin shrinks significantly over 24 cycles
    creep_gen = SiloTelemetryGenerator(scenario="humidity_creep", seed=42)
    creep_cycles = list(creep_gen.iter_cycles(24))
    first_low = creep_cycles[0].items[2].reading
    last_low = creep_cycles[-1].items[2].reading
    assert first_low.temperature_c is not None and first_low.humidity_pct is not None
    assert last_low.temperature_c is not None and last_low.humidity_pct is not None
    margin_start = first_low.temperature_c - compute_dew_point_c(
        first_low.temperature_c, first_low.humidity_pct
    )
    margin_end = last_low.temperature_c - compute_dew_point_c(
        last_low.temperature_c, last_low.humidity_pct
    )
    assert last_low.humidity_pct > first_low.humidity_pct + 15.0
    assert margin_end < margin_start - 3.0

    # 4. sensor_stuck: ZONE-UPPER repeats identical frozen floats across all cycles
    stuck_gen = SiloTelemetryGenerator(scenario="sensor_stuck", seed=42)
    upper_readings = [c.items[0].reading for c in stuck_gen.iter_cycles(8)]
    first_tuple = (
        upper_readings[0].temperature_c,
        upper_readings[0].humidity_pct,
        upper_readings[0].gas_proxy_ppm,
    )
    assert first_tuple[0] is not None and first_tuple[0] != 0.0
    for r in upper_readings:
        assert r.sensor_status == "stuck"
        assert (r.temperature_c, r.humidity_pct, r.gas_proxy_ppm) == first_tuple


def test_schema_rejects_invalid_timestamps_extra_fields_and_fake_grain_moisture() -> None:
    base = {
        "seq_id": 1,
        "warehouse_id": "TS-DEMO-01",
        "zone_id": "ZONE-UPPER",
        "batch_id": "PADDY-2026-01",
        "sensor_id": "VSIM-ESP32-U1",
        "timestamp": "2026-12-16T15:30:00Z",
        "temperature_c": 28.0,
        "humidity_pct": 62.0,
        "gas_proxy_ppm": 440.0,
        "grain_moisture_measured": None,
        "source_mode": "virtual_silo",
        "buffered_offline": False,
        "sensor_status": "ok",
    }

    # Extra field forbidden
    with pytest.raises(ValidationError):
        SensorReading.model_validate({**base, "aflatoxin_ppb": 12.5})

    # Non-'Z' timestamp forbidden
    with pytest.raises(ValidationError):
        SensorReading.model_validate({**base, "timestamp": "2026-12-16T15:30:00+05:30"})

    # Scientific honesty: virtual_silo cannot claim measured grain moisture
    with pytest.raises(ValidationError):
        SensorReading.model_validate({**base, "grain_moisture_measured": 14.2})

    # Implausible temperature cannot pretend sensor_status == "ok"
    with pytest.raises(ValidationError):
        SensorReading.model_validate({**base, "temperature_c": 145.0, "sensor_status": "ok"})


# ============================================================================
# GATE 2: Persistent Per-Sensor seq_id Across Restarts
# ============================================================================


def test_seq_id_persists_across_runner_restarts(tmp_path: Path) -> None:
    db_file = tmp_path / "persist_seq.db"
    dry_log = tmp_path / "dry.jsonl"

    # First process run: 4 cycles
    stats_1 = run_stream(
        mode="dry-run",
        scenario="normal",
        interval=0.0,
        cycles=4,
        db_path=db_file,
        log_path=dry_log,
        enable_hotkeys=False,
    )
    assert stats_1.cycles_completed == 4

    # Simulate complete process restart against same SQLite DB: 3 more cycles
    stats_2 = run_stream(
        mode="dry-run",
        scenario="normal",
        interval=0.0,
        cycles=3,
        db_path=db_file,
        log_path=dry_log,
        enable_hotkeys=False,
    )
    assert stats_2.cycles_completed == 3

    lines = dry_log.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == (4 + 3) * 3

    per_sensor_seqs: dict[str, list[int]] = {}
    for line in lines:
        reading = SensorReading.model_validate_json(line)
        per_sensor_seqs.setdefault(reading.sensor_id, []).append(reading.seq_id)

    for sensor_id, seq_list in per_sensor_seqs.items():
        assert seq_list == [1, 2, 3, 4, 5, 6, 7], f"{sensor_id} reset or skipped seq_id: {seq_list}"


# ============================================================================
# GATE 3: Offline SQLite Outage Buffering, 503 Retention, 409 ACK & Zero-Dup FIFO
# ============================================================================


def test_offline_outage_retains_on_503_timeout_and_flushes_fifo_zero_duplicates(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "live_outage.db"

    with MockTelemetryServer() as server:
        # Phase 1: 3 cycles healthy online (9 readings, buffered_offline=False)
        s1 = run_stream(
            mode="live",
            url=server.readings_url,
            scenario="normal",
            interval=0.0,
            cycles=3,
            db_path=db_file,
            enable_hotkeys=False,
        )
        assert s1.sent_live_2xx == 9
        assert s1.remaining_buffered == 0
        assert len(server.state.received_readings) == 9

        # Phase 2: Backend enters HTTP 503 outage for 4 cycles (12 readings must stay in SQLite)
        server.simulate_outage = True
        s2 = run_stream(
            mode="live",
            url=server.readings_url,
            scenario="hotspot_mid",
            interval=0.0,
            cycles=4,
            db_path=db_file,
            enable_hotkeys=False,
        )
        assert s2.sent_live_2xx == 0
        assert s2.remaining_buffered == 12
        assert server.state.outage_503_count >= 1
        assert len(server.state.received_readings) == 9  # Unchanged during outage

        # Verify timeout exception ALSO retains all 12 rows untouched
        with OfflineRingBuffer(db_path=db_file) as buf:
            def _timeout_sender(_r: SensorReading) -> int:
                raise httpx.ReadTimeout("Simulated socket read timeout")

            timeout_flush = buf.flush(_timeout_sender)
            assert timeout_flush.remaining == 12
            assert buf.count() == 12

        # Phase 3: Backend recovers! Run 3 more live cycles -> 12 buffered replay first + 9 fresh = 30 total
        server.simulate_outage = False
        s3 = run_stream(
            mode="live",
            url=server.readings_url,
            scenario="normal",
            interval=0.0,
            cycles=3,
            db_path=db_file,
            enable_hotkeys=False,
        )
        assert s3.replayed_buffered_2xx == 12
        assert s3.sent_live_2xx == 9
        assert s3.remaining_buffered == 0

        received = server.state.received_readings
        assert len(received) == 30
        assert server.state.invalid_422_count == 0
        assert server.state.duplicate_409_count == 0

        # Verify exact FIFO per-sensor seq_id 1..10 and buffered_offline flags
        by_sensor: dict[str, list[SensorReading]] = {}
        for r in received:
            by_sensor.setdefault(r.sensor_id, []).append(r)

        assert len(by_sensor) == 3
        for sensor_id, readings in by_sensor.items():
            assert [r.seq_id for r in readings] == list(range(1, 11)), f"Out-of-order FIFO for {sensor_id}"
            # seq 1..3 were live, seq 4..7 were replayed from SQLite, seq 8..10 were live
            assert [r.buffered_offline for r in readings[:3]] == [False, False, False]
            assert [r.buffered_offline for r in readings[3:7]] == [True, True, True, True]
            assert [r.buffered_offline for r in readings[7:]] == [False, False, False]


def test_duplicate_409_is_acked_atomically_and_cli_outage_flags_work(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "dup_and_flag.db"

    with MockTelemetryServer() as server:
        # 1. Test --simulate-outage-after 2 --outage-duration 3 across 7 cycles (21 readings)
        stats = run_stream(
            mode="live",
            url=server.readings_url,
            scenario="normal",
            interval=0.0,
            cycles=7,
            db_path=db_file,
            simulate_outage_after=2,
            outage_duration=3,
            enable_hotkeys=False,
        )
        assert stats.enqueued_offline == 9  # 3 outage cycles * 3 zones
        assert stats.replayed_buffered_2xx == 9
        assert stats.sent_live_2xx == 12  # 4 online cycles * 3 zones
        assert stats.remaining_buffered == 0
        assert len(server.state.received_readings) == 21

        # 2. Simulate lost ACK: re-enqueue an already-delivered reading -> backend returns 409 -> buffer ACKs & deletes
        already_delivered = server.state.received_readings[0]
        with OfflineRingBuffer(db_path=db_file) as buf:
            assert DEFAULT_MAX_ROWS == 5000
            buf.enqueue(already_delivered)
            assert buf.count() == 1

            with httpx.Client(timeout=5.0, trust_env=False) as client:
                flush_res = buf.flush(
                    lambda r: client.post(server.readings_url, json=r.model_dump(mode="json")).status_code
                )
            assert flush_res.acked_409_duplicate == 1
            assert flush_res.remaining == 0
            assert buf.count() == 0
            assert server.state.duplicate_409_count == 1
            # Server still holds exact 21 unique readings (zero duplicates ingested!)
            assert len(server.state.received_readings) == 21


def test_sqlite_ring_buffer_cap_evicts_oldest_fifo_rows(tmp_path: Path) -> None:
    db_file = tmp_path / "ring_cap.db"
    gen = SiloTelemetryGenerator(scenario="normal", seed=7)

    with OfflineRingBuffer(db_path=db_file, max_rows=15) as buf:
        all_emitted: list[SensorReading] = []
        for cycle in gen.iter_cycles(8):  # 24 readings > max_rows=15
            for item in cycle.items:
                all_emitted.append(item.reading)
                buf.enqueue(item.reading)

        assert buf.count() == 15
        assert buf.evicted_total == 9
        queued = buf.peek_fifo(limit=20)
        # Oldest 9 evicted; newest 15 retained in exact FIFO order
        expected_pairs = [(r.sensor_id, r.seq_id) for r in all_emitted[-15:]]
        actual_pairs = [(q.reading.sensor_id, q.reading.seq_id) for q in queued]
        assert actual_pairs == expected_pairs


# ============================================================================
# GATE 4: Sensor Disconnect Scientific Honesty (Nulls + "offline", Never 0.0)
# ============================================================================


def test_sensor_disconnect_emits_nulls_and_offline_never_fake_zeros() -> None:
    gen = SiloTelemetryGenerator(scenario="sensor_disconnect", seed=42)
    for cycle in gen.iter_cycles(10):
        by_zone = {it.reading.zone_id: it.reading for it in cycle.items}
        mid = by_zone["ZONE-MID"]
        assert mid.sensor_status == "offline"
        assert mid.temperature_c is None
        assert mid.humidity_pct is None
        assert mid.gas_proxy_ppm is None
        assert mid.grain_moisture_measured is None

        raw_dict = json.loads(mid.model_dump_json())
        assert raw_dict["temperature_c"] is None
        assert raw_dict["humidity_pct"] is None
        assert raw_dict["gas_proxy_ppm"] is None
        assert raw_dict["sensor_status"] == "offline"

        # Healthy sibling zones stay "ok" with real readings
        for healthy_zone in ("ZONE-UPPER", "ZONE-LOWER"):
            sibling = by_zone[healthy_zone]
            assert sibling.sensor_status == "ok"
            assert sibling.temperature_c is not None and sibling.temperature_c > 15.0
            assert sibling.humidity_pct is not None and sibling.humidity_pct > 30.0

    # Schema MUST reject fake 0.0 values when sensor_status == "offline"
    with pytest.raises(ValidationError):
        SensorReading(
            seq_id=1,
            warehouse_id="TS-DEMO-01",
            zone_id="ZONE-MID",
            batch_id="PADDY-2026-01",
            sensor_id="VSIM-ESP32-M1",
            timestamp="2026-12-16T15:30:00Z",
            temperature_c=0.0,
            humidity_pct=0.0,
            gas_proxy_ppm=0.0,
            grain_moisture_measured=None,
            source_mode="virtual_silo",
            buffered_offline=False,
            sensor_status="offline",
        )


# ============================================================================
# GATE 5: 14-Day Benchmark CSV Export Completeness & Label Audit
# ============================================================================


def test_14day_csv_export_monotonic_timestamps_and_all_scenario_labels(
    tmp_path: Path,
) -> None:
    csv_path = tmp_path / "benchmark_14day.csv"
    row_count = export_benchmark_csv(csv_path, days=14, step_seconds=300, seed=42)

    # 14 days * 288 five-minute intervals/day * 3 zones = 12,096 rows
    assert row_count == 12096
    assert csv_path.exists()

    seen_labels: set[str] = set()
    last_ts_per_sensor: dict[str, datetime] = {}
    last_seq_per_sensor: dict[str, int] = {}

    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        assert tuple(reader.fieldnames or ()) == CSV_BENCHMARK_COLUMNS

        parsed_rows = 0
        for row in reader:
            parsed_rows += 1
            label = row["scenario_label"]
            seen_labels.add(label)

            # Reconstruct typed dict and validate EVERY row against frozen Pydantic schema
            typed_payload = {
                "seq_id": int(row["seq_id"]),
                "warehouse_id": row["warehouse_id"],
                "zone_id": row["zone_id"],
                "batch_id": row["batch_id"],
                "sensor_id": row["sensor_id"],
                "timestamp": row["timestamp"],
                "temperature_c": float(row["temperature_c"]) if row["temperature_c"] != "" else None,
                "humidity_pct": float(row["humidity_pct"]) if row["humidity_pct"] != "" else None,
                "gas_proxy_ppm": float(row["gas_proxy_ppm"]) if row["gas_proxy_ppm"] != "" else None,
                "grain_moisture_measured": (
                    float(row["grain_moisture_measured"])
                    if row["grain_moisture_measured"] != ""
                    else None
                ),
                "source_mode": row["source_mode"],
                "buffered_offline": row["buffered_offline"].lower() == "true",
                "sensor_status": row["sensor_status"],
            }
            reading = SensorReading.model_validate(typed_payload)
            assert reading.timestamp.endswith("Z")
            assert reading.grain_moisture_measured is None

            ts_dt = datetime.fromisoformat(reading.timestamp[:-1] + "+00:00")
            prev_dt = last_ts_per_sensor.get(reading.sensor_id)
            if prev_dt is not None:
                assert ts_dt > prev_dt, f"Non-monotonic timestamp for {reading.sensor_id}"
            last_ts_per_sensor[reading.sensor_id] = ts_dt

            prev_seq = last_seq_per_sensor.get(reading.sensor_id, 0)
            assert reading.seq_id == prev_seq + 1
            last_seq_per_sensor[reading.sensor_id] = reading.seq_id

        assert parsed_rows == 12096

    expected_labels = {
        "normal",
        "transient_spikes",
        "humidity_creep",
        "hotspot_mid",
        "sensor_disconnect",
        "sensor_stuck",
        "sensor_implausible",
    }
    assert expected_labels.issubset(seen_labels)


# ============================================================================
# GATE 6: Wokwi ESP32 Diagram, Pin Safety, Series Resistors & Firmware Contract
# ============================================================================


def test_wokwi_diagram_json_pins_resistors_and_firmware_contract() -> None:
    diagram_path = WOKWI_DIR / "diagram.json"
    libraries_path = WOKWI_DIR / "libraries.txt"
    sketch_path = WOKWI_DIR / "sketch.ino"

    assert diagram_path.exists()
    assert libraries_path.exists()
    assert sketch_path.exists()

    diagram = json.loads(diagram_path.read_text(encoding="utf-8"))
    assert diagram["version"] == 1
    assert diagram["editor"] == "wokwi"

    parts = diagram["parts"]
    connections = diagram["connections"]
    assert isinstance(parts, list) and len(parts) == 10
    assert isinstance(connections, list) and len(connections) >= 15

    part_by_id: dict[str, dict[str, object]] = {}
    type_counts: dict[str, int] = {}
    for p in parts:
        pid = str(p["id"])
        ptype = str(p["type"])
        assert pid not in part_by_id, f"Duplicate part id '{pid}'"
        part_by_id[pid] = p
        type_counts[ptype] = type_counts.get(ptype, 0) + 1

    assert type_counts == {
        "board-esp32-devkit-c-v4": 1,
        "wokwi-dht22": 3,
        "wokwi-led": 2,
        "wokwi-resistor": 2,
        "wokwi-buzzer": 1,
        "wokwi-pushbutton": 1,
    }

    # Safe ESP32 pins only (forbids input-only 34-39, flash 6-11, and strapping 0/2/5/12/15)
    forbidden_esp_pins = {
        "0", "2", "5", "6", "7", "8", "9", "10", "11", "12", "15",
        "34", "35", "36", "37", "38", "39",
    }
    valid_pins_by_type: dict[str, set[str]] = {
        "board-esp32-devkit-c-v4": {
            "3V3", "5V", "GND.1", "GND.2", "GND.3", "TX", "RX",
            "4", "13", "14", "16", "17", "18", "19", "21", "22", "23",
            "25", "26", "27", "32", "33",
        },
        "wokwi-dht22": {"VCC", "SDA", "NC", "GND"},
        "wokwi-led": {"A", "C"},
        "wokwi-resistor": {"1", "2"},
        "wokwi-buzzer": {"1", "2"},
        "wokwi-pushbutton": {"1.l", "1.r", "2.l", "2.r"},
    }

    adjacency: dict[str, set[str]] = {}
    for conn in connections:
        assert isinstance(conn, list) and len(conn) == 4
        ep_a, ep_b = str(conn[0]), str(conn[1])
        for ep in (ep_a, ep_b):
            assert ":" in ep, f"Invalid endpoint syntax '{ep}'"
            comp_id, pin_name = ep.split(":", 1)
            if comp_id == "$serialMonitor":
                assert pin_name in {"RX", "TX"}
                continue
            assert comp_id in part_by_id, f"Unknown component '{comp_id}' in diagram.json"
            comp_type = str(part_by_id[comp_id]["type"])
            if comp_type == "board-esp32-devkit-c-v4":
                assert pin_name not in forbidden_esp_pins, f"Unsafe ESP32 GPIO used: {pin_name}"
            assert pin_name in valid_pins_by_type[comp_type], (
                f"Invalid pin '{pin_name}' on component '{comp_id}' ({comp_type})"
            )

        adjacency.setdefault(ep_a, set()).add(ep_b)
        adjacency.setdefault(ep_b, set()).add(ep_a)

    # Verify every LED has a 220-ohm series resistor on its Anode (:A) and GND on Cathode (:C)
    led_ids = [pid for pid, p in part_by_id.items() if p["type"] == "wokwi-led"]
    for led_id in led_ids:
        anode_neighbors = adjacency.get(f"{led_id}:A", set())
        cathode_neighbors = adjacency.get(f"{led_id}:C", set())
        assert len(anode_neighbors) == 1, f"{led_id}:A must connect to exactly 1 resistor pin"
        res_ep = next(iter(anode_neighbors))
        res_id, res_pin = res_ep.split(":", 1)
        res_part = part_by_id[res_id]
        assert res_part["type"] == "wokwi-resistor", f"{led_id}:A is missing a series resistor!"
        assert res_part["attrs"]["value"] == "220"  # type: ignore[index]

        other_res_pin = "1" if res_pin == "2" else "2"
        gpio_neighbors = adjacency.get(f"{res_id}:{other_res_pin}", set())
        assert any(n.startswith("esp:") for n in gpio_neighbors), (
            f"Series resistor {res_id} for {led_id} is not wired to an ESP32 GPIO"
        )
        assert any(n.startswith("esp:GND.") for n in cathode_neighbors), (
            f"{led_id}:C is not wired to ESP32 GND"
        )

    # Verify libraries.txt exact Wokwi names
    libs = [
        ln.strip()
        for ln in libraries_path.read_text(encoding="utf-8").splitlines()
        if ln.strip()
    ]
    assert "DHT sensor library for ESPx" in libs
    assert "ArduinoJson" in libs

    # Verify sketch.ino contract compliance
    sketch_src = sketch_path.read_text(encoding="utf-8")
    assert "Serial.begin(115200)" in sketch_src
    assert "JsonDocument doc" in sketch_src
    assert "isnan(" in sketch_src
    assert "nullptr" in sketch_src
    assert "http://localhost:8000" not in sketch_src.split("*/", 1)[-1]
    for required_field in CONTRACT_FIELDS:
        assert f'"{required_field}"' in sketch_src, f"sketch.ino missing JSON key '{required_field}'"

