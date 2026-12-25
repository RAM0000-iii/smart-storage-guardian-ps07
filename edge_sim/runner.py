"""CLI Entry Point (`python -m edge_sim.runner`) for Smart Storage Guardian Edge Simulator.

Supports:
- 14-day labeled CSV benchmark export for Member 2 (`--export-csv`)
- 100% offline JSONL dry-run mode (`--mode dry-run`)
- Live HTTP streaming with crash-safe SQLite offline ring buffering & FIFO replay (`--mode live`)
- Deterministic or interactive live Wi-Fi outage simulation (`--simulate-outage-after` / `[O]` hotkey)
"""

from __future__ import annotations

import argparse
import ipaddress
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence
from urllib.parse import urlparse

import httpx

from edge_sim.buffer import ACK_HTTP_STATUS_CODES, DEFAULT_DB_PATH, OfflineRingBuffer
from edge_sim.generator import SiloTelemetryGenerator, export_benchmark_csv
from edge_sim.schema import SCENARIO_NAMES, SensorReading, export_contract_example

PACKAGE_DIR = Path(__file__).resolve().parent
DEFAULT_DRY_RUN_LOG = PACKAGE_DIR / "logs" / "live_dry_run.jsonl"
DEFAULT_LIVE_URL = "http://127.0.0.1:8000/api/readings"


@dataclass
class RunnerStats:
    """Execution telemetry summary returned by `run_stream` for CLI and pytest checks."""

    cycles_completed: int = 0
    generated_readings: int = 0
    dry_run_logged: int = 0
    sent_live_2xx: int = 0
    replayed_buffered_2xx: int = 0
    acked_duplicates_409: int = 0
    enqueued_offline: int = 0
    remaining_buffered: int = 0


def _poll_windows_hotkey() -> str | None:
    """Non-blocking single-keypress check on Windows interactive consoles."""
    if sys.platform != "win32":
        return None
    try:
        if not sys.stdin or not sys.stdin.isatty():
            return None
        import msvcrt

        if msvcrt.kbhit():
            ch = msvcrt.getwch()
            return ch.lower()
    except Exception:
        return None
    return None


def _should_trust_env_proxy(target_url: str) -> bool:
    """Bypass Windows/system HTTP proxies for loopback and private LAN IoT endpoints."""
    host = (urlparse(target_url).hostname or "").strip().lower()
    if not host or host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
        return False
    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_loopback or ip_obj.is_private or ip_obj.is_link_local:
            return False
    except ValueError:
        pass
    return True


def _is_cycle_in_outage(
    cycle_index: int,
    *,
    scenario_transport_online: bool,
    manual_outage_active: bool,
    simulate_outage_after: int | None,
    outage_duration: int,
) -> bool:
    if manual_outage_active:
        return True
    if not scenario_transport_online:
        return True
    if simulate_outage_after is not None and outage_duration > 0:
        if simulate_outage_after <= cycle_index < (simulate_outage_after + outage_duration):
            return True
    return False


def run_stream(
    *,
    mode: str,
    scenario: str = "normal",
    url: str = DEFAULT_LIVE_URL,
    interval: float = 2.0,
    cycles: int = 0,
    seed: int = 42,
    db_path: Path = DEFAULT_DB_PATH,
    log_path: Path = DEFAULT_DRY_RUN_LOG,
    simulate_outage_after: int | None = None,
    outage_duration: int = 8,
    http_timeout: float = 5.0,
    enable_hotkeys: bool = True,
    max_buffer_rows: int = 5000,
    api_key: str = "",
) -> RunnerStats:
    """Execute `dry-run` or `live` telemetry streaming with persistent seq_id & SQLite queue."""
    if mode not in ("dry-run", "live"):
        raise ValueError(f"Unsupported mode '{mode}'. Choose 'dry-run' or 'live'.")
    if interval < 0:
        raise ValueError("interval must be >= 0.")
    if cycles < 0:
        raise ValueError("cycles must be >= 0.")
    if http_timeout <= 0:
        raise ValueError("http_timeout must be > 0.")
    if outage_duration < 0:
        raise ValueError("outage_duration must be >= 0.")

    stats = RunnerStats()
    manual_outage = False
    consecutive_failures = 0
    post_headers: dict[str, str] = {"Content-Type": "application/json"}
    clean_api_key = (api_key or "").strip()
    if clean_api_key:
        post_headers["X-Device-API-Key"] = clean_api_key

    if mode == "dry-run":
        log_path.parent.mkdir(parents=True, exist_ok=True)

    with OfflineRingBuffer(db_path=db_path, max_rows=max_buffer_rows) as ring_buffer:
        generator = SiloTelemetryGenerator(
            scenario=scenario,
            seed=seed,
            real_time_timestamps=True,
            seq_id_provider=ring_buffer.next_seq_id,
            outage_start_cycle=(
                simulate_outage_after if simulate_outage_after is not None else 4
            ),
            outage_duration_cycles=outage_duration,
        )

        timeout_cfg = httpx.Timeout(http_timeout)
        trust_env = _should_trust_env_proxy(url)
        with httpx.Client(timeout=timeout_cfg, trust_env=trust_env) as client:

            def _post_reading(reading: SensorReading) -> int:
                resp = client.post(
                    url,
                    json=reading.model_dump(mode="json"),
                    headers=post_headers,
                )
                return resp.status_code

            if enable_hotkeys and sys.platform == "win32" and sys.stdin and sys.stdin.isatty():
                print(
                    "[edge_sim] Interactive controls active: press [O] to toggle Wi-Fi outage, [Q] to stop.",
                    flush=True,
                )

            max_cycles = cycles if cycles > 0 else None
            try:
                for sim_cycle in generator.iter_cycles(max_cycles):
                    if enable_hotkeys:
                        key = _poll_windows_hotkey()
                        if key == "o":
                            manual_outage = not manual_outage
                            state_label = "OFFLINE (buffering to SQLite)" if manual_outage else "ONLINE (flushing FIFO)"
                            print(f"[edge_sim] Hotkey [O] -> Simulated transport is now {state_label}", flush=True)
                        elif key == "q":
                            print("[edge_sim] Hotkey [Q] -> Stopping stream cleanly.", flush=True)
                            break

                    outage_active = _is_cycle_in_outage(
                        sim_cycle.cycle_index,
                        scenario_transport_online=sim_cycle.transport_online,
                        manual_outage_active=manual_outage,
                        simulate_outage_after=simulate_outage_after,
                        outage_duration=outage_duration,
                    )

                    readings = [item.reading for item in sim_cycle.items]
                    stats.generated_readings += len(readings)

                    if mode == "dry-run":
                        with log_path.open("a", encoding="utf-8", newline="\n") as log_f:
                            for reading in readings:
                                if outage_active:
                                    if ring_buffer.enqueue(reading):
                                        stats.enqueued_offline += 1
                                else:
                                    # Replay any offline-queued readings first in dry-run too
                                    if ring_buffer.count() > 0:
                                        def _dry_sink(buffered_r: SensorReading) -> int:
                                            log_f.write(buffered_r.model_dump_json() + "\n")
                                            return 201

                                        flushed = ring_buffer.flush(_dry_sink)
                                        stats.replayed_buffered_2xx += flushed.acked_2xx
                                        stats.dry_run_logged += flushed.acked_2xx

                                    log_f.write(reading.model_dump_json() + "\n")
                                    stats.dry_run_logged += 1

                        print(
                            f"[dry-run] cycle={sim_cycle.cycle_index} ts={sim_cycle.timestamp} "
                            f"scenario={scenario} outage={outage_active} queued={ring_buffer.count()}",
                            flush=True,
                        )
                    else:
                        # LIVE HTTP MODE
                        if outage_active:
                            for reading in readings:
                                if ring_buffer.enqueue(reading):
                                    stats.enqueued_offline += 1
                            print(
                                f"[live:OFFLINE] cycle={sim_cycle.cycle_index} buffered {len(readings)} readings "
                                f"(sqlite_queue={ring_buffer.count()})",
                                flush=True,
                            )
                        else:
                            # 1. Drain any existing SQLite backlog in strict FIFO order first
                            backlog_blocked = False
                            if ring_buffer.count() > 0:
                                flush_res = ring_buffer.flush(_post_reading)
                                stats.replayed_buffered_2xx += flush_res.acked_2xx
                                stats.acked_duplicates_409 += flush_res.acked_409_duplicate
                                if flush_res.remaining > 0:
                                    backlog_blocked = True
                                    consecutive_failures += 1
                                    hint = (
                                        " (check --api-key / DEVICE_API_KEY)"
                                        if "HTTP 401" in (flush_res.halted_reason or "")
                                        or "HTTP 403" in (flush_res.halted_reason or "")
                                        else ""
                                    )
                                    print(
                                        f"[live:RETRY-WAIT] flush halted ({flush_res.halted_reason}){hint}; "
                                        f"remaining={flush_res.remaining}",
                                        flush=True,
                                    )
                                elif flush_res.attempted > 0:
                                    consecutive_failures = 0
                                    print(
                                        f"[live:SYNC-OK] replayed {flush_res.acked_2xx} buffered readings "
                                        f"(409_dups={flush_res.acked_409_duplicate})",
                                        flush=True,
                                    )

                            # 2. If backlog could not drain, enqueue current cycle behind backlog to preserve FIFO
                            if backlog_blocked:
                                for reading in readings:
                                    if ring_buffer.enqueue(reading):
                                        stats.enqueued_offline += 1
                            else:
                                # 3. Send live readings; if transport drops mid-cycle, enqueue remaining in order
                                cycle_failed = False
                                for idx_r, reading in enumerate(readings):
                                    if cycle_failed:
                                        if ring_buffer.enqueue(reading):
                                            stats.enqueued_offline += 1
                                        continue
                                    try:
                                        status = _post_reading(reading)
                                    except (httpx.TimeoutException, httpx.RequestError, OSError) as exc:
                                        cycle_failed = True
                                        if ring_buffer.enqueue(reading):
                                            stats.enqueued_offline += 1
                                        print(
                                            f"[live:NET-ERR] {type(exc).__name__} on {reading.sensor_id} "
                                            f"seq={reading.seq_id} -> queued to SQLite",
                                            flush=True,
                                        )
                                        continue

                                    if status in ACK_HTTP_STATUS_CODES:
                                        if status == 409:
                                            stats.acked_duplicates_409 += 1
                                        else:
                                            stats.sent_live_2xx += 1
                                    else:
                                        cycle_failed = True
                                        if ring_buffer.enqueue(reading):
                                            stats.enqueued_offline += 1
                                        hint = (
                                            " (check --api-key / DEVICE_API_KEY)"
                                            if status in (401, 403)
                                            else ""
                                        )
                                        # Enqueue rest of cycle on next iterations via cycle_failed=True
                                        print(
                                            f"[live:HTTP-{status}] {reading.sensor_id} seq={reading.seq_id} "
                                            f"not ACKed{hint} -> queued to SQLite (remaining_in_cycle={len(readings) - idx_r - 1})",
                                            flush=True,
                                        )

                                if cycle_failed:
                                    consecutive_failures += 1
                                else:
                                    consecutive_failures = 0
                                    print(
                                        f"[live:OK] cycle={sim_cycle.cycle_index} ts={sim_cycle.timestamp} "
                                        f"sent={len(readings)} scenario={scenario}",
                                        flush=True,
                                    )

                    stats.cycles_completed += 1
                    if (max_cycles is None or stats.cycles_completed < max_cycles) and interval > 0:
                        sleep_sec = interval
                        if mode == "live" and not outage_active and consecutive_failures > 0:
                            sleep_sec = min(30.0, max(interval, 1.0) * (2 ** min(consecutive_failures - 1, 5)))
                        time.sleep(sleep_sec)

            except KeyboardInterrupt:
                print("\n[edge_sim] Interrupted by user (Ctrl+C). Closing SQLite cleanly.", flush=True)

        stats.remaining_buffered = ring_buffer.count()
    return stats


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m edge_sim.runner",
        description="Smart Storage Guardian — Virtual 3-Zone Grain Silo & Edge Telemetry Runner",
    )
    parser.add_argument(
        "--export-csv",
        type=Path,
        default=None,
        help="Export 14-day labeled benchmark CSV to the given path (e.g. edge_sim/exports/benchmark_14day.csv).",
    )
    parser.add_argument(
        "--export-contract",
        action="store_true",
        help="Write canonical contract_example.json to edge_sim/contract_example.json.",
    )
    parser.add_argument(
        "--mode",
        choices=("dry-run", "live"),
        default=None,
        help="Streaming execution mode: 'dry-run' (offline JSONL) or 'live' (HTTP POST + SQLite buffer).",
    )
    parser.add_argument(
        "--url",
        type=str,
        default=DEFAULT_LIVE_URL,
        help=f"Backend ingest endpoint URL (default: {DEFAULT_LIVE_URL}).",
    )
    parser.add_argument(
        "--scenario",
        choices=SCENARIO_NAMES,
        default=None,
        help="Deterministic simulation scenario name (defaults to 'mixed_14day_benchmark' for --export-csv, 'normal' otherwise).",
    )
    parser.add_argument(
        "--api-key",
        type=str,
        default=os.getenv("DEVICE_API_KEY", ""),
        help="Optional X-Device-API-Key header for live POSTs (defaults to DEVICE_API_KEY env var).",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=2.0,
        help="Seconds between 3-zone emission cycles in streaming mode (default: 2.0).",
    )
    parser.add_argument(
        "--cycles",
        type=int,
        default=0,
        help="Number of cycles to stream before exiting (0 = run continuously until Ctrl+C).",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=14,
        help="Number of days to generate for --export-csv (default: 14).",
    )
    parser.add_argument(
        "--step-seconds",
        type=int,
        default=300,
        help="Simulated step interval in seconds for --export-csv (default: 300 = 5 min).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Deterministic PRNG seed (default: 42).",
    )
    parser.add_argument(
        "--simulate-outage-after",
        type=int,
        default=None,
        help="Cut outbound transport after N cycles to demonstrate SQLite buffering & catch-up sync.",
    )
    parser.add_argument(
        "--outage-duration",
        type=int,
        default=8,
        help="Duration in cycles of simulated outage triggered by --simulate-outage-after (default: 8).",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=DEFAULT_DB_PATH,
        help="Path to SQLite offline buffer & sequence database.",
    )
    parser.add_argument(
        "--log-path",
        type=Path,
        default=DEFAULT_DRY_RUN_LOG,
        help="Path to JSONL output file for --mode dry-run.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=5.0,
        help="HTTP POST timeout in seconds (default: 5.0).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    if args.interval < 0:
        parser.error("--interval must be >= 0")
    if args.cycles < 0:
        parser.error("--cycles must be >= 0")
    if args.days < 1:
        parser.error("--days must be >= 1")
    if args.step_seconds < 1:
        parser.error("--step-seconds must be >= 1")
    if args.outage_duration < 0:
        parser.error("--outage-duration must be >= 0")
    if args.timeout <= 0:
        parser.error("--timeout must be > 0")

    did_work = False

    if args.export_contract:
        contract_path = export_contract_example()
        print(f"[edge_sim] Exported contract example -> {contract_path}")
        did_work = True

    if args.export_csv is not None:
        contract_path = export_contract_example()
        csv_scenario = args.scenario if args.scenario is not None else "mixed_14day_benchmark"
        rows = export_benchmark_csv(
            args.export_csv,
            days=args.days,
            step_seconds=args.step_seconds,
            seed=args.seed,
            scenario=csv_scenario,
        )
        print(
            f"[edge_sim] Exported {rows} validated rows -> {args.export_csv} "
            f"(contract: {contract_path})"
        )
        did_work = True

    if args.mode is not None or not did_work:
        effective_mode = args.mode or "dry-run"
        stream_scenario = args.scenario if args.scenario is not None else "normal"
        stats = run_stream(
            mode=effective_mode,
            scenario=stream_scenario,
            url=args.url,
            interval=args.interval,
            cycles=args.cycles,
            seed=args.seed,
            db_path=args.db_path,
            log_path=args.log_path,
            simulate_outage_after=args.simulate_outage_after,
            outage_duration=args.outage_duration,
            http_timeout=args.timeout,
            api_key=args.api_key,
        )
        print(
            f"[edge_sim] Completed ({effective_mode}): cycles={stats.cycles_completed} "
            f"generated={stats.generated_readings} live_2xx={stats.sent_live_2xx} "
            f"replayed_2xx={stats.replayed_buffered_2xx} dup_409={stats.acked_duplicates_409} "
            f"dry_logged={stats.dry_run_logged} buffered_remaining={stats.remaining_buffered}"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
