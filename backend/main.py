"""FastAPI Application, Real-Time Ingestion Pipeline & WebSocket Hub for Smart Storage Guardian."""

from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
import threading
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Engine, func, select, text, tuple_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from backend.alerts.prioritization import compute_inspection_priority_queue
from backend.analytics.background_worker import AsyncAnalyticsCacheWorker
from backend.analytics.mq135_gas import MQ135StreamState
from backend.analytics.pest_spoilage import AsyncAnomalyScorer
from backend.analytics.reliability import SensorReliabilityTracker
from backend.analytics.sensor_validation import (
    SensorCalibrationStore,
    validate_temperature_reading,
)
from backend.analytics.spatial_hotspot import SpatialHotspotDetector
from backend.analytics.trend_spc import EWMACusumManager
from backend.database import (
    BACKEND_DIR,
    REPO_ROOT,
    DatabaseRuntime,
    create_db_runtime,
    default_runtime,
    ensure_schema_columns,
)
from backend.models import (
    Base,
    EventLogRecord,
    GrainBatch,
    InspectionLog,
    RiskAlert,
    SensorReadingRecord,
    SensorRegistryRecord,
    StorageZone,
    Warehouse,
)
from backend.risk_engine import (
    HARDWARE_SOURCE_MODES,
    build_fault_risk,
    build_hardware_twin,
    evaluate_history_stream,
    evaluate_zone,
    get_risk_engine_status,
    warmup_risk_engine,
)
from backend.schemas import (
    HONEST_DISCLAIMER,
    ORDERED_ZONES,
    AlertResponse,
    BatchDetailResponse,
    BatchHistoryResponse,
    BatchReadingIngestResponse,
    BilingualTextPayload,
    DashboardOverviewResponse,
    ExposureMetricsPayload,
    FeatureContributionPayload,
    GrainType,
    HardwareTwinState,
    HistoryPoint,
    IngestedItemSummary,
    InspectionCreate,
    InspectionResponse,
    MarkInspectedRequest,
    RiskAssessmentPayload,
    ScenarioStatusResponse,
    ScenarioTriggerRequest,
    SensorCalibrationUpdateRequest,
    SensorReadingPayload,
    SingleReadingIngestResponse,
    ZoneId,
    ZoneOverviewCard,
    parse_utc_timestamp,
    utc_now_iso,
)
from backend.security import (
    build_cors_settings,
    env_is_truthy,
    is_websocket_authorized,
    require_device_api_key,
    require_operator_auth,
    safe_filename_segment,
)
from backend.seed import (
    PRIMARY_BATCH_ID,
    PRIMARY_QR_PAYLOAD,
    PRIMARY_STORAGE_DAYS,
    PRIMARY_WAREHOUSE_ID,
    PRIMARY_ZONES,
    build_simulated_telangana_regions,
    seed_initial_data,
)
from backend.simulator_service import ScenarioSimulatorManager, get_edge_sim_status
from backend.traceability.event_ledger import (
    append_event_log,
    format_timeline_as_csv,
    install_immutability_guards_and_views,
    query_batch_timeline,
)
from backend.traceability.exposure_tracker import (
    BatchExposureState,
    compute_storage_duration,
    integrate_reading_exposure,
)
from backend.ws_manager import ConnectionManager

logger = logging.getLogger("smart_storage.main")

FRONTEND_DIST_DIR: Path = REPO_ROOT / "frontend" / "dist"
PRIMARY_BENCHMARK_PATH: Path = BACKEND_DIR / "reports" / "benchmark_metrics.json"
FALLBACK_BENCHMARK_PATH: Path = REPO_ROOT / "ml_engine" / "reports" / "benchmark_metrics.json"
MAX_CACHED_READING_EVALS = 4000
MAX_TRACKED_MQ135_SENSORS = 512
MAX_WS_INBOUND_CHARS = 1024
RECENT_ZONE_HISTORY_WINDOW = 64


def _record_to_payload(row: SensorReadingRecord) -> SensorReadingPayload:
    parsed_health: dict[str, Any] | str | None = None
    if row.sensor_health:
        try:
            parsed_health = json.loads(row.sensor_health)
        except Exception:
            parsed_health = row.sensor_health
    return SensorReadingPayload(
        seq_id=row.seq_id,
        warehouse_id=row.warehouse_id,
        zone_id=row.zone_id,  # type: ignore[arg-type]
        batch_id=row.batch_id,
        sensor_id=row.sensor_id,
        timestamp=row.timestamp,
        temperature_c=row.temperature_c,
        humidity_pct=row.humidity_pct,
        grain_probe_temp_c=row.grain_probe_temp_c,
        gas_proxy_ppm=row.gas_proxy_ppm,
        grain_moisture_measured=row.grain_moisture_measured,
        moisture_mid=row.moisture_mid,
        moisture_lower=row.moisture_lower,
        mq135_raw=row.mq135_raw,
        mq135_ppm=row.mq135_ppm,
        sensor_health=parsed_health,
        source_mode=row.source_mode,  # type: ignore[arg-type]
        buffered_offline=row.buffered_offline,
        sensor_status=row.sensor_status,  # type: ignore[arg-type]
    )


def _compute_batch_context(db: Session, batch_id: str, ref_timestamp_iso: str | None = None) -> dict[str, Any]:
    batch = db.get(GrainBatch, batch_id)
    if batch is None:
        return {
            "batch_id": batch_id,
            "grain_type": "paddy",
            "storage_days": float(PRIMARY_STORAGE_DAYS),
        }

    grain_type: GrainType = "wheat" if batch.grain_type == "wheat" else "paddy"
    storage_days = float(PRIMARY_STORAGE_DAYS)
    try:
        start_d = date.fromisoformat(batch.start_date[:10])
        if ref_timestamp_iso:
            ref_d = parse_utc_timestamp(ref_timestamp_iso).date()
        else:
            ref_d = datetime.now(timezone.utc).date()
        storage_days = float(max(0, min(730, (ref_d - start_d).days)))
    except ValueError:
        storage_days = float(PRIMARY_STORAGE_DAYS)

    return {
        "batch_id": batch.batch_id,
        "grain_type": grain_type,
        "storage_days": storage_days,
    }


def _should_persist_alert(risk: RiskAssessmentPayload) -> bool:
    """Create actionable alerts on elevated risk, faults/unavailable data, or model disagreement."""
    return risk.risk_level in ("MODERATE", "HIGH", "CRITICAL", "DATA_UNAVAILABLE") or risk.disagreement_flag


def _build_explanation_json(risk: RiskAssessmentPayload) -> str:
    explanation_obj = {
        "fault_reason": risk.fault_reason,
        "reason_code": risk.reason_code,
        "explanation": risk.explanation.model_dump(mode="json") if risk.explanation else None,
        "evidence": risk.evidence,
        "recommended_action": risk.recommended_action.model_dump(mode="json") if risk.recommended_action else None,
        "dew_point_c": risk.dew_point_c,
        "condensation_margin_c": risk.condensation_margin_c,
        "estimated_emc_pct": risk.estimated_emc_pct,
        "water_activity_proxy": risk.water_activity_proxy,
        "cumulative_spoilage_index": risk.cumulative_spoilage_index,
        "cross_zone_delta_t_c": risk.cross_zone_delta_t_c,
        "risk_score": risk.risk_score,
        "forecast_temp_6h": risk.forecast_temp_6h,
        "forecast_rh_6h": risk.forecast_rh_6h,
        "disagreement_note": risk.disagreement_note,
        "top_contributors": [c.model_dump(mode="json") for c in risk.top_contributors],
        "alert_english": risk.alert_english,
        "alert_telugu": risk.alert_telugu,
        "hardware_twin": risk.hardware_twin.model_dump(mode="json") if risk.hardware_twin else None,
        "disclaimer": risk.disclaimer,
    }
    return json.dumps(explanation_obj, ensure_ascii=False)


def _hydrate_alert(row: RiskAlert) -> AlertResponse:
    try:
        parsed: dict[str, Any] = json.loads(row.explanation_json)
    except Exception:
        parsed = {}

    raw_contribs = parsed.get("top_contributors") or []
    contributors = [
        FeatureContributionPayload.model_validate(item)
        for item in raw_contribs
        if isinstance(item, dict)
    ]
    raw_twin = parsed.get("hardware_twin")
    twin = HardwareTwinState.model_validate(raw_twin) if isinstance(raw_twin, dict) else None

    alert_en = str(parsed.get("alert_english") or row.explanation_en or "Inspection required.")
    alert_te = str(parsed.get("alert_telugu") or row.explanation_te or "తనిఖీ అవసరం.")
    raw_exp = parsed.get("explanation")
    if isinstance(raw_exp, dict) and raw_exp.get("en") and raw_exp.get("te"):
        exp_pair = BilingualTextPayload(en=str(raw_exp["en"]), te=str(raw_exp["te"]))
    else:
        exp_pair = BilingualTextPayload(
            en=str(row.explanation_en or alert_en),
            te=str(row.explanation_te or alert_te),
        )

    raw_act = parsed.get("recommended_action")
    if isinstance(raw_act, dict) and raw_act.get("en") and raw_act.get("te"):
        act_pair = BilingualTextPayload(en=str(raw_act["en"]), te=str(raw_act["te"]))
    else:
        act_pair = BilingualTextPayload(
            en=str(row.recommended_action_en or "Inspect zone and verify stack condition."),
            te=str(row.recommended_action_te or "జోన్‌ను తనిఖీ చేసి బస్తాల స్థితిని నిర్ధారించండి."),
        )

    evidence_obj: dict[str, Any] = {}
    if isinstance(parsed.get("evidence"), dict):
        evidence_obj = dict(parsed["evidence"])
    elif row.evidence_json:
        try:
            evidence_obj = json.loads(row.evidence_json)
        except Exception:
            evidence_obj = {}
    if "zone_id" not in evidence_obj:
        evidence_obj["zone_id"] = row.zone_id

    return AlertResponse(
        alert_id=row.alert_id,
        batch_id=row.batch_id,
        zone_id=row.zone_id,
        timestamp=row.timestamp,
        data_status=row.data_status,  # type: ignore[arg-type]
        risk_level=row.risk_level,  # type: ignore[arg-type]
        physics_score=row.physics_score,
        risk_score=parsed.get("risk_score") if parsed.get("risk_score") is not None else row.physics_score,
        ml_risk_prob_12h=row.ml_risk_prob_12h,
        forecast_temp_6h=row.forecast_temp_6h if row.forecast_temp_6h is not None else parsed.get("forecast_temp_6h"),
        forecast_rh_6h=row.forecast_rh_6h if row.forecast_rh_6h is not None else parsed.get("forecast_rh_6h"),
        disagreement_flag=row.disagreement_flag,
        disagreement_note=parsed.get("disagreement_note"),
        fixed_threshold_triggered=row.fixed_threshold_triggered,
        status=row.status,  # type: ignore[arg-type]
        fault_reason=parsed.get("fault_reason"),
        dew_point_c=parsed.get("dew_point_c"),
        condensation_margin_c=parsed.get("condensation_margin_c"),
        estimated_emc_pct=parsed.get("estimated_emc_pct"),
        water_activity_proxy=parsed.get("water_activity_proxy"),
        cumulative_spoilage_index=parsed.get("cumulative_spoilage_index"),
        cross_zone_delta_t_c=parsed.get("cross_zone_delta_t_c"),
        top_contributors=contributors,
        reason_code=str(row.reason_code or parsed.get("reason_code") or "ELEVATED_MICROCLIMATE_STRESS"),
        explanation=exp_pair,
        evidence=evidence_obj,
        recommended_action=act_pair,
        alert_english=alert_en,
        alert_telugu=alert_te,
        hardware_twin=twin,
        disclaimer=str(parsed.get("disclaimer") or HONEST_DISCLAIMER),
    )


def create_app(
    *,
    database_url: str | None = None,
    stale_threshold_seconds: float | None = None,
    device_api_key: str | None = None,
    admin_api_key: str | None = None,
    allow_sqlite_fallback: bool | None = None,
) -> FastAPI:
    """Create a fully wired FastAPI instance (supports isolated temporary DBs for QA testing)."""
    owns_custom_engine = database_url is not None
    fresh_demo = env_is_truthy(os.getenv("GUARDIAN_FRESH_DEMO"), default=False)
    isolated_state = owns_custom_engine or fresh_demo
    ephemeral_dir: Path | None = Path(tempfile.mkdtemp(prefix="ssg_state_")) if isolated_state else None

    runtime: DatabaseRuntime = (
        create_db_runtime(database_url, allow_sqlite_fallback=allow_sqlite_fallback)
        if owns_custom_engine
        else default_runtime
    )
    db_engine: Engine = runtime.engine
    session_factory: sessionmaker[Session] = runtime.session_factory

    configured_stale_sec = (
        stale_threshold_seconds
        if stale_threshold_seconds is not None
        else float(os.getenv("GUARDIAN_STALE_SECONDS", "90.0"))
    )
    configured_hw_lease_sec = float(os.getenv("GUARDIAN_HARDWARE_LEASE_SECONDS", "120.0"))
    configured_device_key = (
        device_api_key if device_api_key is not None else os.getenv("DEVICE_API_KEY", "").strip()
    )
    configured_admin_key = (
        admin_api_key if admin_api_key is not None else os.getenv("ADMIN_API_KEY", "").strip()
    )
    cors_origins, cors_regex = build_cors_settings()

    ws_manager = ConnectionManager()

    # Bounded runtime caches attached to app.state (protected by state_lock across worker threads & event loop)
    state_lock = threading.RLock()
    latest_risk_cache: dict[tuple[str, str], RiskAssessmentPayload] = {}
    risk_by_reading_id: OrderedDict[int, RiskAssessmentPayload] = OrderedDict()
    last_ingested_wallclock: dict[tuple[str, str, str], datetime] = {}
    zone_history_cache: dict[tuple[str, str, bool], list[SensorReadingPayload]] = {}
    latest_zone_payload_cache: dict[tuple[str, str, bool], SensorReadingPayload] = {}
    batch_meta_cache: dict[str, tuple[float, str, str]] = {}  # batch_id -> (mono_ts, grain_type, start_date)
    hw_lease_state: dict[str, Any] = {"until": None, "paused_for_demo": False, "saved_until": None}

    # Phase 1 & 2 zero-blocking runtime trackers
    calibration_store = SensorCalibrationStore(
        (ephemeral_dir / "sensor_calibration.json") if ephemeral_dir is not None else None
    )
    reliability_tracker = SensorReliabilityTracker(expected_interval_sec=10.0)
    mq135_states: OrderedDict[str, MQ135StreamState] = OrderedDict()
    batch_exposure_states: dict[str, BatchExposureState] = {}

    # Phase 3 stateful & async analytics engines
    spc_state_path = (
        (ephemeral_dir / "ewma_cusum_state.json")
        if ephemeral_dir is not None
        else (BACKEND_DIR / "artifacts" / "ewma_cusum_state.json")
    )
    spc_manager = EWMACusumManager(grain_type="paddy", persist_path=spc_state_path)
    hotspot_detector = SpatialHotspotDetector(min_persistence_steps=2, delta_threshold_c=2.8, mod_z_threshold=2.4)
    anomaly_scorer = AsyncAnomalyScorer()
    analytics_worker = AsyncAnalyticsCacheWorker(anomaly_scorer=anomaly_scorer, refresh_min_interval_sec=4.0)

    def _get_batch_exposure_state(batch_id: str, batch_row: GrainBatch | None = None) -> BatchExposureState:
        with state_lock:
            st = batch_exposure_states.get(batch_id)
            if st is None:
                st = BatchExposureState(
                    safe_temp_limit_c=float(batch_row.safe_temp_limit_c or 30.0) if batch_row else 30.0,
                    safe_moisture_limit_pct=float(batch_row.safe_moisture_limit_pct or 14.0) if batch_row else 14.0,
                    safe_rh_limit_pct=float(batch_row.safe_rh_limit_pct or 70.0) if batch_row else 70.0,
                    degree_hours_above_safe_temp=float(batch_row.cum_degree_hours_above_safe or 0.0) if batch_row else 0.0,
                    hours_above_safe_moisture=float(batch_row.cum_hours_above_safe_moisture or 0.0) if batch_row else 0.0,
                    hours_above_safe_rh=float(batch_row.cum_hours_above_safe_rh or 0.0) if batch_row else 0.0,
                    hours_in_condensation_risk=float(batch_row.cum_hours_condensation_risk or 0.0) if batch_row else 0.0,
                    hours_in_gas_risk=float(batch_row.cum_hours_gas_risk or 0.0) if batch_row else 0.0,
                )
                batch_exposure_states[batch_id] = st
            return st

    def _build_exposure_payload(batch_id: str, batch_row: GrainBatch | None = None) -> ExposureMetricsPayload:
        with state_lock:
            snap = _get_batch_exposure_state(batch_id, batch_row).snapshot()
        return ExposureMetricsPayload(
            degree_hours_above_safe_temp=snap.degree_hours_above_safe_temp,
            hours_above_safe_moisture=snap.hours_above_safe_moisture,
            hours_above_safe_rh=snap.hours_above_safe_rh,
            hours_in_condensation_risk=snap.hours_in_condensation_risk,
            hours_in_gas_risk=snap.hours_in_gas_risk,
            safe_temp_limit_c=snap.safe_temp_limit_c,
            safe_moisture_limit_pct=snap.safe_moisture_limit_pct,
            safe_rh_limit_pct=snap.safe_rh_limit_pct,
        )

    def _persist_exposure_to_db(db: Session, batch_ids: set[str] | list[str]) -> None:
        snapshots: list[tuple[str, Any]] = []
        with state_lock:
            for bid in batch_ids:
                st = batch_exposure_states.get(bid)
                if st is not None:
                    snapshots.append((bid, st.snapshot()))
        for bid, snap in snapshots:
            db.execute(
                update(GrainBatch)
                .where(GrainBatch.batch_id == bid)
                .values(
                    cum_degree_hours_above_safe=snap.degree_hours_above_safe_temp,
                    cum_hours_above_safe_moisture=snap.hours_above_safe_moisture,
                    cum_hours_above_safe_rh=snap.hours_above_safe_rh,
                    cum_hours_condensation_risk=snap.hours_in_condensation_risk,
                    cum_hours_gas_risk=snap.hours_in_gas_risk,
                )
            )

    def _flush_persistent_analytics_state() -> None:
        with session_factory() as db:
            with state_lock:
                bids = list(batch_exposure_states.keys())
            if bids:
                _persist_exposure_to_db(db, bids)
            with state_lock:
                spc_manager.save_to_db(db, only_dirty=False)
            db.commit()
        with state_lock:
            spc_manager.save_to_disk()

    def _hw_lease_remaining(now_ref: datetime | None = None) -> float:
        with state_lock:
            if hw_lease_state.get("paused_for_demo"):
                return 0.0
            until = hw_lease_state["until"]
        if until is None:
            return 0.0
        ref = now_ref or datetime.now(timezone.utc)
        return max(0.0, (until - ref).total_seconds())

    def _is_hw_lease_active(now_ref: datetime | None = None) -> bool:
        with state_lock:
            paused = bool(hw_lease_state.get("paused_for_demo"))
        return (not paused) and (_hw_lease_remaining(now_ref) > 0.0)

    def _refresh_hw_lease(now_ref: datetime | None = None) -> None:
        ref = now_ref or datetime.now(timezone.utc)
        expiry = ref + timedelta(seconds=configured_hw_lease_sec)
        with state_lock:
            hw_lease_state["until"] = expiry
            hw_lease_state["saved_until"] = expiry

    def _restore_hw_lease_after_demo() -> None:
        now_ref = datetime.now(timezone.utc)
        with state_lock:
            if hw_lease_state.get("paused_for_demo"):
                hw_lease_state["paused_for_demo"] = False
                saved = hw_lease_state.get("saved_until")
                if isinstance(saved, datetime) and saved > now_ref:
                    hw_lease_state["until"] = saved

    def _get_cached_mq_state(sensor_id: str) -> MQ135StreamState:
        st = mq135_states.get(sensor_id)
        if st is None:
            st = MQ135StreamState()
            mq135_states[sensor_id] = st
            while len(mq135_states) > MAX_TRACKED_MQ135_SENSORS:
                mq135_states.popitem(last=False)
        else:
            mq135_states.move_to_end(sensor_id)
        return st

    def _get_cached_batch_context(
        db: Session, batch_id: str, ref_timestamp_iso: str | None = None
    ) -> dict[str, Any]:
        now_mono = time.monotonic()
        with state_lock:
            cached_entry = batch_meta_cache.get(batch_id)
        if cached_entry is not None and (now_mono - cached_entry[0]) < 60.0:
            _, raw_grain_type, start_date_str = cached_entry
        else:
            batch = db.get(GrainBatch, batch_id)
            if batch is None:
                return {
                    "batch_id": batch_id,
                    "grain_type": "paddy",
                    "storage_days": float(PRIMARY_STORAGE_DAYS),
                }
            raw_grain_type = batch.grain_type
            start_date_str = batch.start_date
            with state_lock:
                batch_meta_cache[batch_id] = (now_mono, raw_grain_type, start_date_str)

        grain_type: GrainType = "wheat" if raw_grain_type == "wheat" else "paddy"
        storage_days = float(PRIMARY_STORAGE_DAYS)
        try:
            start_d = date.fromisoformat(start_date_str[:10])
            ref_d = (
                parse_utc_timestamp(ref_timestamp_iso).date()
                if ref_timestamp_iso
                else datetime.now(timezone.utc).date()
            )
            storage_days = float(max(0, min(730, (ref_d - start_d).days)))
        except ValueError:
            storage_days = float(PRIMARY_STORAGE_DAYS)

        return {
            "batch_id": batch_id,
            "grain_type": grain_type,
            "storage_days": storage_days,
        }

    def _ensure_zone_cache(db: Session, batch_id: str, zone_id: str, is_hw: bool) -> list[SensorReadingPayload]:
        key = (batch_id, zone_id, is_hw)
        if not batch_id.startswith("WH-"):
            with state_lock:
                cached = zone_history_cache.get(key)
                if cached is not None:
                    return list(cached)

        source_clause = (
            SensorReadingRecord.source_mode.in_(HARDWARE_SOURCE_MODES)
            if is_hw
            else SensorReadingRecord.source_mode.notin_(HARDWARE_SOURCE_MODES)
        )
        order_clauses = (
            (SensorReadingRecord.id.desc(),)
            if is_hw
            else (SensorReadingRecord.timestamp.desc(), SensorReadingRecord.id.desc())
        )
        rows = (
            db.execute(
                select(SensorReadingRecord)
                .where(
                    SensorReadingRecord.batch_id == batch_id,
                    SensorReadingRecord.zone_id == zone_id,
                    SensorReadingRecord.is_quarantined.is_(False),
                    source_clause,
                )
                .order_by(*order_clauses)
                .limit(RECENT_ZONE_HISTORY_WINDOW)
            )
            .scalars()
            .all()
        )
        history_list = [_record_to_payload(r) for r in reversed(rows)]
        if not batch_id.startswith("WH-"):
            with state_lock:
                zone_history_cache[key] = history_list
                if history_list:
                    latest_zone_payload_cache[key] = history_list[-1]
        return list(history_list)

    def _cache_reading_risk(reading_db_id: int, risk: RiskAssessmentPayload) -> None:
        with state_lock:
            latest_risk_cache[(risk.batch_id, risk.zone_id)] = risk
            risk_by_reading_id[reading_db_id] = risk
            risk_by_reading_id.move_to_end(reading_db_id)
            while len(risk_by_reading_id) > MAX_CACHED_READING_EVALS:
                risk_by_reading_id.popitem(last=False)

    def _current_zone_levels(batch_id: str) -> dict[str, str]:
        levels: dict[str, str] = {}
        with state_lock:
            for zid in ORDERED_ZONES:
                cached = latest_risk_cache.get((batch_id, zid))
                if cached is not None:
                    levels[zid] = cached.risk_level
        return levels

    def _ingest_batch_sync(
        db: Session,
        items: list[SensorReadingPayload],
    ) -> tuple[list[tuple[IngestedItemSummary, AlertResponse | None]], int, bool, bool]:
        """Fast batched ingestion pipeline (<5 SQL round-trips per 3-zone batch) with hardware lease enforcement."""
        accepted_events: list[tuple[IngestedItemSummary, AlertResponse | None]] = []
        duplicates_skipped = 0
        now_wall = datetime.now(timezone.utc)
        now_received_iso = utc_now_iso(now_wall)

        has_hw = any(it.source_mode in HARDWARE_SOURCE_MODES for it in items)
        with state_lock:
            demo_override_running = bool(
                hw_lease_state.get("paused_for_demo") and simulator_manager.get_status().running
            )
            if has_hw:
                if demo_override_running:
                    # Record hardware activity for instant resume, without interrupting explicit Alarm Race override
                    hw_lease_state["saved_until"] = now_wall + timedelta(seconds=configured_hw_lease_sec)
                else:
                    hw_lease_state["paused_for_demo"] = False
                    _refresh_hw_lease(now_wall)
            elif hw_lease_state.get("paused_for_demo") and not simulator_manager.get_status().running:
                pass

        lease_active = _is_hw_lease_active(now_wall)
        suppressed_virtual = False
        candidate_items: list[SensorReadingPayload] = []
        for it in items:
            if demo_override_running and it.source_mode in HARDWARE_SOURCE_MODES:
                continue
            if lease_active and it.source_mode not in HARDWARE_SOURCE_MODES:
                suppressed_virtual = True
                continue
            candidate_items.append(it)

        if not candidate_items:
            return [], 0, has_hw, suppressed_virtual

        # 1. O(N) intra-request deduplication + single batched SQL duplicate lookup
        deduped_items: list[SensorReadingPayload] = []
        seen_in_req: set[tuple[str, int]] = set()
        for it in candidate_items:
            pair = (it.sensor_id, it.seq_id)
            if pair in seen_in_req:
                duplicates_skipped += 1
                continue
            seen_in_req.add(pair)
            deduped_items.append(it)

        existing_pairs: set[tuple[str, int]] = set()
        if deduped_items:
            lookup_pairs = [(it.sensor_id, it.seq_id) for it in deduped_items]
            existing_rows = db.execute(
                select(SensorReadingRecord.sensor_id, SensorReadingRecord.seq_id).where(
                    tuple_(SensorReadingRecord.sensor_id, SensorReadingRecord.seq_id).in_(lookup_pairs)
                )
            ).all()
            existing_pairs = {(str(s), int(q)) for s, q in existing_rows}

        fresh_items: list[SensorReadingPayload] = []
        for it in deduped_items:
            if (it.sensor_id, it.seq_id) in existing_pairs:
                duplicates_skipped += 1
            else:
                fresh_items.append(it)

        if not fresh_items:
            return [], duplicates_skipped, has_hw, suppressed_virtual

        # Pre-map sibling zones arriving in the same batch so cross-zone delta-T sees simultaneous peers
        intra_batch_by_zone: dict[tuple[str, str, bool], SensorReadingPayload] = {}
        for it in fresh_items:
            intra_batch_by_zone[(it.batch_id, it.zone_id, it.source_mode in HARDWARE_SOURCE_MODES)] = it

        staged_records: list[SensorReadingRecord] = []
        staged_evals: list[tuple[SensorReadingPayload, SensorReadingRecord, RiskAssessmentPayload, RiskAlert | None]] = []
        staged_zone_levels: dict[str, dict[str, str]] = {}
        dirty_exposure_batches: set[str] = set()

        for item in fresh_items:
            is_hw = item.source_mode in HARDWARE_SOURCE_MODES
            zone_hist = _ensure_zone_cache(db, item.batch_id, item.zone_id, is_hw)
            recent_history = list(zone_hist)

            peer_readings: list[SensorReadingPayload] = []
            for peer_zone in ORDERED_ZONES:
                if peer_zone == item.zone_id:
                    continue
                peer_key = (item.batch_id, peer_zone, is_hw)
                with state_lock:
                    cached_peer = latest_zone_payload_cache.get(peer_key)
                peer_payload = intra_batch_by_zone.get(peer_key) or cached_peer
                if peer_payload is None:
                    peer_hist = _ensure_zone_cache(db, item.batch_id, peer_zone, is_hw)
                    peer_payload = peer_hist[-1] if peer_hist else None
                if peer_payload is not None:
                    peer_readings.append(peer_payload)

            # Phase 1: O(1) in-memory sensor validation + reliability & quarantine tracking (0 extra SQL round-trips!)
            prev_valid = next(
                (r for r in reversed(recent_history) if r.sensor_status == "ok" and r.temperature_c is not None),
                None,
            )
            peer_air_temp = next(
                (p.temperature_c for p in peer_readings if p.temperature_c is not None and p.sensor_status == "ok"),
                None,
            )
            batch_ctx = _get_cached_batch_context(db, item.batch_id, item.timestamp)

            with state_lock:
                validate_temperature_reading(
                    sensor_id=item.sensor_id,
                    raw_temp_c=item.temperature_c,
                    timestamp=item.timestamp,
                    prev_valid_temp_c=prev_valid.temperature_c if prev_valid else None,
                    prev_valid_timestamp=prev_valid.timestamp if prev_valid else None,
                    calibration_store=calibration_store,
                    enforce_roc_spike=not is_hw,
                    enforce_warehouse_air_bounds=True,
                )
                rel_rep = reliability_tracker.record_reading(
                    sensor_id=item.sensor_id,
                    zone_id=item.zone_id,
                    seq_id=item.seq_id,
                    timestamp=item.timestamp,
                    temp_c=item.temperature_c,
                    rh_pct=item.humidity_pct,
                    probe_temp_c=item.grain_probe_temp_c,
                    gas_ppm=item.gas_proxy_ppm if item.gas_proxy_ppm is not None else item.mq135_ppm,
                    sensor_status=item.sensor_status,
                    source_mode=item.source_mode,
                    colocated_peer_temp_c=peer_air_temp,
                )
                mq_state = _get_cached_mq_state(item.sensor_id)

                exp_snap = _get_batch_exposure_state(item.batch_id).snapshot()
                batch_levels = staged_zone_levels.setdefault(item.batch_id, _current_zone_levels(item.batch_id))
                if rel_rep.is_quarantined:
                    # Skip SPC/hotspot updates on reliability-quarantined readings so faults never poison trackers.
                    q_code = rel_rep.primary_fault or "SENSOR_FAULT"
                    risk = build_fault_risk(
                        batch_id=item.batch_id,
                        zone_id=item.zone_id,
                        timestamp=item.timestamp,
                        reason=f"Sensor quarantined due to {q_code} (reliability {rel_rep.reliability_score:.1f}/100).",
                        fixed_threshold_triggered=bool(
                            (item.temperature_c is not None and item.temperature_c > 35.0)
                            or (item.humidity_pct is not None and item.humidity_pct > 75.0)
                        ),
                        data_status="DATA_UNAVAILABLE",
                        grain_type=batch_ctx["grain_type"],
                        peer_zone_levels=batch_levels,
                        quarantine_reason=q_code,
                        detected_faults=rel_rep.detected_faults,
                        reliability_score=rel_rep.reliability_score,
                    )
                else:
                    risk = evaluate_zone(
                        current_reading=item,
                        recent_history=recent_history,
                        peer_zone_readings=peer_readings,
                        batch_context=batch_ctx,
                        peer_risk_levels=batch_levels,
                        calibration_store=calibration_store,
                        mq135_state=mq_state,
                        reliability_score=rel_rep.reliability_score,
                        spc_manager=spc_manager,
                        hotspot_detector=hotspot_detector,
                        anomaly_scorer=anomaly_scorer,
                        exposure_hours_high_rh=exp_snap.hours_above_safe_rh,
                        exposure_degree_hours=exp_snap.degree_hours_above_safe_temp,
                        predicted_breach_eta_hours=analytics_worker.peek_cached_breach_eta(item.batch_id, item.zone_id),
                    )
                batch_levels[item.zone_id] = risk.risk_level

                # Phase 2: O(1) in-memory cumulative exposure integration (skips quarantined readings automatically)
                eff_moisture = (
                    item.grain_moisture_measured
                    if item.grain_moisture_measured is not None
                    else (
                        item.moisture_mid
                        if item.zone_id == "ZONE-MID" and item.moisture_mid is not None
                        else (
                            item.moisture_lower
                            if item.zone_id == "ZONE-LOWER" and item.moisture_lower is not None
                            else risk.estimated_emc_pct
                        )
                    )
                )
                eff_gas = item.gas_proxy_ppm if item.gas_proxy_ppm is not None else item.mq135_ppm
                exp_state_obj = _get_batch_exposure_state(item.batch_id)
                before_exp = exp_state_obj.snapshot()
                after_exp = integrate_reading_exposure(
                    exp_state_obj,
                    zone_id=item.zone_id,
                    timestamp=item.timestamp,
                    temp_c=risk.calibrated_temp_c if risk.calibrated_temp_c is not None else item.temperature_c,
                    rh_pct=item.humidity_pct,
                    moisture_pct=eff_moisture,
                    gas_ppm=eff_gas,
                    is_quarantined=risk.is_quarantined or risk.risk_level == "DATA_UNAVAILABLE",
                )
                if after_exp != before_exp:
                    dirty_exposure_batches.add(item.batch_id)

            health_str = (
                json.dumps(item.sensor_health, ensure_ascii=False)
                if isinstance(item.sensor_health, dict)
                else (str(item.sensor_health) if item.sensor_health is not None else None)
            )
            record = SensorReadingRecord(
                warehouse_id=item.warehouse_id,
                zone_id=item.zone_id,
                batch_id=item.batch_id,
                sensor_id=item.sensor_id,
                seq_id=item.seq_id,
                timestamp=item.timestamp,
                received_at=now_received_iso,
                temperature_c=item.temperature_c,
                humidity_pct=item.humidity_pct,
                grain_probe_temp_c=item.grain_probe_temp_c,
                gas_proxy_ppm=item.gas_proxy_ppm if item.gas_proxy_ppm is not None else item.mq135_ppm,
                grain_moisture_measured=item.grain_moisture_measured,
                moisture_mid=item.moisture_mid,
                moisture_lower=item.moisture_lower,
                mq135_raw=item.mq135_raw,
                mq135_ppm=item.mq135_ppm,
                sensor_health=health_str,
                is_quarantined=bool(risk.is_quarantined),
                quarantine_reason=risk.quarantine_reason,
                calibrated_temp_c=risk.calibrated_temp_c,
                source_mode=item.source_mode,
                buffered_offline=item.buffered_offline,
                sensor_status=item.sensor_status,
            )
            staged_records.append(record)

            alert_row: RiskAlert | None = None
            if _should_persist_alert(risk):
                alert_row = RiskAlert(
                    batch_id=risk.batch_id,
                    zone_id=risk.zone_id,
                    timestamp=risk.timestamp,
                    data_status=risk.data_status,
                    risk_level=risk.risk_level,
                    physics_score=risk.physics_score,
                    ml_risk_prob_12h=risk.ml_risk_prob_12h,
                    forecast_temp_6h=risk.forecast_temp_6h,
                    forecast_rh_6h=risk.forecast_rh_6h,
                    disagreement_flag=risk.disagreement_flag,
                    fixed_threshold_triggered=risk.fixed_threshold_triggered,
                    explanation_json=_build_explanation_json(risk),
                    reason_code=risk.reason_code or (risk.quarantine_reason if risk.is_quarantined else f"RISK_{risk.risk_level}"),
                    explanation_en=risk.explanation.en if risk.explanation else risk.alert_english,
                    explanation_te=risk.explanation.te if risk.explanation else risk.alert_telugu,
                    evidence_json=json.dumps(risk.evidence, ensure_ascii=False) if risk.evidence else None,
                    recommended_action_en=risk.recommended_action.en if risk.recommended_action else None,
                    recommended_action_te=risk.recommended_action.te if risk.recommended_action else None,
                    status="OPEN",
                )

            staged_evals.append((item, record, risk, alert_row))

        # 2. Single batched INSERT flush + COMMIT (eliminates per-row SAVEPOINT round-trips)
        try:
            db.add_all(staged_records)
            alerts_to_add = [al for _, _, _, al in staged_evals if al is not None]
            if alerts_to_add:
                db.add_all(alerts_to_add)
            if dirty_exposure_batches:
                _persist_exposure_to_db(db, dirty_exposure_batches)
            db.flush()
            db.commit()
        except IntegrityError:
            db.rollback()
            # Concurrent race fallback: insert surviving non-duplicate rows individually
            with state_lock:
                zone_history_cache.clear()
                latest_zone_payload_cache.clear()
                latest_risk_cache.clear()
            surviving_evals: list[tuple[SensorReadingPayload, SensorReadingRecord, RiskAssessmentPayload, RiskAlert | None]] = []
            surviving_batches: set[str] = set()
            for item, record, risk, alert_row in staged_evals:
                try:
                    with db.begin_nested():
                        db.add(record)
                        db.flush()
                except IntegrityError:
                    duplicates_skipped += 1
                    continue
                if alert_row is not None:
                    db.add(alert_row)
                    db.flush()
                surviving_evals.append((item, record, risk, alert_row))
                if item.batch_id in dirty_exposure_batches:
                    surviving_batches.add(item.batch_id)
            if surviving_batches:
                _persist_exposure_to_db(db, surviving_batches)
            db.commit()
            staged_evals = surviving_evals

        for item, record, risk, alert_row in staged_evals:
            is_hw_committed = item.source_mode in HARDWARE_SOURCE_MODES
            with state_lock:
                z_key = (item.batch_id, item.zone_id, is_hw_committed)
                if not risk.is_quarantined:
                    live_hist = zone_history_cache.setdefault(z_key, [])
                    if not live_hist or (live_hist[-1].sensor_id, live_hist[-1].seq_id) != (item.sensor_id, item.seq_id):
                        live_hist.append(item)
                        if len(live_hist) > RECENT_ZONE_HISTORY_WINDOW:
                            del live_hist[:-RECENT_ZONE_HISTORY_WINDOW]
                latest_zone_payload_cache[z_key] = item
                last_ingested_wallclock[(item.warehouse_id, item.batch_id, item.zone_id)] = now_wall
            _cache_reading_risk(record.id, risk)
            hydrated_alert = _hydrate_alert(alert_row) if alert_row is not None else None
            summary = IngestedItemSummary(
                reading=item,
                risk=risk,
                alert_id=alert_row.alert_id if alert_row is not None else None,
            )
            accepted_events.append((summary, hydrated_alert))

        return accepted_events, duplicates_skipped, has_hw, suppressed_virtual

    async def _broadcast_ingested_events(
        events: list[tuple[IngestedItemSummary, AlertResponse | None]],
    ) -> None:
        for summary, hydrated_alert in events:
            guardian_triggered = summary.risk.risk_level in ("MODERATE", "HIGH", "CRITICAL")
            twin = summary.risk.hardware_twin or build_hardware_twin(
                _current_zone_levels(summary.reading.batch_id)
            )
            await ws_manager.broadcast_event(
                "reading_ingested",
                {
                    "reading": summary.reading.model_dump(mode="json"),
                    "risk": summary.risk.model_dump(mode="json"),
                    "hardware_twin": twin.model_dump(mode="json"),
                    "alert_id": summary.alert_id,
                    "live_race": {
                        "zone_id": summary.reading.zone_id,
                        "timestamp": summary.reading.timestamp,
                        "guardian_early_warning": guardian_triggered,
                        "fixed_threshold_triggered": summary.risk.fixed_threshold_triggered,
                        "guardian_fault_guarded": summary.risk.risk_level == "DATA_UNAVAILABLE",
                        "physics_score": summary.risk.physics_score,
                        "ml_risk_prob_12h": summary.risk.ml_risk_prob_12h,
                        "forecast_temp_6h": summary.risk.forecast_temp_6h,
                        "forecast_rh_6h": summary.risk.forecast_rh_6h,
                        "risk_level": summary.risk.risk_level,
                    },
                },
            )
            if hydrated_alert is not None:
                await ws_manager.broadcast_event(
                    "alert_created",
                    hydrated_alert.model_dump(mode="json"),
                )

    def _build_zone_cards(
        db: Session,
        *,
        warehouse_id: str,
        batch_id: str,
        grain_type: GrainType,
        batch_ctx: dict[str, Any],
        threshold_sec: float,
        now_utc: datetime,
    ) -> tuple[list[ZoneOverviewCard], HardwareTwinState]:
        now_iso = utc_now_iso(now_utc)
        zone_meta: dict[str, tuple[str, str]] = {z: (layer, label) for z, layer, label in PRIMARY_ZONES}
        for z_row in (
            db.execute(select(StorageZone).where(StorageZone.warehouse_id == warehouse_id))
            .scalars()
            .all()
        ):
            default_layer, default_label = zone_meta.get(z_row.zone_id, ("Middle", z_row.zone_id))
            zone_meta[z_row.zone_id] = (
                z_row.layer_position or default_layer,
                z_row.label or default_label,
            )

        latest_rows: dict[ZoneId, SensorReadingRecord | None] = {}
        latest_payloads: dict[ZoneId, SensorReadingPayload] = {}
        latest_reading_dts: dict[ZoneId, datetime] = {}
        latest_arrived_dts: dict[ZoneId, datetime] = {}
        lease_active = _is_hw_lease_active(now_utc)

        for zone_id in ORDERED_ZONES:
            base_filter = (
                SensorReadingRecord.warehouse_id == warehouse_id,
                SensorReadingRecord.batch_id == batch_id,
                SensorReadingRecord.zone_id == zone_id,
            )
            row: SensorReadingRecord | None = None
            if lease_active:
                # While hardware priority lease is active, strictly select latest ingested hardware row by id DESC
                row = (
                    db.execute(
                        select(SensorReadingRecord)
                        .where(*base_filter, SensorReadingRecord.source_mode.in_(HARDWARE_SOURCE_MODES))
                        .order_by(SensorReadingRecord.id.desc())
                        .limit(1)
                    )
                    .scalars()
                    .first()
                )

            if row is None:
                newest_by_id = (
                    db.execute(
                        select(SensorReadingRecord)
                        .where(*base_filter)
                        .order_by(SensorReadingRecord.id.desc())
                        .limit(1)
                    )
                    .scalars()
                    .first()
                )
                if newest_by_id is not None and newest_by_id.source_mode in HARDWARE_SOURCE_MODES:
                    # Never hide the most recently ingested hardware row behind older synthetic rows with drifted/future timestamps
                    row = newest_by_id
                elif newest_by_id is not None:
                    row = (
                        db.execute(
                            select(SensorReadingRecord)
                            .where(*base_filter)
                            .order_by(SensorReadingRecord.timestamp.desc(), SensorReadingRecord.id.desc())
                            .limit(1)
                        )
                        .scalars()
                        .first()
                    )

            latest_rows[zone_id] = row
            if row is not None:
                payload_obj = _record_to_payload(row)
                latest_payloads[zone_id] = payload_obj
                reading_dt = parse_utc_timestamp(payload_obj.timestamp)
                latest_reading_dts[zone_id] = reading_dt
                if row.received_at:
                    try:
                        arrived_dt = parse_utc_timestamp(row.received_at)
                    except ValueError:
                        with state_lock:
                            arrived_dt = last_ingested_wallclock.get((warehouse_id, batch_id, zone_id)) or reading_dt
                else:
                    with state_lock:
                        arrived_dt = last_ingested_wallclock.get((warehouse_id, batch_id, zone_id)) or reading_dt
                latest_arrived_dts[zone_id] = arrived_dt

        hw_arrived_dts = [
            latest_arrived_dts[z]
            for z, p in latest_payloads.items()
            if p.source_mode in HARDWARE_SOURCE_MODES and z in latest_arrived_dts
        ]
        max_hw_arrived_dt = max(hw_arrived_dts) if hw_arrived_dts else None
        virtual_reading_dts = [
            latest_reading_dts[z]
            for z, p in latest_payloads.items()
            if p.source_mode not in HARDWARE_SOURCE_MODES and z in latest_reading_dts
        ]
        max_virtual_peer_dt = max(virtual_reading_dts) if virtual_reading_dts else None
        zone_cards: list[ZoneOverviewCard] = []
        zone_levels: dict[str, str] = {}

        for zone_id in ORDERED_ZONES:
            layer_pos, label = zone_meta.get(zone_id, ("Middle", zone_id))
            row = latest_rows[zone_id]

            if row is None:
                missing_risk = build_fault_risk(
                    batch_id=batch_id,
                    zone_id=zone_id,
                    timestamp=now_iso,
                    reason="No sensor readings received yet for this storage zone.",
                    data_status="DATA_UNAVAILABLE",
                    grain_type=grain_type,
                )
                zone_levels[zone_id] = "DATA_UNAVAILABLE"
                zone_cards.append(
                    ZoneOverviewCard(
                        zone_id=zone_id,
                        layer_position=layer_pos,
                        label=label,
                        latest_reading=None,
                        risk=missing_risk,
                        freshness_seconds=None,
                        is_stale=True,
                        is_offline=True,
                    )
                )
                continue

            reading_payload = latest_payloads[zone_id]
            arrived_at = latest_arrived_dts[zone_id]
            wall_age = max(0.0, (now_utc - arrived_at).total_seconds())

            if reading_payload.source_mode in HARDWARE_SOURCE_MODES:
                # Use server arrival timestamps (received_at) for hardware staleness so Wokwi NTP clock drift never false-faults
                peer_lag = (
                    max(0.0, (max_hw_arrived_dt - arrived_at).total_seconds())
                    if max_hw_arrived_dt is not None
                    else 0.0
                )
            else:
                peer_lag = (
                    max(0.0, (max_virtual_peer_dt - latest_reading_dts[zone_id]).total_seconds())
                    if max_virtual_peer_dt is not None
                    else 0.0
                )
            freshness_sec = round(max(wall_age, peer_lag), 2)
            is_stale = freshness_sec > threshold_sec
            is_offline = reading_payload.sensor_status != "ok"

            with state_lock:
                cached_risk = risk_by_reading_id.get(row.id)
                if cached_risk is None:
                    fallback_cached = latest_risk_cache.get((reading_payload.batch_id, zone_id))
                    if fallback_cached is not None and fallback_cached.timestamp == reading_payload.timestamp:
                        cached_risk = fallback_cached
            if cached_risk is None:
                peers = [p for z, p in latest_payloads.items() if z != zone_id]
                zone_hist_for_eval = [
                    p
                    for p in _ensure_zone_cache(
                        db,
                        batch_id,
                        zone_id,
                        reading_payload.source_mode in HARDWARE_SOURCE_MODES,
                    )
                    if p.timestamp < reading_payload.timestamp and p.sensor_id == reading_payload.sensor_id
                ]
                cached_risk = evaluate_zone(
                    current_reading=reading_payload,
                    recent_history=zone_hist_for_eval,
                    peer_zone_readings=peers,
                    batch_context=batch_ctx,
                )
                _cache_reading_risk(row.id, cached_risk)

            if is_stale and cached_risk.risk_level != "DATA_UNAVAILABLE":
                effective_risk = build_fault_risk(
                    batch_id=reading_payload.batch_id,
                    zone_id=zone_id,
                    timestamp=reading_payload.timestamp,
                    reason=(
                        f"Stale telemetry stream ({freshness_sec:.1f}s gap exceeds "
                        f"{threshold_sec:.0f}s safety window)."
                    ),
                    data_status="DATA_UNAVAILABLE",
                    grain_type=grain_type,
                )
            else:
                effective_risk = cached_risk

            zone_levels[zone_id] = effective_risk.risk_level
            zone_cards.append(
                ZoneOverviewCard(
                    zone_id=zone_id,
                    layer_position=layer_pos,
                    label=label,
                    latest_reading=reading_payload,
                    risk=effective_risk,
                    freshness_seconds=freshness_sec,
                    is_stale=is_stale,
                    is_offline=is_offline or effective_risk.risk_level == "DATA_UNAVAILABLE",
                )
            )

        hardware_twin = build_hardware_twin(zone_levels)
        for card in zone_cards:
            card.risk = card.risk.model_copy(update={"hardware_twin": hardware_twin})
        return zone_cards, hardware_twin

    async def _simulator_ingest_callback(items: list[SensorReadingPayload]) -> dict[str, Any]:
        if _is_hw_lease_active():
            return {"accepted": 0, "duplicates_skipped": 0, "alerts_created": 0}

        def _sim_db_work() -> tuple[list[tuple[IngestedItemSummary, AlertResponse | None]], int]:
            with session_factory() as db:
                ev, sk, _, _ = _ingest_batch_sync(db, items)
                return ev, sk

        events, skipped = await run_in_threadpool(_sim_db_work)
        await _broadcast_ingested_events(events)
        for summary, _ in events:
            is_hw_ev = summary.reading.source_mode in HARDWARE_SOURCE_MODES
            with state_lock:
                z_hist = list(
                    zone_history_cache.get((summary.reading.batch_id, summary.reading.zone_id, is_hw_ev)) or []
                )
                meta_entry = batch_meta_cache.get(summary.reading.batch_id)
            ev_grain = str(meta_entry[1]) if meta_entry is not None else "paddy"
            if len(z_hist) >= 4:
                snap_samples = [
                    {
                        "timestamp": r.timestamp,
                        "temperature_c": r.temperature_c,
                        "humidity_pct": r.humidity_pct,
                        "moisture_pct": (
                            r.grain_moisture_measured
                            if r.grain_moisture_measured is not None
                            else (
                                r.moisture_mid
                                if summary.reading.zone_id == "ZONE-MID"
                                else (r.moisture_lower if summary.reading.zone_id == "ZONE-LOWER" else None)
                            )
                        ),
                        "gas_ppm": r.gas_proxy_ppm if r.gas_proxy_ppm is not None else r.mq135_ppm,
                        "is_quarantined": r.sensor_status != "ok",
                    }
                    for r in z_hist[-64:]
                ]
                analytics_worker.mark_dirty_and_schedule(
                    batch_id=summary.reading.batch_id,
                    zone_id=summary.reading.zone_id,
                    samples_snapshot=snap_samples,
                    grain_type=ev_grain,
                )
        alerts_created = sum(1 for _, alert in events if alert is not None)
        return {
            "accepted": len(events),
            "duplicates_skipped": skipped,
            "alerts_created": alerts_created,
        }

    simulator_manager = ScenarioSimulatorManager(
        session_factory=session_factory,
        ws_manager=ws_manager,
        ingest_callback=_simulator_ingest_callback,
        on_finish=_restore_hw_lease_after_demo,
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        Base.metadata.create_all(bind=db_engine)
        ensure_schema_columns(db_engine)
        install_immutability_guards_and_views(db_engine)
        with session_factory() as db:
            seed_initial_data(db)
            for b_row in db.execute(select(GrainBatch)).scalars().all():
                _get_batch_exposure_state(b_row.batch_id, b_row)
            spc_manager.load_from_db(db)
            for s_row in db.execute(select(SensorRegistryRecord)).scalars().all():
                if s_row.calibration_offset_c is not None:
                    calibration_store.set_offset(s_row.sensor_id, s_row.calibration_offset_c, persist=False)
            _get_cached_batch_context(db, PRIMARY_BATCH_ID)
            for _zid in ORDERED_ZONES:
                _ensure_zone_cache(db, PRIMARY_BATCH_ID, _zid, True)
                _ensure_zone_cache(db, PRIMARY_BATCH_ID, _zid, False)
        warmup_risk_engine()
        analytics_worker.initialize()
        yield
        try:
            _flush_persistent_analytics_state()
        except Exception as exc:
            logger.warning("Failed to flush persistent analytics state on shutdown: %s", exc)
            spc_manager.save_to_disk()
        await simulator_manager.stop()
        if owns_custom_engine:
            db_engine.dispose()
        if ephemeral_dir is not None and ephemeral_dir.exists():
            shutil.rmtree(ephemeral_dir, ignore_errors=True)

    application = FastAPI(
        title="Smart Storage Guardian API",
        description=(
            "AICUXORA 2027 (Agriculture PS-07) — Spoilage, Moisture Proxy & Mycotoxin-Risk "
            "Early Warning Backend with Supabase PostgreSQL / SQLite WAL Fallback, "
            "Hybrid Storage Physics + Random Forest Engine & Live WebSocket."
        ),
        version="2.0.0",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_origin_regex=cors_regex,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "Authorization",
            "X-Device-API-Key",
            "X-Admin-API-Key",
            "X-API-Key",
        ],
    )

    application.state.db_engine = db_engine
    application.state.session_factory = session_factory
    application.state.db_mode = runtime.db_mode
    application.state.db_fallback_reason = runtime.db_fallback_reason
    application.state.ws_manager = ws_manager
    application.state.simulator_manager = simulator_manager
    application.state.stale_seconds = configured_stale_sec
    application.state.hardware_lease_seconds = configured_hw_lease_sec
    application.state.device_api_key = configured_device_key
    application.state.admin_api_key = configured_admin_key
    application.state.cors_allowed_origins = cors_origins
    application.state.last_ingested_wallclock = last_ingested_wallclock
    application.state.hw_lease_state = hw_lease_state
    application.state.spc_manager = spc_manager
    application.state.calibration_store = calibration_store
    application.state.ephemeral_state_dir = ephemeral_dir
    application.state.flush_persistent_state = _flush_persistent_analytics_state

    def _get_app_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    def _ingest_in_worker_session(
        items: list[SensorReadingPayload],
    ) -> tuple[list[tuple[IngestedItemSummary, AlertResponse | None]], int, bool, bool]:
        with session_factory() as db:
            return _ingest_batch_sync(db, items)

    async def _handle_readings_ingest(
        payload: SensorReadingPayload | list[SensorReadingPayload],
    ) -> JSONResponse:
        is_single = isinstance(payload, SensorReadingPayload)
        items = [payload] if isinstance(payload, SensorReadingPayload) else payload

        if any(i.warehouse_id != PRIMARY_WAREHOUSE_ID or i.batch_id != PRIMARY_BATCH_ID for i in items):
            raise HTTPException(
                status_code=422,
                detail="Send additional warehouse packets to /api/fleet",
            )

        events, duplicates_skipped, has_hw, suppressed_virtual = await run_in_threadpool(
            _ingest_in_worker_session, items
        )

        with state_lock:
            paused_demo_active = bool(
                hw_lease_state.get("paused_for_demo") and simulator_manager.get_status().running
            )
        if has_hw and not paused_demo_active:
            await simulator_manager.pause_for_hardware()

        if is_single and duplicates_skipped == 1 and not events:
            single = items[0]
            return JSONResponse(
                status_code=409,
                content={
                    "detail": (
                        f"Duplicate reading for sensor_id='{single.sensor_id}' and "
                        f"seq_id={single.seq_id} already exists."
                    ),
                    "duplicate": True,
                    "sensor_id": single.sensor_id,
                    "seq_id": single.seq_id,
                },
            )

        if is_single and suppressed_virtual and not events:
            return JSONResponse(
                status_code=200,
                content={
                    "accepted": 0,
                    "duplicates_skipped": 0,
                    "alerts_created": 0,
                    "suppressed_by_hardware_lease": True,
                    "suppressed_by_demo_override": False,
                },
            )

        if not events and has_hw and paused_demo_active:
            return JSONResponse(
                status_code=200,
                content={
                    "accepted": 0,
                    "duplicates_skipped": duplicates_skipped,
                    "alerts_created": 0,
                    "suppressed_by_hardware_lease": False,
                    "suppressed_by_demo_override": True,
                    **({} if is_single else {"results": []}),
                },
            )

        if is_single and not events:
            return JSONResponse(
                status_code=200,
                content={
                    "accepted": 0,
                    "duplicates_skipped": duplicates_skipped,
                    "alerts_created": 0,
                    "suppressed_by_hardware_lease": suppressed_virtual,
                    "suppressed_by_demo_override": False,
                },
            )

        await _broadcast_ingested_events(events)
        for summary, _ in events:
            is_hw_ev = summary.reading.source_mode in HARDWARE_SOURCE_MODES
            with state_lock:
                z_hist = list(
                    zone_history_cache.get((summary.reading.batch_id, summary.reading.zone_id, is_hw_ev)) or []
                )
                meta_entry = batch_meta_cache.get(summary.reading.batch_id)
            ev_grain = str(meta_entry[1]) if meta_entry is not None else "paddy"
            if len(z_hist) >= 4:
                snap_samples = [
                    {
                        "timestamp": r.timestamp,
                        "temperature_c": r.temperature_c,
                        "humidity_pct": r.humidity_pct,
                        "moisture_pct": (
                            r.grain_moisture_measured
                            if r.grain_moisture_measured is not None
                            else (
                                r.moisture_mid
                                if summary.reading.zone_id == "ZONE-MID"
                                else (r.moisture_lower if summary.reading.zone_id == "ZONE-LOWER" else None)
                            )
                        ),
                        "gas_ppm": r.gas_proxy_ppm if r.gas_proxy_ppm is not None else r.mq135_ppm,
                        "is_quarantined": r.sensor_status != "ok",
                    }
                    for r in z_hist[-64:]
                ]
                analytics_worker.mark_dirty_and_schedule(
                    batch_id=summary.reading.batch_id,
                    zone_id=summary.reading.zone_id,
                    samples_snapshot=snap_samples,
                    grain_type=ev_grain,
                )
        alerts_created = sum(1 for _, alert in events if alert is not None)

        if is_single:
            summary, _ = events[0]
            body = SingleReadingIngestResponse(
                accepted=1,
                duplicates_skipped=0,
                alerts_created=alerts_created,
                reading=summary.reading,
                risk=summary.risk,
                alert_id=summary.alert_id,
            ).model_dump(mode="json")
            return JSONResponse(status_code=201, content=body)

        batch_body = BatchReadingIngestResponse(
            accepted=len(events),
            duplicates_skipped=duplicates_skipped,
            alerts_created=alerts_created,
            suppressed_by_hardware_lease=bool(suppressed_virtual and not events),
            suppressed_by_demo_override=bool(has_hw and paused_demo_active and not events),
            results=[summary for summary, _ in events],
        ).model_dump(mode="json")
        return JSONResponse(status_code=200, content=batch_body)

    @application.get("/api/health")
    def get_health(db: Session = Depends(_get_app_db)) -> dict[str, Any]:
        dialect = db_engine.dialect.name
        journal_mode = None
        if dialect == "sqlite":
            journal_mode = db.execute(text("PRAGMA journal_mode;")).scalar_one_or_none()
        else:
            db.execute(text("SELECT 1;"))

        now_utc = datetime.now(timezone.utc)
        risk_status = get_risk_engine_status()
        sim_status = simulator_manager.get_status()
        lease_rem = _hw_lease_remaining(now_utc)
        return {
            "status": "ok",
            "timestamp": utc_now_iso(now_utc),
            "db_mode": runtime.db_mode,
            "db_fallback_reason": runtime.db_fallback_reason,
            "database": {
                "dialect": dialect,
                "db_mode": runtime.db_mode,
                "db_fallback_reason": runtime.db_fallback_reason,
                "journal_mode": str(journal_mode).lower() if journal_mode else dialect,
                "tables_registered": len(Base.metadata.tables),
                "extended_tables_registered": len(Base.metadata.tables),
            },
            "ml_engine": risk_status,
            "edge_simulator": get_edge_sim_status(
                scenario_running=sim_status.running,
                hardware_lease_active=lease_rem > 0.0,
                hardware_lease_remaining_sec=lease_rem,
            ),
            "active_scenario": sim_status.model_dump(mode="json"),
            "websocket_clients": ws_manager.active_count,
            "disclaimer": HONEST_DISCLAIMER,
        }

    @application.post("/api/readings")
    async def post_readings(
        request: Request,
        payload: SensorReadingPayload | list[SensorReadingPayload],
        x_device_api_key: str | None = Header(default=None, alias="X-Device-API-Key"),
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> JSONResponse:
        items = [payload] if isinstance(payload, SensorReadingPayload) else payload
        all_virtual = bool(items) and all(i.source_mode == "virtual_silo" for i in items)
        require_device_api_key(
            request,
            application,
            x_device_api_key=x_device_api_key,
            x_api_key=x_api_key,
            authorization=authorization,
            allow_local_virtual_demo=True,
            all_virtual_silo=all_virtual,
        )
        return await _handle_readings_ingest(payload)

    @application.post("/api/device/readings")
    async def post_device_readings(
        request: Request,
        payload: SensorReadingPayload | list[SensorReadingPayload],
        x_device_api_key: str | None = Header(default=None, alias="X-Device-API-Key"),
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> JSONResponse:
        require_device_api_key(
            request,
            application,
            x_device_api_key=x_device_api_key,
            x_api_key=x_api_key,
            authorization=authorization,
        )
        return await _handle_readings_ingest(payload)

    @application.get("/api/dashboard/overview", response_model=DashboardOverviewResponse)
    def get_dashboard_overview(
        stale_seconds: float | None = Query(default=None, gt=0.0, le=86400.0),
        db: Session = Depends(_get_app_db),
    ) -> DashboardOverviewResponse:
        now_utc = datetime.now(timezone.utc)
        now_iso = utc_now_iso(now_utc)
        threshold_sec = stale_seconds if stale_seconds is not None else application.state.stale_seconds

        primary_wh = db.get(Warehouse, PRIMARY_WAREHOUSE_ID)
        if primary_wh is None:
            seed_initial_data(db)
            primary_wh = db.get(Warehouse, PRIMARY_WAREHOUSE_ID)
        assert primary_wh is not None

        primary_batch = db.get(GrainBatch, PRIMARY_BATCH_ID)
        batch_ctx = _compute_batch_context(db, PRIMARY_BATCH_ID)
        grain_type: GrainType = batch_ctx["grain_type"]
        storage_days = int(round(float(batch_ctx["storage_days"])))
        qty_mt = float(primary_batch.qty_mt) if primary_batch is not None else 480.0
        qr_payload = (
            primary_batch.qr_code_payload
            if primary_batch is not None and primary_batch.qr_code_payload
            else PRIMARY_QR_PAYLOAD
        )

        zone_cards, hardware_twin = _build_zone_cards(
            db,
            warehouse_id=PRIMARY_WAREHOUSE_ID,
            batch_id=PRIMARY_BATCH_ID,
            grain_type=grain_type,
            batch_ctx=batch_ctx,
            threshold_sec=threshold_sec,
            now_utc=now_utc,
        )

        open_alerts_count = int(
            db.execute(
                select(func.count(RiskAlert.alert_id)).where(
                    RiskAlert.batch_id == PRIMARY_BATCH_ID,
                    RiskAlert.status == "OPEN",
                )
            ).scalar_one()
            or 0
        )
        total_readings = int(
            db.execute(
                select(func.count(SensorReadingRecord.id)).where(
                    SensorReadingRecord.batch_id == PRIMARY_BATCH_ID
                )
            ).scalar_one()
            or 0
        )
        simulated_regions = build_simulated_telangana_regions(db)
        start_str = (
            (primary_batch.batch_start_date or primary_batch.start_date)
            if primary_batch is not None
            else now_iso
        )
        dur_metrics = compute_storage_duration(start_str, now_iso)
        exp_payload = _build_exposure_payload(PRIMARY_BATCH_ID, primary_batch)

        return DashboardOverviewResponse(
            generated_at=now_iso,
            warehouse_id=primary_wh.warehouse_id,
            warehouse_name=primary_wh.name,
            district=primary_wh.district,
            region_office=primary_wh.region_office,
            is_simulated=primary_wh.is_simulated,
            batch_id=PRIMARY_BATCH_ID,
            grain_type=grain_type,
            batch_start_date=dur_metrics.batch_start_iso,
            initial_moisture=float(primary_batch.initial_moisture) if (primary_batch and primary_batch.initial_moisture is not None) else 12.8,
            quantity=float(primary_batch.quantity if (primary_batch and primary_batch.quantity is not None) else qty_mt),
            batch_status=str(primary_batch.status) if (primary_batch and primary_batch.status) else "ACTIVE",
            storage_days=storage_days,
            storage_duration_hours=dur_metrics.storage_duration_hours,
            storage_duration_days=dur_metrics.storage_duration_days,
            exposure_metrics=exp_payload,
            qty_mt=qty_mt,
            qr_code_payload=qr_payload,
            stale_threshold_seconds=threshold_sec,
            active_alert_count=open_alerts_count,
            total_readings_ingested=total_readings,
            active_scenario=simulator_manager.get_status(),
            hardware_twin=hardware_twin,
            zones=zone_cards,
            simulated_telangana_regions=simulated_regions,
            disclaimer=HONEST_DISCLAIMER,
        )

    @application.get("/api/batches/{batch_id}", response_model=BatchDetailResponse)
    def get_batch_detail(
        batch_id: str,
        db: Session = Depends(_get_app_db),
    ) -> BatchDetailResponse:
        # Support either direct batch_id ("PADDY-2026-01") or QR payload ("SSG:TS-DEMO-01:PADDY-2026-01")
        lookup_id = batch_id.strip()
        batch = db.get(GrainBatch, lookup_id)
        if batch is None:
            batch = db.execute(
                select(GrainBatch).where(GrainBatch.qr_code_payload == lookup_id)
            ).scalar_one_or_none()
        if batch is None and ":" in lookup_id:
            batch = db.get(GrainBatch, lookup_id.rsplit(":", 1)[-1])
        if batch is None:
            raise HTTPException(status_code=404, detail=f"Grain batch '{batch_id}' not found.")

        zone_row = db.get(StorageZone, batch.zone_id)
        wh_id = zone_row.warehouse_id if zone_row is not None else PRIMARY_WAREHOUSE_ID
        wh_row = db.get(Warehouse, wh_id)
        wh_name = wh_row.name if wh_row is not None else "Smart Storage Guardian Node"

        batch_ctx = _compute_batch_context(db, batch.batch_id)
        grain_type: GrainType = batch_ctx["grain_type"]
        storage_days = int(round(float(batch_ctx["storage_days"])))

        zone_cards, hardware_twin = _build_zone_cards(
            db,
            warehouse_id=wh_id,
            batch_id=batch.batch_id,
            grain_type=grain_type,
            batch_ctx=batch_ctx,
            threshold_sec=application.state.stale_seconds,
            now_utc=datetime.now(timezone.utc),
        )
        open_alerts = int(
            db.execute(
                select(func.count(RiskAlert.alert_id)).where(
                    RiskAlert.batch_id == batch.batch_id,
                    RiskAlert.status == "OPEN",
                )
            ).scalar_one()
            or 0
        )
        total_readings = int(
            db.execute(
                select(func.count(SensorReadingRecord.id)).where(
                    SensorReadingRecord.batch_id == batch.batch_id
                )
            ).scalar_one()
            or 0
        )

        dur_metrics = compute_storage_duration(batch.batch_start_date or batch.start_date)
        exp_payload = _build_exposure_payload(batch.batch_id, batch)

        return BatchDetailResponse(
            batch_id=batch.batch_id,
            warehouse_id=wh_id,
            warehouse_name=wh_name,
            zone_id=batch.zone_id,
            grain_type=grain_type,
            batch_label=batch.batch_label,
            start_date=batch.start_date,
            batch_start_date=dur_metrics.batch_start_iso,
            initial_moisture=float(batch.initial_moisture) if batch.initial_moisture is not None else 12.8,
            quantity=float(batch.quantity) if batch.quantity is not None else float(batch.qty_mt),
            status=batch.status or "ACTIVE",
            storage_days=storage_days,
            storage_duration_hours=dur_metrics.storage_duration_hours,
            storage_duration_days=dur_metrics.storage_duration_days,
            exposure_metrics=exp_payload,
            qty_mt=float(batch.qty_mt),
            qr_code_payload=batch.qr_code_payload or f"SSG:{wh_id}:{batch.batch_id}",
            open_alert_count=open_alerts,
            total_readings=total_readings,
            latest_zones=zone_cards,
            hardware_twin=hardware_twin,
            disclaimer=HONEST_DISCLAIMER,
        )

    @application.get("/api/batches/{batch_id}/history", response_model=BatchHistoryResponse)
    def get_batch_history(
        batch_id: str,
        limit: int = Query(default=200, ge=1, le=2000),
        db: Session = Depends(_get_app_db),
    ) -> BatchHistoryResponse:
        lookup_id = batch_id.strip()
        batch_row = db.get(GrainBatch, lookup_id)
        if batch_row is None:
            batch_row = db.execute(
                select(GrainBatch).where(GrainBatch.qr_code_payload == lookup_id)
            ).scalar_one_or_none()
        if batch_row is None:
            raise HTTPException(status_code=404, detail=f"Grain batch '{batch_id}' not found.")
        resolved_batch_id = batch_row.batch_id
        batch_ctx = _compute_batch_context(db, resolved_batch_id)
        grain_type: GrainType = batch_ctx["grain_type"]
        storage_days = int(round(float(batch_ctx["storage_days"])))

        lease_active = _is_hw_lease_active()
        collected_rows: list[SensorReadingRecord] = []
        for zone_id in ORDERED_ZONES:
            z_rows: list[SensorReadingRecord] = []
            if lease_active:
                z_rows = list(
                    db.execute(
                        select(SensorReadingRecord)
                        .where(
                            SensorReadingRecord.batch_id == resolved_batch_id,
                            SensorReadingRecord.zone_id == zone_id,
                            SensorReadingRecord.source_mode.in_(HARDWARE_SOURCE_MODES),
                        )
                        .order_by(SensorReadingRecord.id.desc())
                        .limit(limit)
                    )
                    .scalars()
                    .all()
                )
            if not z_rows:
                z_rows = list(
                    db.execute(
                        select(SensorReadingRecord)
                        .where(
                            SensorReadingRecord.batch_id == resolved_batch_id,
                            SensorReadingRecord.zone_id == zone_id,
                        )
                        .order_by(SensorReadingRecord.timestamp.desc(), SensorReadingRecord.id.desc())
                        .limit(limit)
                    )
                    .scalars()
                    .all()
                )
            collected_rows.extend(z_rows)

        if lease_active and all(r.source_mode in HARDWARE_SOURCE_MODES for r in collected_rows):
            collected_rows.sort(key=lambda r: r.id)
        else:
            collected_rows.sort(key=lambda r: (r.timestamp, r.id))

        by_zone: dict[str, list[HistoryPoint]] = {z: [] for z in ORDERED_ZONES}
        series: list[HistoryPoint] = []

        if not collected_rows:
            return BatchHistoryResponse(
                batch_id=resolved_batch_id,
                grain_type=grain_type,
                storage_days=storage_days,
                limit_per_zone=limit,
                total_points=0,
                series=series,
                by_zone=by_zone,
                disclaimer=HONEST_DISCLAIMER,
            )

        payload_list = [_record_to_payload(r) for r in collected_rows]
        with state_lock:
            cached_map = {r.id: risk_by_reading_id.get(r.id) for r in collected_rows}
        if all(cached_map[r.id] is not None for r in collected_rows):
            risks = [cached_map[r.id] for r in collected_rows if cached_map[r.id] is not None]
        else:
            risks = evaluate_history_stream(payload_list, batch_context=batch_ctx)
            for row, evaluated in zip(collected_rows, risks, strict=True):
                _cache_reading_risk(row.id, evaluated)

        for payload_item, risk in zip(payload_list, risks, strict=True):
            pt = HistoryPoint(
                seq_id=payload_item.seq_id,
                zone_id=payload_item.zone_id,
                sensor_id=payload_item.sensor_id,
                timestamp=payload_item.timestamp,
                sensor_status=payload_item.sensor_status,
                buffered_offline=payload_item.buffered_offline,
                temperature_c=payload_item.temperature_c,
                humidity_pct=payload_item.humidity_pct,
                grain_probe_temp_c=payload_item.grain_probe_temp_c,
                gas_proxy_ppm=(
                    payload_item.gas_proxy_ppm
                    if payload_item.gas_proxy_ppm is not None
                    else payload_item.mq135_ppm
                ),
                dew_point_c=risk.dew_point_c,
                condensation_margin_c=risk.condensation_margin_c,
                estimated_emc_pct=risk.estimated_emc_pct,
                water_activity_proxy=risk.water_activity_proxy,
                cumulative_spoilage_index=risk.cumulative_spoilage_index,
                cross_zone_delta_t_c=risk.cross_zone_delta_t_c,
                physics_score=risk.physics_score,
                risk_score=risk.risk_score,
                ml_risk_prob_12h=risk.ml_risk_prob_12h,
                forecast_temp_6h=risk.forecast_temp_6h,
                forecast_rh_6h=risk.forecast_rh_6h,
                data_status=risk.data_status,
                risk_level=risk.risk_level,
                disagreement_flag=risk.disagreement_flag,
                fixed_threshold_triggered=risk.fixed_threshold_triggered,
            )
            series.append(pt)
            by_zone.setdefault(payload_item.zone_id, []).append(pt)

        return BatchHistoryResponse(
            batch_id=resolved_batch_id,
            grain_type=grain_type,
            storage_days=storage_days,
            limit_per_zone=limit,
            total_points=len(series),
            series=series,
            by_zone=by_zone,
            disclaimer=HONEST_DISCLAIMER,
        )

    @application.get("/api/alerts", response_model=list[AlertResponse])
    def get_alerts(
        status: str = Query(default="ALL"),
        limit: int = Query(default=50, ge=1, le=500),
        db: Session = Depends(_get_app_db),
    ) -> list[AlertResponse]:
        normalized = status.strip().upper()
        valid_filters = {"ALL", "OPEN", "ACKNOWLEDGED", "RESOLVED"}
        if normalized not in valid_filters:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid status filter {status!r}. Choose from {sorted(valid_filters)}.",
            )

        stmt = select(RiskAlert)
        if normalized != "ALL":
            stmt = stmt.where(RiskAlert.status == normalized)
        stmt = stmt.order_by(RiskAlert.alert_id.desc()).limit(limit)

        rows = db.execute(stmt).scalars().all()
        return [_hydrate_alert(r) for r in rows]

    @application.post("/api/inspections", response_model=InspectionResponse, status_code=201)
    async def create_inspection(
        request: Request,
        payload: InspectionCreate,
        x_admin_api_key: str | None = Header(default=None, alias="X-Admin-API-Key"),
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> InspectionResponse:
        require_operator_auth(
            request,
            application,
            demo_route=False,
            x_admin_api_key=x_admin_api_key,
            x_api_key=x_api_key,
            authorization=authorization,
        )
        def _create_inspection_sync() -> InspectionResponse:
            with session_factory() as db:
                if db.get(GrainBatch, payload.batch_id) is None:
                    raise HTTPException(status_code=404, detail="Unknown inspection batch")
                linked_status: str | None = None
                if payload.alert_id is not None:
                    alert_row = db.get(RiskAlert, payload.alert_id)
                    if alert_row is None:
                        raise HTTPException(
                            status_code=404,
                            detail=f"Linked alert_id={payload.alert_id} does not exist.",
                        )
                    if (alert_row.batch_id, alert_row.zone_id) != (payload.batch_id, payload.zone_id):
                        raise HTTPException(
                            status_code=409,
                            detail="Inspection batch and zone must match the alert",
                        )
                    alert_row.status = payload.alert_status
                    linked_status = alert_row.status

                created_at = utc_now_iso()
                log_row = InspectionLog(
                    alert_id=payload.alert_id,
                    batch_id=payload.batch_id,
                    zone_id=payload.zone_id,
                    inspector_name=payload.inspector_name.strip(),
                    finding=payload.finding.strip(),
                    action_taken=payload.action_taken.strip(),
                    photo_data_url=payload.photo_data_url,
                    created_at=created_at,
                )
                db.add(log_row)
                db.flush()

                actor_name = payload.inspector_name.strip()
                if payload.alert_id is not None and linked_status == "ACKNOWLEDGED":
                    append_event_log(
                        db,
                        batch_id=payload.batch_id,
                        zone_id=payload.zone_id,
                        alert_id=payload.alert_id,
                        inspection_id=log_row.inspection_id,
                        event_type="ALERT_ACK",
                        actor=actor_name,
                        summary_en=f"Alert #{payload.alert_id} ({payload.zone_id}) acknowledged by {actor_name}.",
                        summary_te=f"హెచ్చరిక #{payload.alert_id} ({payload.zone_id}) ను {actor_name} ధృవీకరించారు.",
                        payload={"alert_status": linked_status, "finding": log_row.finding},
                        created_at=created_at,
                    )
                append_event_log(
                    db,
                    batch_id=payload.batch_id,
                    zone_id=payload.zone_id,
                    alert_id=payload.alert_id,
                    inspection_id=log_row.inspection_id,
                    event_type="INSPECTION",
                    actor=actor_name,
                    summary_en=f"Physical inspection logged in {payload.zone_id} by {actor_name}: {log_row.finding}",
                    summary_te=f"{payload.zone_id} లో {actor_name} భౌతిక తనిఖీ నమోదు చేశారు: {log_row.finding}",
                    payload={"finding": log_row.finding, "action_taken": log_row.action_taken},
                    created_at=created_at,
                )
                if log_row.action_taken:
                    append_event_log(
                        db,
                        batch_id=payload.batch_id,
                        zone_id=payload.zone_id,
                        alert_id=payload.alert_id,
                        inspection_id=log_row.inspection_id,
                        event_type="CORRECTIVE_ACTION",
                        actor=actor_name,
                        summary_en=f"Corrective action executed in {payload.zone_id}: {log_row.action_taken}",
                        summary_te=f"{payload.zone_id} లో నివారణ చర్య చేపట్టబడింది: {log_row.action_taken}",
                        payload={"action_taken": log_row.action_taken, "linked_alert_status": linked_status},
                        created_at=created_at,
                    )

                db.commit()
                db.refresh(log_row)

                return InspectionResponse(
                    inspection_id=log_row.inspection_id,
                    alert_id=log_row.alert_id,
                    linked_alert_status=linked_status,  # type: ignore[arg-type]
                    batch_id=log_row.batch_id,
                    zone_id=log_row.zone_id,
                    inspector_name=log_row.inspector_name,
                    finding=log_row.finding,
                    action_taken=log_row.action_taken,
                    photo_data_url=log_row.photo_data_url,
                    created_at=log_row.created_at,
                )

        response_obj = await run_in_threadpool(_create_inspection_sync)
        await ws_manager.broadcast_event("inspection_logged", response_obj.model_dump(mode="json"))
        return response_obj

    @application.get("/api/inspections", response_model=list[InspectionResponse])
    def list_inspections(
        limit: int = Query(default=50, ge=1, le=500),
        include_photos: bool = Query(default=True),
        db: Session = Depends(_get_app_db),
    ) -> list[InspectionResponse]:
        rows = (
            db.execute(
                select(InspectionLog).order_by(InspectionLog.inspection_id.desc()).limit(limit)
            )
            .scalars()
            .all()
        )
        alert_ids = {row.alert_id for row in rows if row.alert_id is not None}
        alert_status_map: dict[int, str] = {}
        if alert_ids:
            for aid, status_val in db.execute(
                select(RiskAlert.alert_id, RiskAlert.status).where(RiskAlert.alert_id.in_(alert_ids))
            ).all():
                alert_status_map[int(aid)] = str(status_val)
        return [
            InspectionResponse(
                inspection_id=row.inspection_id,
                alert_id=row.alert_id,
                linked_alert_status=(
                    alert_status_map.get(row.alert_id) if row.alert_id is not None else None  # type: ignore[arg-type]
                ),
                batch_id=row.batch_id,
                zone_id=row.zone_id,
                inspector_name=row.inspector_name,
                finding=row.finding,
                action_taken=row.action_taken,
                photo_data_url=row.photo_data_url if include_photos else None,
                created_at=row.created_at,
            )
            for row in rows
        ]

    @application.post("/api/simulate/scenario", response_model=ScenarioStatusResponse)
    async def trigger_simulation_scenario(
        request: Request,
        payload: ScenarioTriggerRequest,
        x_admin_api_key: str | None = Header(default=None, alias="X-Admin-API-Key"),
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> ScenarioStatusResponse:
        require_operator_auth(
            request,
            application,
            demo_route=True,
            x_admin_api_key=x_admin_api_key,
            x_api_key=x_api_key,
            authorization=authorization,
        )
        if payload.scenario == "resume_hardware":
            with state_lock:
                hw_lease_state["paused_for_demo"] = False
                saved = hw_lease_state.get("saved_until")
                had_hw = isinstance(saved, datetime)
                if had_hw and saved > datetime.now(timezone.utc):
                    hw_lease_state["until"] = saved
                else:
                    hw_lease_state["until"] = None
            return await simulator_manager.stop(
                message=(
                    "Live ESP32 hardware stream resumed — hardware priority lease restored."
                    if had_hw and saved > datetime.now(timezone.utc)
                    else "Simulation stopped; no active hardware lease to restore."
                )
            )

        if payload.scenario == "stop":
            st = await simulator_manager.stop()
            _restore_hw_lease_after_demo()
            return st

        allow_override = bool(payload.force or payload.override_hardware_lease)
        if _is_hw_lease_active() and not allow_override:
            rem = _hw_lease_remaining()
            return ScenarioStatusResponse(
                running=False,
                scenario=None,
                steps_completed=0,
                total_steps=0,
                speed_sec=payload.speed_sec,
                offline_queue_depth=0,
                lease_overridden=False,
                suppressed_by_hardware_lease=True,
                message=(
                    f"Simulation suppressed — live ESP32 hardware priority lease active "
                    f"({rem:.0f}s remaining)."
                ),
            )

        overriding = False
        now_override = datetime.now(timezone.utc)
        with state_lock:
            until_val = hw_lease_state.get("until")
            if allow_override and (
                (not hw_lease_state.get("paused_for_demo") and isinstance(until_val, datetime) and until_val > now_override)
                or hw_lease_state.get("paused_for_demo")
            ):
                hw_lease_state["saved_until"] = until_val if isinstance(until_val, datetime) else (
                    now_override + timedelta(seconds=configured_hw_lease_sec)
                )
                hw_lease_state["paused_for_demo"] = True
                overriding = True

        return await simulator_manager.start_scenario(
            scenario=payload.scenario,
            speed_sec=payload.speed_sec,
            steps=payload.steps,
            lease_overridden=overriding,
        )

    @application.get("/api/sensors/validation")
    def get_sensor_validation_status() -> dict[str, Any]:
        with state_lock:
            sensors_snap = calibration_store.get_validation_snapshot()
        return {
            "checked_at": utc_now_iso(),
            "plausible_temp_bounds_c": [-20.0, 85.0],
            "warehouse_air_bounds_c": [-10.0, 60.0],
            "sensors": sensors_snap,
            "disclaimer": HONEST_DISCLAIMER,
        }

    @application.post("/api/sensors/calibration")
    def update_sensor_calibration(
        request: Request,
        payload: SensorCalibrationUpdateRequest,
        db: Session = Depends(_get_app_db),
        x_admin_api_key: str | None = Header(default=None, alias="X-Admin-API-Key"),
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> dict[str, Any]:
        require_operator_auth(
            request,
            application,
            demo_route=False,
            x_admin_api_key=x_admin_api_key,
            x_api_key=x_api_key,
            authorization=authorization,
        )
        sensor_id_clean = payload.sensor_id.strip()
        applied = round(max(-15.0, min(15.0, float(payload.calibration_offset_c))), 4)
        now_iso = utc_now_iso()
        s_row = db.get(SensorRegistryRecord, sensor_id_clean)
        zone_id_val: str | None = s_row.zone_id if s_row else None
        if s_row is not None:
            s_row.calibration_offset_c = applied
            s_row.updated_at = now_iso
        append_event_log(
            db,
            batch_id=payload.batch_id,
            zone_id=zone_id_val,
            sensor_id=sensor_id_clean,
            event_type="CALIBRATION",
            actor=payload.actor.strip(),
            summary_en=(
                f"Calibration offset for sensor {sensor_id_clean} updated to "
                f"{applied:+.2f}°C by {payload.actor.strip()}."
            ),
            summary_te=(
                f"సెన్సార్ {sensor_id_clean} కాలిబ్రేషన్ ఆఫ్‌సెట్ {applied:+.2f}°C కు "
                f"{payload.actor.strip()} ద్వారా సవరించబడింది."
            ),
            payload={"sensor_id": sensor_id_clean, "calibration_offset_c": applied},
            created_at=now_iso,
        )
        db.commit()
        with state_lock:
            applied = calibration_store.set_offset(
                sensor_id_clean,
                applied,
                persist=not isolated_state,
            )
        return {
            "sensor_id": sensor_id_clean,
            "calibration_offset_c": applied,
            "updated_at": now_iso,
        }

    @application.get("/api/sensors/reliability")
    def get_sensor_reliability(db: Session = Depends(_get_app_db)) -> dict[str, Any]:
        with state_lock:
            live_list = reliability_tracker.get_all_summaries()
        by_id = {item["sensor_id"]: item for item in live_list}
        for reg in db.execute(select(SensorRegistryRecord)).scalars().all():
            if reg.sensor_id not in by_id:
                by_id[reg.sensor_id] = {
                    "sensor_id": reg.sensor_id,
                    "zone_id": reg.zone_id,
                    "packets_received": 0,
                    "valid_packets": 0,
                    "uptime_pct": reg.uptime_pct,
                    "packet_delivery_rate_pct": reg.packet_delivery_rate_pct,
                    "completeness_pct": reg.completeness_pct,
                    "fault_count": reg.fault_count,
                    "active_fault_code": reg.active_fault_code,
                    "reliability_score": reg.reliability_score,
                    "last_seen_at": reg.last_seen_at,
                }
        return {
            "generated_at": utc_now_iso(),
            "fault_taxonomy": [
                "FLATLINE",
                "OUT_OF_RANGE",
                "SPIKE_ANOMALY",
                "DROPOUT/OFFLINE",
                "EXCESSIVE_NOISE",
                "CROSS_SENSOR_DRIFT",
            ],
            "sensors": [by_id[k] for k in sorted(by_id.keys())],
            "disclaimer": HONEST_DISCLAIMER,
        }

    @application.get("/api/batches/{batch_id}/traceability")
    def get_batch_traceability(
        batch_id: str,
        format: Literal["json", "csv"] = Query(default="json"),
        limit: int = Query(default=200, ge=1, le=1000),
        db: Session = Depends(_get_app_db),
    ) -> Response:
        lookup_id = batch_id.strip()
        batch = db.get(GrainBatch, lookup_id)
        if batch is None:
            batch = db.execute(
                select(GrainBatch).where(GrainBatch.qr_code_payload == lookup_id)
            ).scalar_one_or_none()
        if batch is None and ":" in lookup_id:
            batch = db.get(GrainBatch, lookup_id.rsplit(":", 1)[-1])
        if batch is None:
            raise HTTPException(status_code=404, detail=f"Grain batch '{batch_id}' not found.")

        dur_metrics = compute_storage_duration(batch.batch_start_date or batch.start_date)
        exp_payload = _build_exposure_payload(batch.batch_id, batch)
        events = query_batch_timeline(db, batch.batch_id, limit=limit)

        if format == "csv":
            csv_text = format_timeline_as_csv(events)
            safe_name = safe_filename_segment(batch.batch_id)
            return Response(
                content=csv_text,
                media_type="text/csv; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="{safe_name}_traceability.csv"'
                },
            )

        return JSONResponse(
            status_code=200,
            content={
                "batch_id": batch.batch_id,
                "grain_type": batch.grain_type,
                "zone_id": batch.zone_id,
                "batch_start_date": dur_metrics.batch_start_iso,
                "initial_moisture": float(batch.initial_moisture) if batch.initial_moisture is not None else 12.8,
                "quantity": float(batch.quantity) if batch.quantity is not None else float(batch.qty_mt),
                "status": batch.status or "ACTIVE",
                "storage_duration_hours": dur_metrics.storage_duration_hours,
                "storage_duration_days": dur_metrics.storage_duration_days,
                "exposure_metrics": exp_payload.model_dump(mode="json"),
                "event_count": len(events),
                "events": events,
                "disclaimer": HONEST_DISCLAIMER,
            },
        )

    @application.get("/api/analytics/forecasts")
    async def get_arima_forecasts(
        batch_id: str = Query(default=PRIMARY_BATCH_ID),
        zone_id: ZoneId = Query(default="ZONE-MID"),
    ) -> dict[str, Any]:
        def _load_zone_samples() -> tuple[str, list[dict[str, Any]]]:
            with session_factory() as db:
                b_ctx = _compute_batch_context(db, batch_id)
                g_type = str(b_ctx["grain_type"])
                lease_on = _is_hw_lease_active()
                stmt = select(SensorReadingRecord).where(
                    SensorReadingRecord.batch_id == batch_id,
                    SensorReadingRecord.zone_id == zone_id,
                )
                if lease_on:
                    stmt = stmt.where(SensorReadingRecord.source_mode.in_(HARDWARE_SOURCE_MODES))
                rows = (
                    db.execute(stmt.order_by(SensorReadingRecord.timestamp.desc(), SensorReadingRecord.id.desc()).limit(96))
                    .scalars()
                    .all()
                )
                samples = [
                    {
                        "timestamp": r.timestamp,
                        "temperature_c": r.calibrated_temp_c if r.calibrated_temp_c is not None else r.temperature_c,
                        "humidity_pct": r.humidity_pct,
                        "moisture_pct": (
                            r.grain_moisture_measured
                            if r.grain_moisture_measured is not None
                            else (
                                r.moisture_mid
                                if zone_id == "ZONE-MID"
                                else (r.moisture_lower if zone_id == "ZONE-LOWER" else None)
                            )
                        ),
                        "gas_ppm": r.gas_proxy_ppm if r.gas_proxy_ppm is not None else r.mq135_ppm,
                        "is_quarantined": bool(r.is_quarantined or r.sensor_status != "ok"),
                    }
                    for r in reversed(rows)
                ]
                return g_type, samples

        g_type, loaded_samples = await run_in_threadpool(_load_zone_samples)
        bundle = await analytics_worker.get_or_compute_forecast(
            batch_id=batch_id,
            zone_id=zone_id,
            samples_loader=lambda: loaded_samples,
            grain_type=g_type,
        )
        return {
            "generated_at": utc_now_iso(),
            "batch_id": batch_id,
            **bundle,
            "disclaimer": HONEST_DISCLAIMER,
        }

    @application.get("/api/inspections/priority-queue")
    def get_inspection_priority_queue(
        batch_id: str = Query(default=PRIMARY_BATCH_ID),
        db: Session = Depends(_get_app_db),
    ) -> dict[str, Any]:
        now_utc = datetime.now(timezone.utc)
        batch_row = db.get(GrainBatch, batch_id)
        zone_row = db.get(StorageZone, batch_row.zone_id) if batch_row is not None else None
        resolved_wh_id = zone_row.warehouse_id if zone_row is not None else PRIMARY_WAREHOUSE_ID
        b_ctx = _compute_batch_context(db, batch_id)
        g_type: GrainType = b_ctx["grain_type"]
        zone_cards, _ = _build_zone_cards(
            db,
            warehouse_id=resolved_wh_id,
            batch_id=batch_id,
            grain_type=g_type,
            batch_ctx=b_ctx,
            threshold_sec=application.state.stale_seconds,
            now_utc=now_utc,
        )
        exp_snap = _get_batch_exposure_state(batch_id, batch_row).snapshot()

        entries: list[dict[str, Any]] = []
        for card in zone_cards:
            rk = card.risk
            sp = rk.spatial_hotspot or {}
            spc = rk.ewma_cusum or {}
            delta_sp = sp.get("delta_spatial_c")
            if delta_sp is None:
                delta_sp = rk.cross_zone_delta_t_c
            eta_val = (
                rk.predicted_breach_eta_hours
                if rk.predicted_breach_eta_hours is not None
                else analytics_worker.peek_cached_breach_eta(batch_id, card.zone_id)
            )
            entries.append(
                {
                    "batch_id": batch_id,
                    "zone_id": card.zone_id,
                    "risk_score": rk.risk_score if rk.risk_score is not None else (rk.physics_score or 0.0),
                    "spoilage_risk_score": (
                        rk.spoilage_risk_score if rk.spoilage_risk_score is not None else (rk.risk_score or 0.0)
                    ),
                    "pest_risk_score": rk.pest_risk_score if rk.pest_risk_score is not None else 0.0,
                    "hotspot_confirmed": bool(sp.get("hotspot_confirmed")),
                    "delta_spatial_c": float(delta_sp) if delta_sp is not None else 0.0,
                    "condensation_tier": rk.condensation_risk_tier or "NONE",
                    "ewma_cusum_breach": bool(spc.get("any_upward_breach")),
                    "breach_eta_hours": eta_val,
                    "exposure_degree_hours": exp_snap.degree_hours_above_safe_temp,
                    "exposure_rh_hours": exp_snap.hours_above_safe_rh,
                    "reliability_score": rk.reliability_score if rk.reliability_score is not None else 100.0,
                    "is_quarantined": bool(rk.is_quarantined or card.is_offline),
                    "reason_code": rk.reason_code,
                    "recommended_action_en": rk.recommended_action.en if rk.recommended_action else rk.alert_english,
                    "recommended_action_te": rk.recommended_action.te if rk.recommended_action else rk.alert_telugu,
                }
            )

        ranked = compute_inspection_priority_queue(entries)
        return {
            "generated_at": utc_now_iso(now_utc),
            "batch_id": batch_id,
            "queue": ranked,
            "disclaimer": HONEST_DISCLAIMER,
        }

    @application.post("/api/inspections/mark-inspected", response_model=InspectionResponse, status_code=201)
    async def mark_zone_inspected(
        request: Request,
        payload: MarkInspectedRequest,
        x_admin_api_key: str | None = Header(default=None, alias="X-Admin-API-Key"),
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> InspectionResponse:
        require_operator_auth(
            request,
            application,
            demo_route=False,
            x_admin_api_key=x_admin_api_key,
            x_api_key=x_api_key,
            authorization=authorization,
        )

        def _mark_inspected_sync() -> InspectionResponse:
            with session_factory() as db:
                if db.get(GrainBatch, payload.batch_id) is None:
                    raise HTTPException(status_code=404, detail=f"Unknown grain batch '{payload.batch_id}'.")
                target_alert = None
                if payload.alert_id is not None:
                    target_alert = db.get(RiskAlert, payload.alert_id)
                    if target_alert is None:
                        raise HTTPException(
                            status_code=404,
                            detail=f"Linked alert_id={payload.alert_id} does not exist.",
                        )
                    if (target_alert.batch_id, target_alert.zone_id) != (payload.batch_id, payload.zone_id):
                        raise HTTPException(
                            status_code=409,
                            detail="Alert batch and zone must match the mark-inspected request.",
                        )
                if target_alert is None:
                    target_alert = (
                        db.execute(
                            select(RiskAlert)
                            .where(
                                RiskAlert.batch_id == payload.batch_id,
                                RiskAlert.zone_id == payload.zone_id,
                                RiskAlert.status != "RESOLVED",
                            )
                            .order_by(RiskAlert.alert_id.desc())
                            .limit(1)
                        )
                        .scalars()
                        .first()
                    )

                linked_status: str | None = None
                linked_alert_id: int | None = None
                if target_alert is not None:
                    target_alert.status = "RESOLVED"
                    linked_status = "RESOLVED"
                    linked_alert_id = target_alert.alert_id

                created_at = utc_now_iso()
                actor_name = payload.inspector_name.strip()
                notes_clean = payload.notes.strip()
                log_row = InspectionLog(
                    alert_id=linked_alert_id,
                    batch_id=payload.batch_id,
                    zone_id=payload.zone_id,
                    inspector_name=actor_name,
                    finding=f"Priority Queue Verification ({payload.zone_id})",
                    action_taken=notes_clean,
                    photo_data_url=None,
                    created_at=created_at,
                )
                db.add(log_row)
                db.flush()

                append_event_log(
                    db,
                    batch_id=payload.batch_id,
                    zone_id=payload.zone_id,
                    alert_id=linked_alert_id,
                    inspection_id=log_row.inspection_id,
                    event_type="INSPECTION",
                    actor=actor_name,
                    summary_en=f"Priority Queue 'Mark Inspected' completed for {payload.zone_id} by {actor_name}: {notes_clean}",
                    summary_te=f"ప్రాధాన్యత జాబితా నుండి {payload.zone_id} తనిఖీని {actor_name} పూర్తి చేశారు: {notes_clean}",
                    payload={"source": "priority_queue", "notes": notes_clean, "resolved_alert_id": linked_alert_id},
                    created_at=created_at,
                )
                append_event_log(
                    db,
                    batch_id=payload.batch_id,
                    zone_id=payload.zone_id,
                    alert_id=linked_alert_id,
                    inspection_id=log_row.inspection_id,
                    event_type="CORRECTIVE_ACTION",
                    actor=actor_name,
                    summary_en=f"Corrective verification recorded for {payload.zone_id}: {notes_clean}",
                    summary_te=f"{payload.zone_id} లో నివారణ చర్య నమోదు చేయబడింది: {notes_clean}",
                    payload={"action_taken": notes_clean},
                    created_at=created_at,
                )
                db.commit()
                db.refresh(log_row)

                return InspectionResponse(
                    inspection_id=log_row.inspection_id,
                    alert_id=log_row.alert_id,
                    linked_alert_status=linked_status,  # type: ignore[arg-type]
                    batch_id=log_row.batch_id,
                    zone_id=log_row.zone_id,
                    inspector_name=log_row.inspector_name,
                    finding=log_row.finding,
                    action_taken=log_row.action_taken,
                    photo_data_url=None,
                    created_at=log_row.created_at,
                )

        response_obj = await run_in_threadpool(_mark_inspected_sync)
        await ws_manager.broadcast_event("inspection_logged", response_obj.model_dump(mode="json"))
        return response_obj

    @application.get("/api/benchmarks")
    def get_benchmarks(request: Request) -> dict[str, Any]:
        custom_path: Path | None = getattr(request.app.state, "benchmark_report_path", None)
        candidates = (
            [custom_path]
            if custom_path is not None
            else [PRIMARY_BENCHMARK_PATH, FALLBACK_BENCHMARK_PATH]
        )
        for report_path in candidates:
            if report_path.exists():
                try:
                    raw_metrics = json.loads(report_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    logger.warning("Failed to read benchmark report %s: %s", report_path, exc)
                    continue
                rel_label = (
                    "backend/reports/benchmark_metrics.json"
                    if report_path == PRIMARY_BENCHMARK_PATH
                    else "ml_engine/reports/benchmark_metrics.json"
                )
                return {
                    "available": True,
                    "source_file": rel_label,
                    "metrics": raw_metrics,
                    "disclaimer": HONEST_DISCLAIMER,
                }
        return {
            "available": False,
            "source_file": None,
            "notice": (
                "Benchmark metrics file not generated yet. Run `python -m backend.train_and_benchmark` "
                "to train the Random Forest model and export benchmark metrics."
            ),
            "metrics": None,
            "disclaimer": HONEST_DISCLAIMER,
        }

    @application.websocket("/ws/live")
    async def websocket_live(websocket: WebSocket) -> None:
        allowed, reason = is_websocket_authorized(websocket, application)
        if not allowed:
            await websocket.close(code=1008, reason=reason[:120])
            return
        if not await ws_manager.connect(websocket):
            return
        await ws_manager.send_personal_event(
            websocket,
            "connected",
            {
                "warehouse_id": PRIMARY_WAREHOUSE_ID,
                "batch_id": PRIMARY_BATCH_ID,
                "db_mode": runtime.db_mode,
                "ml_engine": get_risk_engine_status(),
                "active_scenario": simulator_manager.get_status().model_dump(mode="json"),
                "hardware_twin": build_hardware_twin(_current_zone_levels(PRIMARY_BATCH_ID)).model_dump(
                    mode="json"
                ),
                "disclaimer": HONEST_DISCLAIMER,
            },
        )
        try:
            while True:
                incoming = await websocket.receive_text()
                if len(incoming) > MAX_WS_INBOUND_CHARS:
                    await websocket.close(code=1009, reason="Inbound message too large")
                    break
                if incoming.strip().lower() == "ping":
                    await ws_manager.send_personal_event(
                        websocket,
                        "pong",
                        {"timestamp": utc_now_iso()},
                    )
        except WebSocketDisconnect:
            ws_manager.disconnect(websocket)
        except Exception as exc:
            logger.debug("WebSocket session ended with %s", type(exc).__name__)
            ws_manager.disconnect(websocket)

    from backend.station import install as install_station
    install_station(application, _get_app_db, get_dashboard_overview, analytics_worker=analytics_worker)
    from backend.operations import install as install_ops
    install_ops(application, _get_app_db, get_dashboard_overview, get_batch_detail)

    if FRONTEND_DIST_DIR.is_dir():
        application.mount(
            "/",
            StaticFiles(directory=str(FRONTEND_DIST_DIR), html=True),
            name="frontend_static",
        )

    return application


app: FastAPI = create_app()
