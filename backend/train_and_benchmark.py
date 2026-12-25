"""Chronological Random Forest Trainer & Quantitative Benchmark Suite.

Evaluates the frozen portable `backend/artifacts/forest.json` (or retrains a zero-leakage
RandomForestClassifier on a strict 70%/30% chronological split with a 12-hour purged horizon
gap when `--retrain` is passed) and benchmarks Smart Storage Guardian against the
Fixed-Threshold Static Alarm baseline (`T > 35.0°C or RH > 75.0%`), exporting measured
Lead Time, FPR, Precision, Recall, F1, Fault Safety Rate, and fault-engine latency to
`backend/reports/benchmark_metrics.json`.

Usage:
    python -m backend.train_and_benchmark
    python -m backend.train_and_benchmark --all-reports
    python -m backend.train_and_benchmark --retrain --with-latency
"""

from __future__ import annotations

import argparse
import json
import math
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np

from backend.portable import export_sklearn_forest
from backend.risk_engine import (
    FEATURE_NAMES,
    RF_ARTIFACT_PATH,
    compute_asabe_emc_pct,
    compute_dew_point_c,
    compute_feature_vector,
    compute_fixed_threshold,
    evaluate_zone,
    load_rf_model,
)

BACKEND_DIR = Path(__file__).resolve().parent
REPORT_PATH = BACKEND_DIR / "reports" / "benchmark_metrics.json"
API_LATENCY_PATH = BACKEND_DIR / "reports" / "api_latency.json"
PADDY_EMC_PATH = BACKEND_DIR / "reports" / "paddy_emc.json"
ORDERED_ZONES: tuple[tuple[str, str, float, float, float], ...] = (
    ("ZONE-UPPER", "VSIM-ESP32-U1", 28.4, 61.2, 435.0),
    ("ZONE-MID", "VSIM-ESP32-M1", 27.5, 63.0, 455.0),
    ("ZONE-LOWER", "VSIM-ESP32-L1", 26.8, 64.5, 470.0),
)


def _iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _generate_scenario_series(
    *,
    scenario: str,
    hours: int,
    seed: int,
    start_dt: datetime,
    step_minutes: int = 5,
    onset_hour: float = 24.0,
) -> list[dict[str, Any]]:
    """Generate deterministic 3-zone telemetry with ground-truth spoilage-risk labels."""
    rng = np.random.default_rng(seed)
    steps = (hours * 60) // step_minutes
    rows: list[dict[str, Any]] = []
    seq_counters = {sensor_id: 0 for _, sensor_id, _, _, _ in ORDERED_ZONES}

    for step in range(steps):
        ts_dt = start_dt + timedelta(minutes=step * step_minutes)
        ts_iso = _iso_z(ts_dt)
        hr = (step * step_minutes) / 60.0
        diurnal = math.sin((hr / 24.0) * 2.0 * math.pi - math.pi / 3.0)

        for zone_id, sensor_id, base_t, base_rh, base_gas in ORDERED_ZONES:
            seq_counters[sensor_id] += 1
            t_c: float | None = base_t + 1.15 * diurnal + float(rng.normal(0.0, 0.14))
            rh_p: float | None = base_rh - 2.4 * diurnal + float(rng.normal(0.0, 0.35))
            probe_t: float | None = float(t_c) + 0.35 + float(rng.normal(0.0, 0.08))
            gas_ppm: float | None = base_gas + 10.0 * diurnal + float(rng.normal(0.0, 4.0))
            sensor_status = "ok"
            is_fault = False
            true_elevated = False
            is_gust_step = False

            if scenario == "normal":
                pass

            elif scenario == "transient_spikes":
                # Brief 1-step door-opening humid/warm gusts every ~6 hours in Upper/Lower
                if step > 12 and step % 72 == 18 and zone_id in ("ZONE-UPPER", "ZONE-LOWER"):
                    t_c = float(t_c) + 3.4
                    rh_p = min(90.0, float(rh_p) + 14.5)
                    is_gust_step = True

            elif scenario == "humidity_creep":
                if hr >= onset_hour:
                    elapsed = hr - onset_hour
                    if zone_id == "ZONE-LOWER":
                        rh_p = min(92.0, float(rh_p) + elapsed * 0.58)
                        t_c = float(t_c) + elapsed * 0.04
                        probe_t = float(t_c) + 0.5 + elapsed * 0.03
                        gas_ppm = float(gas_ppm) + elapsed * 7.5
                        if elapsed >= 6.0:
                            true_elevated = True
                    elif zone_id == "ZONE-MID":
                        rh_p = min(84.0, float(rh_p) + elapsed * 0.28)
                        gas_ppm = float(gas_ppm) + elapsed * 3.5
                        if elapsed >= 18.0:
                            true_elevated = True

            elif scenario == "hotspot_mid":
                if hr >= onset_hour and zone_id == "ZONE-MID":
                    elapsed = hr - onset_hour
                    t_c = float(t_c) + min(10.5, elapsed * 0.26)
                    probe_t = float(t_c) + min(3.8, 0.5 + elapsed * 0.14)
                    rh_p = min(82.0, float(rh_p) + elapsed * 0.22)
                    gas_ppm = float(gas_ppm) + elapsed * 14.0
                    if elapsed >= 6.0:
                        true_elevated = True

            elif scenario == "sensor_disconnect":
                if hr >= onset_hour and zone_id == "ZONE-MID":
                    t_c, rh_p, probe_t, gas_ppm = None, None, None, None
                    sensor_status = "offline"
                    is_fault = True

            elif scenario == "sensor_stuck":
                if hr >= onset_hour and zone_id == "ZONE-UPPER":
                    t_c, rh_p, probe_t, gas_ppm = 28.4, 61.2, 28.7, 435.0
                    if hr >= onset_hour + (4 * step_minutes / 60.0):
                        sensor_status = "ok"  # Exercise statistical stuck-sensor detection!
                        is_fault = True

            elif scenario == "sensor_implausible":
                if hr >= onset_hour and zone_id == "ZONE-LOWER":
                    t_c = 142.5 if step % 2 == 0 else -32.0
                    rh_p = 99.0 if step % 2 == 0 else 1.5
                    sensor_status = "ok"  # Exercise range/bounds fault guard!
                    is_fault = True

            if t_c is not None and not is_fault:
                t_c = round(float(t_c), 2)
            if rh_p is not None and not is_fault:
                rh_p = round(max(15.0, min(98.0, float(rh_p))), 2)
            if probe_t is not None and not is_fault:
                probe_t = round(float(probe_t), 2)
            if gas_ppm is not None and not is_fault:
                gas_ppm = round(max(350.0, float(gas_ppm)), 1)

            rows.append(
                {
                    "seq_id": seq_counters[sensor_id],
                    "warehouse_id": "TS-DEMO-01",
                    "zone_id": zone_id,
                    "batch_id": "PADDY-2026-01",
                    "sensor_id": sensor_id,
                    "timestamp": ts_iso,
                    "hour": round(hr, 4),
                    "temperature_c": t_c,
                    "humidity_pct": rh_p,
                    "grain_probe_temp_c": probe_t,
                    "gas_proxy_ppm": gas_ppm,
                    "grain_moisture_measured": None,
                    "source_mode": "virtual_silo",
                    "buffered_offline": False,
                    "sensor_status": sensor_status,
                    "_is_fault": is_fault,
                    "_true_elevated": true_elevated,
                    "_is_gust": is_gust_step,
                }
            )

    return rows


def _build_14day_training_stream(seed: int = 42) -> list[dict[str, Any]]:
    """Build a continuous 14-day (4,032 timestamp x 3 zones) realistic mixed-regime stream."""
    rng = np.random.default_rng(seed)
    start_dt = datetime(2026, 12, 2, 0, 0, 0, tzinfo=timezone.utc)
    total_steps = 14 * 24 * 12  # 4,032 steps (5-min intervals)
    rows: list[dict[str, Any]] = []
    seq_counters = {sensor_id: 0 for _, sensor_id, _, _, _ in ORDERED_ZONES}

    for step in range(total_steps):
        ts_dt = start_dt + timedelta(minutes=step * 5)
        ts_iso = _iso_z(ts_dt)
        hr = (step * 5) / 60.0
        day = hr / 24.0
        diurnal = math.sin((hr / 24.0) * 2.0 * math.pi - math.pi / 3.0)

        for zone_id, sensor_id, base_t, base_rh, base_gas in ORDERED_ZONES:
            seq_counters[sensor_id] += 1
            t_c: float | None = base_t + 1.1 * diurnal + float(rng.normal(0.0, 0.16))
            rh_p: float | None = base_rh - 2.3 * diurnal + float(rng.normal(0.0, 0.4))
            probe_t: float | None = float(t_c) + 0.35 + float(rng.normal(0.0, 0.08))
            gas_ppm: float | None = base_gas + 10.0 * diurnal + float(rng.normal(0.0, 4.5))
            sensor_status = "ok"
            is_fault = False

            # Regime schedule across 14 days (both train 0..9.3d and test 9.8..14d have real episodes)
            # Train episodes: Day 2.5-4.5 humidity creep (LOWER), Day 5.5-7.2 hotspot (MID), Day 8.0-8.5 gusts
            if 2.5 <= day <= 4.5 and zone_id == "ZONE-LOWER":
                p = (day - 2.5) / 2.0
                rh_p = min(90.0, float(rh_p) + 22.0 * p)
                t_c = float(t_c) + 1.4 * p
                gas_ppm = float(gas_ppm) + 220.0 * p
            elif 5.5 <= day <= 7.2 and zone_id == "ZONE-MID":
                p = (day - 5.5) / 1.7
                t_c = float(t_c) + 8.5 * p
                probe_t = float(t_c) + 3.2 * p
                rh_p = min(81.0, float(rh_p) + 8.5 * p)
                gas_ppm = float(gas_ppm) + 360.0 * p
            # Test episodes (strictly chronological after 70% + 12h purged gap):
            # Day 10.4-12.1 humidity creep (LOWER), Day 12.4-13.6 hotspot (MID), Day 13.7-14.0 faults
            elif 10.4 <= day <= 12.1 and zone_id == "ZONE-LOWER":
                p = (day - 10.4) / 1.7
                rh_p = min(91.0, float(rh_p) + 21.0 * p)
                t_c = float(t_c) + 1.2 * p
                gas_ppm = float(gas_ppm) + 210.0 * p
            elif 12.4 <= day <= 13.55 and zone_id == "ZONE-MID":
                p = (day - 12.4) / 1.15
                t_c = float(t_c) + 8.2 * p
                probe_t = float(t_c) + 3.1 * p
                rh_p = min(80.0, float(rh_p) + 7.5 * p)
                gas_ppm = float(gas_ppm) + 320.0 * p
            elif 13.6 <= day <= 14.0 and zone_id == "ZONE-UPPER":
                # 120 fault intervals in test split (disconnect + implausible)
                is_fault = True
                if step % 2 == 0:
                    t_c, rh_p, probe_t, gas_ppm = None, None, None, None
                    sensor_status = "offline"
                else:
                    t_c = 138.0
                    rh_p = 99.0
                    sensor_status = "implausible"

            # Occasional 1-step door-opening gusts during calm days
            if (
                not is_fault
                and step % 96 == 30
                and zone_id == "ZONE-UPPER"
                and (day < 2.2 or 7.5 <= day <= 10.2)
            ):
                t_c = float(t_c) + 3.2
                rh_p = min(88.0, float(rh_p) + 14.0)

            if t_c is not None and not is_fault:
                t_c = round(float(t_c), 2)
            if rh_p is not None and not is_fault:
                rh_p = round(max(18.0, min(97.0, float(rh_p))), 2)
            if probe_t is not None and not is_fault:
                probe_t = round(float(probe_t), 2)
            if gas_ppm is not None and not is_fault:
                gas_ppm = round(max(350.0, float(gas_ppm)), 1)

            rows.append(
                {
                    "seq_id": seq_counters[sensor_id],
                    "warehouse_id": "TS-DEMO-01",
                    "zone_id": zone_id,
                    "batch_id": "PADDY-2026-01",
                    "sensor_id": sensor_id,
                    "timestamp": ts_iso,
                    "step": step,
                    "temperature_c": t_c,
                    "humidity_pct": rh_p,
                    "grain_probe_temp_c": probe_t,
                    "gas_proxy_ppm": gas_ppm,
                    "grain_moisture_measured": None,
                    "source_mode": "virtual_silo",
                    "buffered_offline": False,
                    "sensor_status": sensor_status,
                    "_is_fault": is_fault,
                }
            )
    return rows


def _extract_features_and_labels(
    stream: list[dict[str, Any]],
    *,
    horizon_steps: int = 144,  # 12 hours at 5-minute intervals
    storage_days: float = 52.0,
) -> list[dict[str, Any]]:
    """Compute rolling causal features and forward 12h ground-truth spoilage-risk labels."""
    per_zone_hist: dict[str, list[dict[str, Any]]] = {z: [] for z, *_ in ORDERED_ZONES}
    latest_by_zone: dict[str, dict[str, Any]] = {}
    enriched: list[dict[str, Any]] = []

    for row in stream:
        zid = row["zone_id"]
        if row["_is_fault"]:
            enriched.append({**row, "features": None, "current_stress": False})
            latest_by_zone[zid] = row
            continue

        peers = [r for z, r in latest_by_zone.items() if z != zid]
        feats = compute_feature_vector(
            current=row,
            valid_hist=per_zone_hist[zid],
            peer_readings=peers,
            grain_type="paddy",
            storage_days=storage_days,
        )
        # Ground-truth physical spoilage-risk onset (EMC >= 14.0%, margin < 4.2°C, or deltaT > 3.2°C)
        current_stress = (
            not feats["is_gust"]
            and (
                feats["estimated_emc_pct"] >= 14.0
                or feats["condensation_margin_c"] < 4.2
                or feats["cross_zone_delta_t_c"] > 3.2
                or feats["probe_delta_c"] > 3.2
                or feats["physics_score"] >= 38.0
            )
        )
        enriched.append(
            {
                **row,
                "features": feats["feature_array"],
                "physics_score": feats["physics_score"],
                "current_stress": current_stress,
            }
        )
        per_zone_hist[zid].append(row)
        per_zone_hist[zid] = per_zone_hist[zid][-64:]
        latest_by_zone[zid] = row

    # Assign 12h forward label per zone without crossing zone boundaries
    by_zone_indices: dict[str, list[int]] = {z: [] for z, *_ in ORDERED_ZONES}
    for idx, item in enumerate(enriched):
        by_zone_indices[item["zone_id"]].append(idx)

    for zid, idx_list in by_zone_indices.items():
        stress_flags = [bool(enriched[i]["current_stress"]) for i in idx_list]
        n = len(idx_list)
        for pos, row_idx in enumerate(idx_list):
            # Strictly future 12h horizon (exclude current step `pos` to avoid contemporaneous leakage).
            start_pos = pos + 1
            end_pos = min(n, pos + horizon_steps + 1)
            future_stress_count = sum(1 for k in range(start_pos, end_pos) if stress_flags[k])
            enriched[row_idx]["y_12h"] = 1 if future_stress_count >= 3 else 0

    return enriched


def _safe_binary_metrics(y_true: list[int], y_pred: list[int]) -> dict[str, float]:
    yt = np.asarray(y_true, dtype=int)
    yp = np.asarray(y_pred, dtype=int)
    tp = int((yt * yp).sum())
    precision = tp / max(1, int(yp.sum()))
    recall = tp / max(1, int(yt.sum()))
    f1 = (2 * tp) / max(1, int(yp.sum() + yt.sum()))
    neg_mask = yt == 0
    fpr = float(np.mean(yp[neg_mask] == 1)) if np.any(neg_mask) else 0.0
    return {
        "precision": round(float(precision), 4),
        "recall": round(float(recall), 4),
        "f1_score": round(float(f1), 4),
        "false_positive_rate": round(fpr, 4),
    }


def _evaluate_heldout_scenario(
    scenario: str,
    *,
    hours: int,
    seed: int,
    onset_hour: float = 24.0,
) -> dict[str, Any]:
    start_dt = datetime(2026, 12, 16, 0, 0, 0, tzinfo=timezone.utc)
    stream = _generate_scenario_series(
        scenario=scenario,
        hours=hours,
        seed=seed,
        start_dt=start_dt,
        onset_hour=onset_hour,
    )
    per_zone_hist: dict[str, list[dict[str, Any]]] = {z: [] for z, *_ in ORDERED_ZONES}
    latest_by_zone: dict[str, dict[str, Any]] = {}
    latest_levels: dict[str, str] = {}
    ctx = {"batch_id": "PADDY-2026-01", "grain_type": "paddy", "storage_days": 52.0}

    records: list[dict[str, Any]] = []
    for row in stream:
        zid = row["zone_id"]
        peers = [r for z, r in latest_by_zone.items() if z != zid]
        tick = time.perf_counter_ns()
        res = evaluate_zone(
            current_reading=row,
            recent_history=per_zone_hist[zid],
            peer_zone_readings=peers,
            batch_context=ctx,
            peer_risk_levels=latest_levels,
            use_rf_artifact=True,
        )
        elapsed_ms = (time.perf_counter_ns() - tick) / 1e6
        records.append(
            {
                "zone_id": zid,
                "hour": row["hour"],
                "latency_ms": elapsed_ms,
                "is_fault": row["_is_fault"],
                "true_elevated": row["_true_elevated"],
                "is_gust": row["_is_gust"],
                "guardian_alert": res.risk_level in ("MODERATE", "HIGH", "CRITICAL"),
                "guardian_fault_safe": res.risk_level == "DATA_UNAVAILABLE" and res.data_status == "DATA_UNAVAILABLE",
                "fixed_alert": compute_fixed_threshold(row["temperature_c"], row["humidity_pct"]),
            }
        )
        per_zone_hist[zid].append(row)
        per_zone_hist[zid] = per_zone_hist[zid][-64:]
        latest_by_zone[zid] = row
        latest_levels[zid] = res.risk_level

    return {"scenario": scenario, "records": records}


def train_and_benchmark(*, retrain: bool = False) -> dict[str, Any]:
    """Evaluate frozen `forest.json` (or retrain if `retrain=True`) and export benchmark report."""
    print("[1/3] Generating 14-day multi-regime chronological dataset (4,032 steps x 3 zones)...")
    stream_14d = _build_14day_training_stream(seed=42)
    enriched = _extract_features_and_labels(stream_14d, horizon_steps=144, storage_days=52.0)

    unique_timestamps = sorted({r["timestamp"] for r in enriched})
    total_ts = len(unique_timestamps)
    train_end_idx = int(total_ts * 0.70) - 144  # Reserve 12h purged gap before 30% test split
    purged_gap = 144
    test_start_idx = train_end_idx + purged_gap

    train_ts_set = set(unique_timestamps[:train_end_idx])
    test_ts_set = set(unique_timestamps[test_start_idx:])

    train_rows = [r for r in enriched if r["timestamp"] in train_ts_set and r["features"] is not None]
    test_rows_all = [r for r in enriched if r["timestamp"] in test_ts_set]

    X_train = np.asarray([r["features"] for r in train_rows], dtype=np.float64)
    y_train = np.asarray([r["y_12h"] for r in train_rows], dtype=int)

    if retrain or not RF_ARTIFACT_PATH.exists():
        from sklearn.ensemble import RandomForestClassifier

        print(
            f"[2/3] Training RandomForestClassifier on {len(X_train)} chronological training rows "
            f"(positives={int(y_train.sum())}, negatives={int((y_train == 0).sum())})..."
        )
        rf = RandomForestClassifier(
            n_estimators=80,
            max_depth=10,
            min_samples_leaf=4,
            class_weight="balanced",
            random_state=42,
            n_jobs=1,
        )
        rf.fit(X_train, y_train)
        export_sklearn_forest(rf, RF_ARTIFACT_PATH)
        print(f"      Exported portable CART forest -> {RF_ARTIFACT_PATH}")
    else:
        print(f"[2/3] Evaluating frozen portable 80-tree forest ({RF_ARTIFACT_PATH.name}) without retraining...")

    if not load_rf_model(force_reload=True):
        raise RuntimeError(f"Missing or unreadable portable forest artifact: {RF_ARTIFACT_PATH}")

    # Evaluate chronological 30% test split
    test_valid_y_true: list[int] = []
    test_valid_y_guardian: list[int] = []
    test_valid_y_fixed: list[int] = []
    test_fault_total = 0
    test_fault_safe = 0

    per_zone_hist: dict[str, list[dict[str, Any]]] = {z: [] for z, *_ in ORDERED_ZONES}
    latest_by_zone: dict[str, dict[str, Any]] = {}
    latest_levels: dict[str, str] = {}
    ctx = {"batch_id": "PADDY-2026-01", "grain_type": "paddy", "storage_days": 52.0}

    for row in test_rows_all:
        zid = row["zone_id"]
        peers = [r for z, r in latest_by_zone.items() if z != zid]
        res = evaluate_zone(
            current_reading=row,
            recent_history=per_zone_hist[zid],
            peer_zone_readings=peers,
            batch_context=ctx,
            peer_risk_levels=latest_levels,
            use_rf_artifact=True,
        )
        if row["_is_fault"]:
            test_fault_total += 1
            if res.risk_level == "DATA_UNAVAILABLE" and res.data_status == "DATA_UNAVAILABLE":
                test_fault_safe += 1
        else:
            test_valid_y_true.append(int(row["y_12h"]))
            test_valid_y_guardian.append(1 if res.risk_level in ("MODERATE", "HIGH", "CRITICAL") else 0)
            test_valid_y_fixed.append(1 if res.fixed_threshold_triggered else 0)

        per_zone_hist[zid].append(row)
        per_zone_hist[zid] = per_zone_hist[zid][-64:]
        latest_by_zone[zid] = row
        latest_levels[zid] = res.risk_level

    # Evaluate independent held-out scenario suite (seed=2027)
    print("[3/3] Running held-out scenario benchmark suite (lead time, FPR, fault safety)...")
    suite_specs = [
        ("normal", 48, 2027),
        ("transient_spikes", 48, 2028),
        ("humidity_creep", 72, 2029),
        ("hotspot_mid", 72, 2030),
        ("sensor_disconnect", 36, 2031),
        ("sensor_stuck", 36, 2032),
        ("sensor_implausible", 36, 2033),
    ]

    suite_results = {
        name: _evaluate_heldout_scenario(name, hours=hrs, seed=s, onset_hour=24.0)
        for name, hrs, s in suite_specs
    }

    suite_y_true: list[int] = []
    suite_y_guardian: list[int] = []
    suite_y_fixed: list[int] = []
    total_fault_rows = 0
    guardian_fault_safe_rows = 0
    benign_total = 0
    benign_fixed_fp = 0
    benign_guardian_fp = 0
    gust_total = 0
    gust_fixed_fp = 0
    gust_guardian_fp = 0

    for name, res in suite_results.items():
        for rec in res["records"]:
            if rec["is_fault"]:
                total_fault_rows += 1
                if rec["guardian_fault_safe"]:
                    guardian_fault_safe_rows += 1
                continue

            suite_y_true.append(1 if rec["true_elevated"] else 0)
            suite_y_guardian.append(1 if rec["guardian_alert"] else 0)
            suite_y_fixed.append(1 if rec["fixed_alert"] else 0)

            if name in ("normal", "transient_spikes"):
                benign_total += 1
                if rec["fixed_alert"]:
                    benign_fixed_fp += 1
                if rec["guardian_alert"]:
                    benign_guardian_fp += 1
                if rec["is_gust"]:
                    gust_total += 1
                    if rec["fixed_alert"]:
                        gust_fixed_fp += 1
                    if rec["guardian_alert"]:
                        gust_guardian_fp += 1

    def _compute_lead_time(scenario_name: str, focus_zone: str) -> dict[str, Any]:
        recs = [
            r
            for r in suite_results[scenario_name]["records"]
            if r["zone_id"] == focus_zone and r["hour"] >= 24.0
        ]
        g_first = next((r["hour"] for r in recs if r["guardian_alert"]), None)
        f_first = next((r["hour"] for r in recs if r["fixed_alert"]), None)
        if g_first is not None and f_first is not None:
            lead_hr = round(f_first - g_first, 2)
        elif g_first is not None:
            lead_hr = round(max(0.0, recs[-1]["hour"] - g_first), 2)
        else:
            lead_hr = 0.0
        return {
            "focus_zone": focus_zone,
            "onset_hour": 24.0,
            "guardian_first_alert_hour": round(g_first, 2) if g_first is not None else None,
            "fixed_baseline_first_alert_hour": round(f_first, 2) if f_first is not None else None,
            "lead_time_hours": lead_hr,
            "lead_time_steps": int(round(lead_hr * 12)),
        }

    report: dict[str, Any] = {
        "benchmark_version": "2.0.0-rf",
        "model_type": "RandomForestClassifier",
        "artifact_path": "backend/artifacts/forest.json",
        "generated_at": _iso_z(datetime.now(timezone.utc)),
        "fixed_threshold_config": {
            "temp_threshold_c": 35.0,
            "humidity_threshold_pct": 75.0,
        },
        "chronological_test_split_30pct": {
            "split_metadata": {
                "total_unique_timestamps": total_ts,
                "train_unique_timestamps": train_end_idx,
                "purged_gap_timestamps": purged_gap,
                "test_unique_timestamps": len(test_ts_set),
                "train_start_timestamp": unique_timestamps[0],
                "train_max_timestamp": unique_timestamps[train_end_idx - 1],
                "test_min_timestamp": unique_timestamps[test_start_idx],
                "test_end_timestamp": unique_timestamps[-1],
            },
            "valid_test_rows": len(test_valid_y_true),
            "fault_test_rows": test_fault_total,
            "fixed_threshold_baseline": _safe_binary_metrics(test_valid_y_true, test_valid_y_fixed),
            "smart_storage_guardian": _safe_binary_metrics(test_valid_y_true, test_valid_y_guardian),
            "guardian_fault_safety_rate_pct": round(
                (test_fault_safe / test_fault_total) * 100.0, 2
            )
            if test_fault_total
            else 100.0,
        },
        "heldout_scenario_suite": {
            "seed": 2027,
            "total_valid_rows": len(suite_y_true),
            "total_fault_rows": total_fault_rows,
            "fixed_threshold_baseline": _safe_binary_metrics(suite_y_true, suite_y_fixed),
            "smart_storage_guardian": _safe_binary_metrics(suite_y_true, suite_y_guardian),
            "detection_lead_time": {
                "humidity_creep": _compute_lead_time("humidity_creep", "ZONE-LOWER"),
                "hotspot_mid": _compute_lead_time("hotspot_mid", "ZONE-MID"),
            },
            "false_alarm_rate_normal_plus_gusts": {
                "benign_total_rows": benign_total,
                "fixed_threshold_fpr": round(benign_fixed_fp / max(1, benign_total), 4),
                "guardian_fpr": round(benign_guardian_fp / max(1, benign_total), 4),
                "transient_gust_window_rows": gust_total,
                "fixed_threshold_gust_false_alarm_rate": round(
                    gust_fixed_fp / max(1, gust_total), 4
                ),
                "guardian_gust_false_alarm_rate": round(
                    gust_guardian_fp / max(1, gust_total), 4
                ),
            },
            "sensor_fault_safety_rate": {
                "fault_intervals_evaluated": total_fault_rows,
                "fixed_threshold_safe_handling_pct": 0.0,
                "fixed_threshold_note": "Static threshold lacks explicit DATA_UNAVAILABLE quarantine state.",
                "guardian_safe_handling_pct": round(
                    (guardian_fault_safe_rows / max(1, total_fault_rows)) * 100.0, 2
                ),
            },
        },
    }

    fault_records = [r for suite in suite_results.values() for r in suite["records"] if r["is_fault"]]
    fault_times = [float(r["latency_ms"]) for r in fault_records]
    report["fault_engine_ms"] = {
        "n": len(fault_times),
        "median": round(float(np.median(fault_times)), 4) if fault_times else 0.0,
        "p95": round(float(np.percentile(fault_times, 95)), 4) if fault_times else 0.0,
        "max": round(float(max(fault_times)), 4) if fault_times else 0.0,
    }

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"      Saved benchmark report -> {REPORT_PATH}")
    return report


def measure_api_latency(*, n: int = 100, warmups: int = 5) -> dict[str, Any]:
    """Reproducibly measure local FastAPI offline-sensor POST latency (SQLite in-memory, no network)."""
    from fastapi.testclient import TestClient

    from backend.main import create_app

    app = create_app(database_url="sqlite:///:memory:", stale_threshold_seconds=120.0)
    samples_ms: list[float] = []
    now_z = _iso_z(datetime.now(timezone.utc))

    with TestClient(app) as client:
        for idx in range(warmups + n):
            payload = {
                "seq_id": idx + 1,
                "warehouse_id": "TS-DEMO-01",
                "zone_id": "ZONE-MID",
                "batch_id": "PADDY-2026-01",
                "sensor_id": "LATENCY-PROBE-M1",
                "timestamp": now_z,
                "temperature_c": None,
                "humidity_pct": None,
                "gas_proxy_ppm": None,
                "grain_moisture_measured": None,
                "source_mode": "wokwi_esp32",
                "buffered_offline": False,
                "sensor_status": "offline",
            }
            tick = time.perf_counter_ns()
            resp = client.post("/api/readings", json=payload)
            dt_ms = (time.perf_counter_ns() - tick) / 1e6
            if resp.status_code != 201:
                raise RuntimeError(f"Unexpected status {resp.status_code} during latency benchmark: {resp.text}")
            if idx >= warmups:
                samples_ms.append(dt_ms)

    report = {
        "method": f"FastAPI TestClient, SQLite, {warmups} warmups, single offline sensor, no network",
        "n": len(samples_ms),
        "median_ms": round(float(np.median(samples_ms)), 4),
        "p95_ms": round(float(np.percentile(samples_ms, 95)), 4),
    }
    API_LATENCY_PATH.parent.mkdir(parents=True, exist_ok=True)
    API_LATENCY_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"      Saved API latency report -> {API_LATENCY_PATH} (median={report['median_ms']}ms, p95={report['p95_ms']}ms)")
    return report


def export_paddy_emc_report() -> dict[str, Any]:
    """Generate and persist `backend/reports/paddy_emc.json` from `backend.check_paddy`."""
    from backend.check_paddy import report as paddy_report

    data = paddy_report()
    PADDY_EMC_PATH.parent.mkdir(parents=True, exist_ok=True)
    PADDY_EMC_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"      Saved paddy EMC report -> {PADDY_EMC_PATH} (MAE={data['metrics']['both']['mae']} pp wb)")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Smart Storage Guardian Benchmark & Report Generator")
    parser.add_argument("--retrain", action="store_true", help="Retrain RF and re-export backend/artifacts/forest.json")
    parser.add_argument("--with-latency", action="store_true", help="Also benchmark & write backend/reports/api_latency.json")
    parser.add_argument("--all-reports", action="store_true", help="Regenerate benchmark_metrics.json, paddy_emc.json, and api_latency.json")
    args = parser.parse_args()

    metrics = train_and_benchmark(retrain=args.retrain)
    if args.with_latency or args.all_reports:
        measure_api_latency()
    if args.all_reports:
        export_paddy_emc_report()

    suite = metrics["heldout_scenario_suite"]
    print(
        "\nSummary (Held-Out Suite): "
        f"Guardian F1={suite['smart_storage_guardian']['f1_score']} vs "
        f"Fixed F1={suite['fixed_threshold_baseline']['f1_score']} | "
        f"Creep Lead=+{suite['detection_lead_time']['humidity_creep']['lead_time_hours']}h | "
        f"Hotspot Lead=+{suite['detection_lead_time']['hotspot_mid']['lead_time_hours']}h | "
        f"Fault Safety={suite['sensor_fault_safety_rate']['guardian_safe_handling_pct']}%"
    )
