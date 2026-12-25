"""Station Insights, Manual Moisture Samples, Batch Trace Export & 24h What-If Plan Endpoints.

Combines Version A's production analytics (`IsolationForest`, `statsmodels` ARIMA, stateful
EWMA/CUSUM) with Version B's portable TreeSHAP explanations, manual `moisture_samples` ledger,
`/api/trace` export, and `/api/plan` 24-hour intervention simulator.
"""

from __future__ import annotations

from statistics import mean, median, pstdev
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.models import (
    GrainBatch,
    InspectionLog,
    MoistureSample,
    RiskAlert,
    SensorReadingRecord as Reading,
)
from backend.planning import Plan, evaluate as evaluate_plan
from backend.risk_engine import HARDWARE_SOURCE_MODES, _is_valid_numeric_reading, explain_risk_prediction
from backend.schemas import ZoneId, parse_utc_timestamp, utc_now_iso
from backend.security import require_operator_auth
from backend.seed import PRIMARY_BATCH_ID


class Sample(BaseModel):
    """Manual meter / lab grain moisture sample (strictly separate from estimated EMC proxy)."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    batch_id: str = Field(default=PRIMARY_BATCH_ID, min_length=1, max_length=64)
    zone_id: ZoneId
    sample_id: str = Field(min_length=1, max_length=64)
    inspector: str = Field(min_length=1, max_length=80)
    method: str = Field(min_length=1, max_length=100)
    moisture_pct: float = Field(gt=0.0, lt=100.0)


def _fields(obj: Any) -> dict[str, Any]:
    return {
        c.name: getattr(obj, c.name)
        for c in obj.__table__.columns
        if c.name != "photo_data_url"
    }


def _compute_series_trend(values: list[float], floor: float, *, clamp_rh: bool = False) -> dict[str, Any]:
    """Safe EWMA + CUSUM + 1-step damped ARIMA(1,1,0) summary over `>= 12` valid samples."""
    ref = values[: len(values) // 2]
    baseline = mean(ref)
    sigma = max(floor, pstdev(ref))
    ewma_val = baseline
    cusum_val = 0.0
    for v in values[len(ref) :]:
        ewma_val = 0.25 * v + 0.75 * ewma_val
        cusum_val = max(0.0, cusum_val + (v - baseline) / sigma - 0.5)

    delta = [b - a for a, b in zip(values, values[1:])]
    a_seq, b_seq = delta[:-1], delta[1:]
    u_mean, v_mean = mean(a_seq), mean(b_seq)
    denom = sum((i - u_mean) ** 2 for i in a_seq) or 1.0
    ar_coef = max(-0.98, min(0.98, sum((i - u_mean) * (j - v_mean) for i, j in zip(a_seq, b_seq)) / denom))
    nxt = values[-1] + v_mean + ar_coef * (delta[-1] - u_mean)
    if clamp_rh:
        nxt = min(100.0, max(0.0, nxt))
    elif floor >= 20.0:
        nxt = max(0.0, nxt)
    return {
        "ewma": round(ewma_val, 2),
        "cusum": round(cusum_val, 2),
        "persistent": bool(cusum_val >= 5.0 and ewma_val > baseline + sigma),
        "next": round(nxt, 2),
    }


def _analyse_zone_rows(
    rows_desc: list[dict[str, Any]],
    *,
    risk: Any,
    cached_arima: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute supplemental Insights analytics without wiping history on isolated past faults."""
    valid_count = sum(1 for r in rows_desc if (not r.get("is_quarantined")) and _is_valid_numeric_reading(r))
    valid_chron: list[dict[str, Any]] = []
    seen_ts: set[str] = set()
    for r in reversed(rows_desc):
        if r.get("is_quarantined") or not _is_valid_numeric_reading(r):
            continue
        ts_str = str(r["timestamp"])
        if ts_str in seen_ts:
            continue
        seen_ts.add(ts_str)
        valid_chron.append(r)

    series = [[r["temperature_c"], r["humidity_pct"], r["gas_proxy_ppm"]] for r in valid_chron]
    out: dict[str, Any] = {
        "samples": len(rows_desc),
        "valid": valid_count,
        "series": series,
        "codes": [],
    }

    # Prefer Version A's IsolationForest + Mahalanobis anomaly_score (scaled 0..1)
    if risk.anomaly_score is not None:
        iso_scaled = round(max(0.0, min(1.0, float(risk.anomaly_score) / 100.0)), 3)
        out["isolation"] = iso_scaled
        if iso_scaled >= 0.60:
            out["codes"].append("UNUSUAL_COMBINATION")

    # Populate EWMA / CUSUM / next-step forecast for temperature, humidity, gas
    spc_streams = (risk.ewma_cusum or {}).get("streams", {}) if isinstance(risk.ewma_cusum, dict) else {}
    arima_metrics = (cached_arima or {}).get("metrics", {}) if isinstance(cached_arima, dict) else {}

    if len(valid_chron) >= 12:
        gaps = [
            (parse_utc_timestamp(b["timestamp"]) - parse_utc_timestamp(a["timestamp"])).total_seconds()
            for a, b in zip(valid_chron, valid_chron[1:])
        ]
        pos_gaps = [g for g in gaps if g > 0]
        if pos_gaps:
            out["step_seconds"] = round(float(median(pos_gaps)), 2)

        spec_map = [
            (0, "temperature", "temperature_c", 0.35, False),
            (1, "humidity", "humidity_pct", 1.0, True),
            (2, "gas", "gas_ppm", 30.0, False),
        ]
        for col_idx, name, arima_key, floor, is_rh in spec_map:
            vals = [float(r[col_idx]) for r in series if r[col_idx] is not None]
            if len(vals) < 12:
                continue
            t_info = _compute_series_trend(vals, floor, clamp_rh=is_rh)
            # Blend in Version A's stateful SPC & cached statsmodels ARIMA 6h point when available
            spc_m = spc_streams.get(name)
            if isinstance(spc_m, dict) and spc_m.get("warmup_complete"):
                if spc_m.get("drift_direction") == "UPWARD_DRIFT" and (
                    spc_m.get("ewma_breach") or spc_m.get("cusum_breach")
                ):
                    t_info["persistent"] = True
            ar_m = arima_metrics.get(arima_key)
            if isinstance(ar_m, dict):
                h6 = (ar_m.get("horizons") or {}).get("6h")
                if isinstance(h6, dict) and h6.get("point") is not None:
                    t_info["forecast_6h"] = h6["point"]
                    t_info["arima_order"] = ar_m.get("order")
            out[name] = t_info
            if t_info["persistent"]:
                out["codes"].append(f"{name.upper()}_RISE")

    return out


def install(
    app: FastAPI,
    get_db: Any,
    overview: Any,
    *,
    analytics_worker: Any = None,
) -> None:
    """Mount `/api/samples`, `/api/trace`, `/api/station`, and `/api/plan` onto `app`."""

    @app.post("/api/samples", status_code=201)
    def record_moisture_sample(
        request: Request,
        data: Sample,
        db: Session = Depends(get_db),
        x_admin_api_key: str | None = Header(default=None, alias="X-Admin-API-Key"),
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> dict[str, Any]:
        require_operator_auth(
            request,
            app,
            demo_route=False,
            x_admin_api_key=x_admin_api_key,
            x_api_key=x_api_key,
            authorization=authorization,
        )
        batch = db.get(GrainBatch, data.batch_id)
        if batch is None:
            raise HTTPException(status_code=404, detail=f"Unknown grain batch '{data.batch_id}'.")
        record = MoistureSample(**data.model_dump(), created_at=utc_now_iso())
        db.add(record)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(status_code=409, detail="Sample ID already recorded.")
        db.refresh(record)
        return _fields(record)

    @app.get("/api/trace")
    def get_batch_trace(
        code: str = PRIMARY_BATCH_ID,
        limit: int = Query(default=250, ge=1, le=2000),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        lookup = code.strip()
        batch = db.get(GrainBatch, lookup)
        if batch is None:
            batch = db.execute(
                select(GrainBatch).where(GrainBatch.qr_code_payload == lookup)
            ).scalar_one_or_none()
        if batch is None and ":" in lookup:
            batch = db.get(GrainBatch, lookup.rsplit(":", 1)[-1])
        if batch is None:
            raise HTTPException(status_code=404, detail="Batch or QR payload not found.")

        result: dict[str, Any] = {"batch": _fields(batch), "limit": limit}
        for key, cls in (
            ("readings", Reading),
            ("alerts", RiskAlert),
            ("inspections", InspectionLog),
            ("samples", MoistureSample),
        ):
            pk_col = list(cls.__table__.primary_key)[0]
            result[key] = [
                _fields(r)
                for r in db.scalars(
                    select(cls).where(cls.batch_id == batch.batch_id).order_by(pk_col.desc()).limit(limit)
                )
            ]
            result[key].reverse()
        return result

    @app.get("/api/station")
    def get_station_insights(
        info: Any = Depends(overview),
        db: Session = Depends(get_db),
    ) -> dict[str, Any]:
        priority_map = {
            "CRITICAL": 5,
            "HIGH": 4,
            "DATA_UNAVAILABLE": 3,
            "MODERATE": 2,
            "LOW": 0,
        }
        cards: list[dict[str, Any]] = []
        for z in info.zones:
            risk = z.risk
            latest = z.latest_reading
            rows: list[dict[str, Any]] = []
            if latest is not None:
                is_hw = latest.source_mode in HARDWARE_SOURCE_MODES
                stmt = select(Reading).where(
                    Reading.batch_id == info.batch_id,
                    Reading.zone_id == z.zone_id,
                    Reading.sensor_id == latest.sensor_id,
                    Reading.source_mode == latest.source_mode,
                )
                if is_hw:
                    stmt = stmt.order_by(Reading.id.desc())
                else:
                    stmt = stmt.where(Reading.timestamp <= latest.timestamp).order_by(
                        Reading.timestamp.desc(), Reading.id.desc()
                    )
                rows = [_fields(r) for r in db.scalars(stmt.limit(72))]

            level = risk.risk_level
            if level == "DATA_UNAVAILABLE":
                valid_cnt = sum(1 for r in rows if _is_valid_numeric_reading(r))
                analysis: dict[str, Any] = {
                    "valid": valid_cnt,
                    "samples": len(rows),
                    "series": [],
                    "codes": ["CHECK_SENSOR"],
                }
            else:
                cached_arima = None
                if analytics_worker is not None:
                    peek_bundle = getattr(analytics_worker, "peek_cached_forecast", None)
                    if callable(peek_bundle):
                        cached_arima = peek_bundle(info.batch_id, z.zone_id)
                analysis = _analyse_zone_rows(rows, risk=risk, cached_arima=cached_arima)
                shap_info = explain_risk_prediction(risk)
                if shap_info is not None:
                    analysis["shap"] = shap_info
                    if shap_info.get("safety_floor_overridden"):
                        analysis["codes"].append("SAFETY_FLOOR_OVERRIDDEN")
                if (risk.cross_zone_delta_t_c or 0.0) > 3.0 or (
                    isinstance(risk.spatial_hotspot, dict) and risk.spatial_hotspot.get("hotspot_confirmed")
                ):
                    analysis["codes"].append("HOTSPOT")
                if risk.condensation_margin_c is not None and risk.condensation_margin_c < 4.0:
                    analysis["codes"].append("LOW_DEW_MARGIN")
                # Deduplicate codes preserving order
                analysis["codes"] = list(dict.fromkeys(analysis["codes"]))

            prio = priority_map.get(level, 0)
            cards.append(
                {
                    "zone": z.zone_id,
                    "risk": risk.model_dump(mode="json"),
                    "analysis": analysis,
                    "priority": prio or int(bool(analysis["codes"])),
                    "source": latest.source_mode if latest is not None else "No stream",
                }
            )

        cards.sort(
            key=lambda c: (c["priority"], len(c["analysis"]["codes"]), c["risk"]["risk_score"] or 0.0),
            reverse=True,
        )
        samples = db.scalars(
            select(MoistureSample)
            .where(MoistureSample.batch_id == info.batch_id)
            .order_by(MoistureSample.id.desc())
            .limit(10)
        )
        return {
            "batch": info.batch_id,
            "qr": info.qr_code_payload,
            "days": info.storage_days,
            "zones": cards,
            "samples": [_fields(r) for r in samples],
            "scenario": info.active_scenario.model_dump(mode="json")
            if hasattr(info.active_scenario, "model_dump")
            else info.active_scenario,
        }

    @app.post("/api/plan")
    def evaluate_intervention_plan(
        payload: Plan,
        info: Any = Depends(overview),
    ) -> dict[str, Any]:
        return evaluate_plan(info, payload)
