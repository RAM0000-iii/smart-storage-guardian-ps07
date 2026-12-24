"""Idempotent Startup Seeder for Smart Storage Guardian.

Seeds:
1. Primary local live pilot warehouse `TS-DEMO-01` (`is_simulated=False`) with 3 vertical zones
   (`ZONE-UPPER`, `ZONE-MID`, `ZONE-LOWER`) and active paddy batch `PADDY-2026-01`
   (`qr_code_payload="SSG:TS-DEMO-01:PADDY-2026-01"`).
2. Five regional Telangana State Warehousing Corporation (TGSWC) demo facilities across
   Hyderabad, Nalgonda, Karimnagar, Nizamabad, and Warangal — all strictly tagged
   `is_simulated=True` with realistic simulated Red/Orange/Fault counts so Tab 4 populates immediately.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import EventLogRecord, GrainBatch, SensorRegistryRecord, StorageZone, Warehouse
from backend.schemas import SimulatedTelanganaRegion

PRIMARY_WAREHOUSE_ID = "TS-DEMO-01"
PRIMARY_BATCH_ID = "PADDY-2026-01"
PRIMARY_BATCH_LABEL = "Kharif Paddy Lot #01 — Medchal Pilot Stack"
PRIMARY_QR_PAYLOAD = "SSG:TS-DEMO-01:PADDY-2026-01"
PRIMARY_STORAGE_DAYS = 52

PRIMARY_ZONES: tuple[tuple[str, str, str], ...] = (
    ("ZONE-UPPER", "Upper", "Upper • Roof Headspace"),
    ("ZONE-MID", "Middle", "Mid • Core Grain Stack"),
    ("ZONE-LOWER", "Lower", "Lower • Plinth Stack"),
)

# 5 TGSWC Regional Offices — explicitly marked simulated for operational & scientific honesty
SIMULATED_TELANGANA_SPECS: tuple[dict[str, Any], ...] = (
    {
        "warehouse_id": "TS-REG-HYD-01",
        "name": "TGSWC Sanathnagar Buffer Complex (Demo)",
        "district": "Hyderabad",
        "region_office": "Hyderabad",
        "grain_type": "paddy",
        "storage_days": 38,
        "qty_mt": 620.0,
        "simulated_temp_c": 27.6,
        "simulated_humidity_pct": 61.5,
        "simulated_emc_proxy_pct": 12.1,
        "simulated_risk_level": "LOW",
        "simulated_red_count": 0,
        "simulated_orange_count": 1,
        "simulated_fault_count": 0,
        "status_note": "Simulated baseline storage profile — dry ambient ventilation stable.",
    },
    {
        "warehouse_id": "TS-REG-NLG-01",
        "name": "TGSWC Miryalaguda Paddy Hub (Demo)",
        "district": "Nalgonda",
        "region_office": "Nalgonda",
        "grain_type": "paddy",
        "storage_days": 64,
        "qty_mt": 840.0,
        "simulated_temp_c": 30.8,
        "simulated_humidity_pct": 74.6,
        "simulated_emc_proxy_pct": 13.8,
        "simulated_risk_level": "MODERATE",
        "simulated_red_count": 0,
        "simulated_orange_count": 2,
        "simulated_fault_count": 1,
        "status_note": "Simulated canal-belt humidity rise — preventive aeration recommended.",
    },
    {
        "warehouse_id": "TS-REG-KRM-01",
        "name": "TGSWC Jammikunta Procurement Godown (Demo)",
        "district": "Karimnagar",
        "region_office": "Karimnagar",
        "grain_type": "paddy",
        "storage_days": 45,
        "qty_mt": 540.0,
        "simulated_temp_c": 28.4,
        "simulated_humidity_pct": 63.8,
        "simulated_emc_proxy_pct": 12.4,
        "simulated_risk_level": "LOW",
        "simulated_red_count": 0,
        "simulated_orange_count": 0,
        "simulated_fault_count": 0,
        "status_note": "Simulated Kharif paddy stack — safe dew-point margin (>8°C).",
    },
    {
        "warehouse_id": "TS-REG-NZB-01",
        "name": "TGSWC Bodhan Agri Storage Unit (Demo)",
        "district": "Nizamabad",
        "region_office": "Nizamabad",
        "grain_type": "wheat",
        "storage_days": 71,
        "qty_mt": 410.0,
        "simulated_temp_c": 33.9,
        "simulated_humidity_pct": 79.2,
        "simulated_emc_proxy_pct": 15.6,
        "simulated_risk_level": "HIGH",
        "simulated_red_count": 2,
        "simulated_orange_count": 1,
        "simulated_fault_count": 1,
        "status_note": "Simulated elevated moisture & warm core — priority stack inspection demo.",
    },
    {
        "warehouse_id": "TS-REG-WRG-01",
        "name": "TGSWC Enumamula Market Yard Silo (Demo)",
        "district": "Warangal",
        "region_office": "Warangal",
        "grain_type": "paddy",
        "storage_days": 29,
        "qty_mt": 710.0,
        "simulated_temp_c": 28.9,
        "simulated_humidity_pct": 65.2,
        "simulated_emc_proxy_pct": 12.6,
        "simulated_risk_level": "LOW",
        "simulated_red_count": 0,
        "simulated_orange_count": 1,
        "simulated_fault_count": 0,
        "status_note": "Simulated fresh intake lot — environmental moisture proxy within target.",
    },
)

_SPEC_BY_WAREHOUSE_ID: dict[str, dict[str, Any]] = {
    item["warehouse_id"]: item for item in SIMULATED_TELANGANA_SPECS
}


def seed_initial_data(db: Session, *, reference_now: datetime | None = None) -> None:
    """Idempotently populate `TS-DEMO-01` + 5 simulated Telangana TGSWC regional warehouses."""
    now_utc = (reference_now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    primary_start_date = (now_utc - timedelta(days=PRIMARY_STORAGE_DAYS)).date().isoformat()

    # 1. Primary live demo warehouse (`is_simulated=False`)
    primary_wh = db.get(Warehouse, PRIMARY_WAREHOUSE_ID)
    if primary_wh is None:
        db.add(
            Warehouse(
                warehouse_id=PRIMARY_WAREHOUSE_ID,
                name="TGSWC Pilot Silo — Medchal Live Telemetry Node",
                district="Medchal-Malkajgiri",
                region_office="Hyderabad",
                is_simulated=False,
            )
        )
    else:
        primary_wh.is_simulated = False

    db.flush()

    # 2. 3 vertical zones inside `TS-DEMO-01`
    for zone_id, layer_pos, label in PRIMARY_ZONES:
        existing_zone = db.get(StorageZone, zone_id)
        if existing_zone is None:
            db.add(
                StorageZone(
                    zone_id=zone_id,
                    warehouse_id=PRIMARY_WAREHOUSE_ID,
                    layer_position=layer_pos,
                    label=label,
                )
            )
        elif not existing_zone.label:
            existing_zone.label = label

    db.flush()

    # 3. Primary paddy batch `PADDY-2026-01` (stored 52 days) with QR payload + Phase 2 metadata
    primary_start_iso = (now_utc - timedelta(days=PRIMARY_STORAGE_DAYS)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    existing_batch = db.get(GrainBatch, PRIMARY_BATCH_ID)
    if existing_batch is None:
        db.add(
            GrainBatch(
                batch_id=PRIMARY_BATCH_ID,
                zone_id="ZONE-MID",
                grain_type="paddy",
                batch_label=PRIMARY_BATCH_LABEL,
                start_date=primary_start_date,
                batch_start_date=primary_start_iso,
                initial_moisture=12.8,
                qty_mt=480.0,
                quantity=480.0,
                status="ACTIVE",
                safe_temp_limit_c=30.0,
                safe_moisture_limit_pct=14.0,
                safe_rh_limit_pct=70.0,
                qr_code_payload=PRIMARY_QR_PAYLOAD,
            )
        )
    else:
        if not existing_batch.batch_label:
            existing_batch.batch_label = PRIMARY_BATCH_LABEL
        if not existing_batch.qr_code_payload:
            existing_batch.qr_code_payload = PRIMARY_QR_PAYLOAD
        if not existing_batch.batch_start_date:
            existing_batch.batch_start_date = f"{existing_batch.start_date[:10]}T00:00:00Z"
        if existing_batch.initial_moisture is None:
            existing_batch.initial_moisture = 12.8
        if existing_batch.quantity is None:
            existing_batch.quantity = float(existing_batch.qty_mt)
        if not existing_batch.status:
            existing_batch.status = "ACTIVE"

    # 3b. Seed 8 physical ESP32 sensors + virtual node IDs in `sensors` registry
    default_sensors = (
        ("ESP32-HW-U1", "ZONE-UPPER", "DHT22+DS18B20", "GPIO16/GPIO4"),
        ("ESP32-HW-M1", "ZONE-MID", "DHT22+DS18B20+CAP_MOIST+MQ135", "GPIO17/GPIO4/GPIO34/GPIO32"),
        ("ESP32-HW-L1", "ZONE-LOWER", "DS18B20+CAP_MOIST+MQ135", "GPIO4/GPIO35/GPIO32"),
        ("WOKWI-ESP32-U1", "ZONE-UPPER", "WOKWI_DHT22", "GPIO4"),
        ("WOKWI-ESP32-M1", "ZONE-MID", "WOKWI_DHT22", "GPIO16"),
        ("WOKWI-ESP32-L1", "ZONE-LOWER", "WOKWI_DHT22", "GPIO17"),
        ("VSIM-ESP32-U1", "ZONE-UPPER", "VIRTUAL_SILO", "VIRTUAL"),
        ("VSIM-ESP32-M1", "ZONE-MID", "VIRTUAL_SILO", "VIRTUAL"),
        ("VSIM-ESP32-L1", "ZONE-LOWER", "VIRTUAL_SILO", "VIRTUAL"),
    )
    now_iso = now_utc.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    for s_id, z_id, s_type, pin_str in default_sensors:
        if db.get(SensorRegistryRecord, s_id) is None:
            db.add(
                SensorRegistryRecord(
                    sensor_id=s_id,
                    warehouse_id=PRIMARY_WAREHOUSE_ID,
                    zone_id=z_id,
                    sensor_type=s_type,
                    gpio_pin=pin_str,
                    updated_at=now_iso,
                )
            )

    # 3c. Seed immutable BATCH_INTAKE event if none exists for PADDY-2026-01
    existing_intake = (
        db.execute(
            select(EventLogRecord).where(
                EventLogRecord.batch_id == PRIMARY_BATCH_ID,
                EventLogRecord.event_type == "BATCH_INTAKE",
            )
        )
        .scalars()
        .first()
    )
    if existing_intake is None:
        db.add(
            EventLogRecord(
                batch_id=PRIMARY_BATCH_ID,
                warehouse_id=PRIMARY_WAREHOUSE_ID,
                zone_id="ZONE-MID",
                event_type="BATCH_INTAKE",
                actor="TGSWC Intake Gate",
                summary_en=(
                    f"Batch {PRIMARY_BATCH_ID} (paddy, 480.0 MT, initial moisture 12.8%) "
                    f"registered into {PRIMARY_WAREHOUSE_ID} across Upper/Mid/Lower bays."
                ),
                summary_te=(
                    f"బ్యాచ్ {PRIMARY_BATCH_ID} (వరి ధాన్యం, 480.0 MT, ప్రారంభ తేమ 12.8%) "
                    f"{PRIMARY_WAREHOUSE_ID} గిడ్డంగిలో నిల్వకు నమోదు చేయబడింది."
                ),
                payload_json='{"grain_type":"paddy","quantity_mt":480.0,"initial_moisture_pct":12.8,"status":"ACTIVE"}',
                created_at=primary_start_iso,
            )
        )

    # 4. 5 Telangana Regional Overview demo warehouses (`is_simulated=True` strictly enforced)
    for spec in SIMULATED_TELANGANA_SPECS:
        wh_id = str(spec["warehouse_id"])
        existing_reg = db.get(Warehouse, wh_id)
        if existing_reg is None:
            db.add(
                Warehouse(
                    warehouse_id=wh_id,
                    name=str(spec["name"]),
                    district=str(spec["district"]),
                    region_office=str(spec["region_office"]),
                    is_simulated=True,
                )
            )
        else:
            existing_reg.is_simulated = True

    db.commit()


def build_simulated_telangana_regions(db: Session) -> list[SimulatedTelanganaRegion]:
    """Query all `is_simulated=True` warehouses and return badge-ready regional cards."""
    rows = (
        db.execute(
            select(Warehouse)
            .where(Warehouse.is_simulated.is_(True))
            .order_by(Warehouse.warehouse_id.asc())
        )
        .scalars()
        .all()
    )
    results: list[SimulatedTelanganaRegion] = []
    for row in rows:
        if row.warehouse_id not in _SPEC_BY_WAREHOUSE_ID:
            continue
        spec = _SPEC_BY_WAREHOUSE_ID[row.warehouse_id]
        results.append(
            SimulatedTelanganaRegion(
                warehouse_id=row.warehouse_id,
                name=row.name,
                district=row.district,
                region_office=row.region_office,
                is_simulated=True,
                demo_badge="SIMULATED DEMO DATA",
                grain_type=spec.get("grain_type", "paddy"),
                storage_days=int(spec.get("storage_days", 40)),
                qty_mt=float(spec.get("qty_mt", 500.0)),
                simulated_temp_c=float(spec.get("simulated_temp_c", 28.5)),
                simulated_humidity_pct=float(spec.get("simulated_humidity_pct", 64.0)),
                simulated_emc_proxy_pct=float(spec.get("simulated_emc_proxy_pct", 12.5)),
                simulated_risk_level=spec.get("simulated_risk_level", "LOW"),
                simulated_red_count=int(spec.get("simulated_red_count", 0)),
                simulated_orange_count=int(spec.get("simulated_orange_count", 0)),
                simulated_fault_count=int(spec.get("simulated_fault_count", 0)),
                status_note=str(
                    spec.get(
                        "status_note",
                        "Simulated regional overview record — labeled demo data only.",
                    )
                ),
            )
        )
    return results
