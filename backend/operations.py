"""Secondary Multi-Warehouse Fleet Feeds, Cached Medchal Weather Proxy & Paddy Reference Validation.

Secondary stations (`WH-*`) remain isolated from the primary 3D scene (`TS-DEMO-01`).
External `POST /api/fleet` enforces `DEVICE_API_KEY` when configured; the UI demo button uses
dedicated `POST /api/fleet/demo` restricted strictly to simulated `WH-PILOT-A` / `WH-PILOT-B` frames.
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import date, datetime, timezone
from typing import Any, Literal
from urllib.request import urlopen

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.check_paddy import report as paddy_report
from backend.models import GrainBatch, SensorReadingRecord as R, StorageZone, Warehouse
from backend.schemas import ORDERED_ZONES, SensorReadingPayload, parse_utc_timestamp, utc_now_iso
from backend.security import is_production, require_device_api_key, require_operator_auth

URL = (
    "https://api.open-meteo.com/v1/forecast?"
    "latitude=17.63&longitude=78.48&current=temperature_2m,relative_humidity_2m&timeformat=unixtime"
)
WEATHER_CACHE_TTL_SECONDS = 300.0
_weather_lock = threading.Lock()
_weather_cache: tuple[float, dict[str, float]] | None = None

_ZONE_LAYER_LABELS: tuple[tuple[str, str, str], ...] = (
    ("UPPER", "Upper", "Upper Headspace"),
    ("MID", "Middle", "Middle Core"),
    ("LOWER", "Lower", "Lower Plinth"),
)


def reset_weather_cache() -> None:
    """Clear the Medchal weather TTL cache (useful in tests or manual refresh)."""
    global _weather_cache
    with _weather_lock:
        _weather_cache = None


def weather(*, bypass_cache: bool = False) -> dict[str, float]:
    """Fetch current Medchal weather from Open-Meteo with 5-minute TTL caching."""
    global _weather_cache
    now_mono = time.monotonic()
    if not bypass_cache:
        with _weather_lock:
            if _weather_cache is not None and (now_mono - _weather_cache[0]) < WEATHER_CACHE_TTL_SECONDS:
                cached = dict(_weather_cache[1])
                if -900.0 <= time.time() - cached["ts"] <= 5400.0:
                    return cached

    try:
        with urlopen(URL, timeout=5) as res:
            obj = json.loads(res.read(32000))["current"]
        t, h, ts = map(float, (obj["temperature_2m"], obj["relative_humidity_2m"], obj["time"]))
        if not (-10.0 <= t <= 55.0 and 5.0 <= h <= 99.0 and -900.0 <= time.time() - ts <= 5400.0):
            raise ValueError("Weather observation out of bounds or stale.")
        result = {"temp": t, "rh": h, "ts": ts}
        with _weather_lock:
            _weather_cache = (time.monotonic(), dict(result))
        return result
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(
            status_code=503,
            detail="Weather unavailable or too old. Use manual values.",
        )


class Packet(BaseModel):
    grain: Literal["paddy", "wheat"]
    start: date
    tonnes: float = Field(gt=0, le=1_000_000)
    readings: list[SensorReadingPayload] = Field(min_length=3, max_length=3)

    @model_validator(mode="after")
    def validate_group(self) -> Packet:
        a = self.readings[0]
        if not re.fullmatch(r"WH-[A-Z0-9-]{1,20}", a.warehouse_id) or not re.fullmatch(
            r"[A-Za-z0-9-]{1,24}", a.batch_id
        ):
            raise ValueError("Use WH- prefixed station IDs and simple lot IDs")
        if {r.zone_id for r in self.readings} != set(ORDERED_ZONES):
            raise ValueError("All three zones required")
        for r in self.readings:
            if (r.warehouse_id, r.batch_id, r.source_mode, r.timestamp) != (
                a.warehouse_id,
                a.batch_id,
                a.source_mode,
                a.timestamp,
            ):
                raise ValueError("Mixed stream")
            if not re.fullmatch(r"[A-Za-z0-9-]{1,24}", r.sensor_id):
                raise ValueError("Invalid sensor ID")
        if len({r.sensor_id for r in self.readings}) != 3:
            raise ValueError("Distinct sensors required")
        if self.start > parse_utc_timestamp(a.timestamp).date():
            raise ValueError("Check storage start date")
        return self


def _ingest_fleet_packet(db: Session, data: Packet) -> dict[str, Any]:
    """Validate and persist a 3-zone fleet packet for a secondary `WH-*` station."""
    a = data.readings[0]
    wid = a.warehouse_id
    bid = f"{wid}:{a.batch_id}"
    wh = db.get(Warehouse, wid)
    simulated = a.source_mode != "esp32_hardware"
    if wh is None:
        try:
            with db.begin_nested():
                db.add(
                    Warehouse(
                        warehouse_id=wid,
                        name=wid,
                        district="Unspecified",
                        region_office="Independent",
                        is_simulated=simulated,
                    )
                )
                db.flush()
                for suffix, layer_pos, lbl in _ZONE_LAYER_LABELS:
                    db.add(
                        StorageZone(
                            zone_id=f"{wid}:{suffix}",
                            warehouse_id=wid,
                            layer_position=layer_pos,
                            label=f"{wid} · {lbl}",
                        )
                    )
                db.flush()
        except IntegrityError:
            wh = db.get(Warehouse, wid)
            if wh is None:
                raise
            if wh.is_simulated != simulated:
                raise HTTPException(
                    status_code=409,
                    detail="Use separate station IDs for hardware and simulations",
                )
    elif wh.is_simulated != simulated:
        raise HTTPException(
            status_code=409,
            detail="Use separate station IDs for hardware and simulations",
        )

    lot = db.get(GrainBatch, bid)
    if lot is None:
        db.add(
            GrainBatch(
                batch_id=bid,
                zone_id=f"{wid}:MID",
                grain_type=data.grain,
                start_date=data.start.isoformat(),
                batch_start_date=f"{data.start.isoformat()}T00:00:00Z",
                initial_moisture=12.8,
                qty_mt=data.tonnes,
                quantity=data.tonnes,
                status="ACTIVE",
                qr_code_payload=bid,
            )
        )
    elif (lot.start_date, lot.grain_type, float(lot.qty_mt)) != (
        data.start.isoformat(),
        data.grain,
        float(data.tonnes),
    ):
        raise HTTPException(status_code=409, detail="Batch details changed")

    now = utc_now_iso()
    is_buffered = all(r.buffered_offline for r in data.readings)
    if not is_buffered and abs((parse_utc_timestamp(now) - parse_utc_timestamp(a.timestamp)).total_seconds()) > 90.0:
        raise HTTPException(status_code=422, detail="Send a fresh UTC frame")

    if not is_buffered:
        last = db.scalar(select(R.timestamp).where(R.batch_id == bid).order_by(R.id.desc()).limit(1))
        if last and parse_utc_timestamp(a.timestamp) <= parse_utc_timestamp(last):
            raise HTTPException(status_code=409, detail="Duplicate or late frame")

    for r in data.readings:
        values = r.model_dump()
        sensor_health = values.get("sensor_health")
        if isinstance(sensor_health, dict):
            values["sensor_health"] = json.dumps(sensor_health, ensure_ascii=False)
        values.update(batch_id=bid, sensor_id=f"{wid}:{r.sensor_id}", received_at=now)
        db.add(R(**values))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Duplicate sensor sequence")
    return {"batch": bid, "accepted": 3}


def install(app: FastAPI, get_db: Any, overview: Any, detail: Any) -> None:
    """Mount weather, paddy validation, external `/api/fleet`, and UI `/api/fleet/demo` routes."""

    @app.get("/api/weather/medchal")
    def outdoor(refresh: bool = False) -> dict[str, float]:
        allow_bypass = False
        if refresh:
            if not is_production():
                allow_bypass = True
            else:
                with _weather_lock:
                    if _weather_cache is None or (time.monotonic() - _weather_cache[0]) >= 10.0:
                        allow_bypass = True
        return weather(bypass_cache=allow_bypass)

    @app.get("/api/validation/paddy")
    def validation() -> dict[str, Any]:
        return paddy_report()

    @app.post("/api/fleet", status_code=201)
    def ingest_fleet(
        request: Request,
        data: Packet,
        db: Session = Depends(get_db),
        x_device_api_key: str | None = Header(default=None, alias="X-Device-API-Key"),
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> dict[str, Any]:
        require_device_api_key(
            request,
            app,
            x_device_api_key=x_device_api_key,
            x_api_key=x_api_key,
            authorization=authorization,
        )
        return _ingest_fleet_packet(db, data)

    @app.post("/api/fleet/demo", status_code=201)
    def trigger_fleet_demo_frames(
        request: Request,
        db: Session = Depends(get_db),
        x_admin_api_key: str | None = Header(default=None, alias="X-Admin-API-Key"),
        x_api_key: str | None = Header(default=None, alias="X-API-Key"),
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> dict[str, Any]:
        """Demo trigger strictly for simulated `WH-PILOT-A` & `WH-PILOT-B` (loopback dev or admin key)."""
        require_operator_auth(
            request,
            app,
            demo_route=True,
            x_admin_api_key=x_admin_api_key,
            x_api_key=x_api_key,
            authorization=authorization,
        )
        base_now = datetime.now(timezone.utc).replace(microsecond=0)
        demo_start = min(date(2026, 1, 1), base_now.date())
        created: list[dict[str, Any]] = []
        for idx, wid in enumerate(("WH-PILOT-A", "WH-PILOT-B")):
            bid = f"{wid}:DEMO"
            # Guarantee strictly advancing timestamp & seq_id even on rapid consecutive UI clicks
            last_ts = db.scalar(select(R.timestamp).where(R.batch_id == bid).order_by(R.id.desc()).limit(1))
            last_seq = db.scalar(select(func.max(R.seq_id)).where(R.batch_id == bid)) or 0
            base_seq = max(int(time.time() * 1000) % 1_000_000_000, int(last_seq) + 1)
            jitter = ((base_seq % 7) - 3) * 0.15
            rh_jitter = ((base_seq % 5) - 2) * 0.3
            frame_dt = base_now
            if last_ts:
                last_dt = parse_utc_timestamp(last_ts)
                if frame_dt <= last_dt:
                    frame_dt = datetime.fromtimestamp(last_dt.timestamp() + 1.0, tz=timezone.utc)
            frame_iso = utc_now_iso(frame_dt)

            readings = [
                SensorReadingPayload(
                    zone_id=f"ZONE-{z}",  # type: ignore[arg-type]
                    warehouse_id=wid,
                    batch_id="DEMO",
                    sensor_id=f"SIM-{z}",
                    seq_id=base_seq + i,
                    timestamp=frame_iso,
                    source_mode="virtual_silo",
                    temperature_c=round((38.0 if (idx == 1 and i == 1) else float(27 + i)) + jitter, 2),
                    humidity_pct=round((76.0 if idx == 1 else 62.0) + rh_jitter, 2),
                    grain_probe_temp_c=round((39.2 if (idx == 1 and i == 1) else float(27.4 + i)) + jitter, 2),
                    gas_proxy_ppm=round((750.0 if idx == 1 else 445.0) + (base_seq % 9) * 2.0, 1),
                    sensor_status="ok",
                )
                for i, z in enumerate(("UPPER", "MID", "LOWER"))
            ]
            pkt = Packet(grain="paddy", start=demo_start, tonnes=180.0, readings=readings)
            created.append(_ingest_fleet_packet(db, pkt))
        return {"accepted": sum(c["accepted"] for c in created), "batches": created}

    @app.get("/api/fleet")
    def list_fleet(
        limit: int = Query(default=50, ge=1, le=200),
        info: Any = Depends(overview),
        db: Session = Depends(get_db),
    ) -> list[dict[str, Any]]:
        def _summarize(w: str, b: str, zones: list[Any]) -> dict[str, Any]:
            return {
                "warehouse": w,
                "batch": b,
                "zones": [
                    {
                        "zone": z.zone_id,
                        "source": z.latest_reading.source_mode if z.latest_reading else "none",
                        "status": z.risk.risk_level,
                        "score": z.risk.risk_score,
                        "measured": (
                            z.latest_reading.grain_moisture_measured
                            if z.latest_reading and z.risk.risk_level != "DATA_UNAVAILABLE"
                            else None
                        ),
                        "time": z.latest_reading.timestamp if z.latest_reading else None,
                    }
                    for z in zones
                ],
            }

        result = [_summarize(info.warehouse_id, info.batch_id, info.zones)]
        for b in db.scalars(
            select(GrainBatch)
            .where(GrainBatch.batch_id.like("WH-%:%"))
            .order_by(GrainBatch.batch_id)
            .limit(limit)
        ):
            d = detail(batch_id=b.batch_id, db=db)
            result.append(_summarize(d.warehouse_id, d.batch_id, d.latest_zones))
        return result
