"""10-Table SQLAlchemy 2.0 ORM Schema for Smart Storage Guardian.

Tables:
1. `warehouses`
2. `storage_zones`
3. `grain_batches`
4. `sensor_readings`  (with `UniqueConstraint("sensor_id", "seq_id", name="uq_sensor_seq")`)
5. `risk_alerts`
6. `inspection_logs`
7. `moisture_samples` (manual meter / lab grain moisture samples, separate from EMC proxy)
8. `sensors`
9. `analytics_states`
10. `event_logs`
"""

from __future__ import annotations

from sqlalchemy import Boolean, CheckConstraint, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """SQLAlchemy 2.0 declarative base class."""


class Warehouse(Base):
    """Registered grain storage facility (live pilot node or flagged regional demo node)."""

    __tablename__ = "warehouses"

    warehouse_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    district: Mapped[str] = mapped_column(String(100), nullable=False)
    region_office: Mapped[str] = mapped_column(String(100), nullable=False)
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class StorageZone(Base):
    """Vertical thermal/moisture monitoring zone inside a warehouse silo/godown."""

    __tablename__ = "storage_zones"

    zone_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    warehouse_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("warehouses.warehouse_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    layer_position: Mapped[str] = mapped_column(String(32), nullable=False)
    label: Mapped[str | None] = mapped_column(String(120), nullable=True)


class GrainBatch(Base):
    """Stored grain lot metadata driving crop-specific EMC physics, age weighting, and QR lookup."""

    __tablename__ = "grain_batches"

    batch_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    zone_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("storage_zones.zone_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    grain_type: Mapped[str] = mapped_column(String(32), nullable=False)
    batch_label: Mapped[str | None] = mapped_column(String(160), nullable=True)
    start_date: Mapped[str] = mapped_column(String(32), nullable=False)
    batch_start_date: Mapped[str | None] = mapped_column(String(40), nullable=True)
    initial_moisture: Mapped[float | None] = mapped_column(Float, nullable=True, default=12.8)
    qty_mt: Mapped[float] = mapped_column(Float, nullable=False)
    quantity: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")
    safe_temp_limit_c: Mapped[float | None] = mapped_column(Float, nullable=True, default=30.0)
    safe_moisture_limit_pct: Mapped[float | None] = mapped_column(Float, nullable=True, default=14.0)
    safe_rh_limit_pct: Mapped[float | None] = mapped_column(Float, nullable=True, default=70.0)
    cum_degree_hours_above_safe: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cum_hours_above_safe_moisture: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cum_hours_above_safe_rh: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cum_hours_condensation_risk: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    cum_hours_gas_risk: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    qr_code_payload: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)


class SensorReadingRecord(Base):
    """Deduplicated edge telemetry records with `(sensor_id, seq_id)` uniqueness guarantee."""

    __tablename__ = "sensor_readings"
    __table_args__ = (
        UniqueConstraint("sensor_id", "seq_id", name="uq_sensor_seq"),
        Index("ix_sensor_readings_batch_ts", "batch_id", "timestamp"),
        Index("ix_sensor_readings_zone_ts", "zone_id", "timestamp"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    warehouse_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    zone_id: Mapped[str] = mapped_column(String(64), nullable=False)
    batch_id: Mapped[str] = mapped_column(String(64), nullable=False)
    sensor_id: Mapped[str] = mapped_column(String(64), nullable=False)
    seq_id: Mapped[int] = mapped_column(Integer, nullable=False)
    timestamp: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    received_at: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    temperature_c: Mapped[float | None] = mapped_column(Float, nullable=True)
    humidity_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    grain_probe_temp_c: Mapped[float | None] = mapped_column(Float, nullable=True)
    gas_proxy_ppm: Mapped[float | None] = mapped_column(Float, nullable=True)
    grain_moisture_measured: Mapped[float | None] = mapped_column(Float, nullable=True)
    moisture_mid: Mapped[float | None] = mapped_column(Float, nullable=True)
    moisture_lower: Mapped[float | None] = mapped_column(Float, nullable=True)
    mq135_raw: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mq135_ppm: Mapped[float | None] = mapped_column(Float, nullable=True)
    sensor_health: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_quarantined: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    quarantine_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    calibrated_temp_c: Mapped[float | None] = mapped_column(Float, nullable=True)
    source_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    buffered_offline: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sensor_status: Mapped[str] = mapped_column(String(32), nullable=False)


class RiskAlert(Base):
    """Persisted early-warning risk or sensor-fault alert with UTF-8 bilingual explanation JSON."""

    __tablename__ = "risk_alerts"
    __table_args__ = (
        Index("ix_risk_alerts_status_ts", "status", "timestamp"),
        Index("ix_risk_alerts_batch_zone", "batch_id", "zone_id"),
    )

    alert_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    zone_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    timestamp: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    data_status: Mapped[str] = mapped_column(String(32), nullable=False)
    risk_level: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    physics_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    ml_risk_prob_12h: Mapped[float | None] = mapped_column(Float, nullable=True)
    forecast_temp_6h: Mapped[float | None] = mapped_column(Float, nullable=True)
    forecast_rh_6h: Mapped[float | None] = mapped_column(Float, nullable=True)
    disagreement_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    fixed_threshold_triggered: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    explanation_json: Mapped[str] = mapped_column(Text, nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    explanation_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    explanation_te: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    recommended_action_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    recommended_action_te: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="OPEN")


class InspectionLog(Base):
    """Operator warehouse inspection audit record linked optionally to a `RiskAlert`."""

    __tablename__ = "inspection_logs"

    inspection_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    alert_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("risk_alerts.alert_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    batch_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    zone_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    inspector_name: Mapped[str] = mapped_column(String(120), nullable=False)
    finding: Mapped[str] = mapped_column(Text, nullable=False)
    action_taken: Mapped[str] = mapped_column(Text, nullable=False)
    photo_data_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False, index=True)


class MoistureSample(Base):
    """Manual meter / laboratory grain moisture sample, strictly separated from estimated EMC proxies."""

    __tablename__ = "moisture_samples"
    __table_args__ = (
        CheckConstraint("moisture_pct > 0 AND moisture_pct < 100", name="ck_moisture_samples_pct_range"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("grain_batches.batch_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    zone_id: Mapped[str] = mapped_column(String(32), nullable=False)
    sample_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    inspector: Mapped[str] = mapped_column(String(80), nullable=False)
    method: Mapped[str] = mapped_column(String(100), nullable=False)
    moisture_pct: Mapped[float] = mapped_column(Float, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)


class SensorRegistryRecord(Base):
    """Physical & simulated sensor registry tracking calibration offsets and reliability health."""

    __tablename__ = "sensors"

    sensor_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    warehouse_id: Mapped[str] = mapped_column(String(64), nullable=False, default="TS-DEMO-01")
    zone_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    sensor_type: Mapped[str] = mapped_column(String(32), nullable=False)
    gpio_pin: Mapped[str | None] = mapped_column(String(32), nullable=True)
    calibration_offset_c: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    calibration_scale: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    r0_clean_air_kohm: Mapped[float | None] = mapped_column(Float, nullable=True, default=76.63)
    expected_interval_sec: Mapped[float] = mapped_column(Float, nullable=False, default=10.0)
    uptime_pct: Mapped[float] = mapped_column(Float, nullable=False, default=100.0)
    packet_delivery_rate_pct: Mapped[float] = mapped_column(Float, nullable=False, default=100.0)
    completeness_pct: Mapped[float] = mapped_column(Float, nullable=False, default=100.0)
    fault_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reliability_score: Mapped[float] = mapped_column(Float, nullable=False, default=100.0)
    active_fault_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    validation_status: Mapped[str] = mapped_column(String(32), nullable=False, default="VALID")
    last_seen_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    updated_at: Mapped[str | None] = mapped_column(String(40), nullable=True)


class AnalyticsStateRecord(Base):
    """Persisted stateful EWMA / CUSUM stream parameters surviving server restarts."""

    __tablename__ = "analytics_states"

    state_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    batch_id: Mapped[str] = mapped_column(String(64), nullable=False)
    zone_id: Mapped[str] = mapped_column(String(64), nullable=False)
    metric_name: Mapped[str] = mapped_column(String(32), nullable=False)
    state_json: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)


class EventLogRecord(Base):
    """Strictly append-only immutable batch traceability & operational event audit ledger."""

    __tablename__ = "event_logs"
    __table_args__ = (
        Index("ix_event_logs_batch_ts", "batch_id", "created_at"),
        Index("ix_event_logs_type_ts", "event_type", "created_at"),
    )

    event_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[str] = mapped_column(String(64), nullable=False)
    warehouse_id: Mapped[str] = mapped_column(String(64), nullable=False, default="TS-DEMO-01")
    zone_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sensor_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    alert_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    inspection_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    actor: Mapped[str] = mapped_column(String(120), nullable=False, default="SYSTEM")
    summary_en: Mapped[str] = mapped_column(Text, nullable=False)
    summary_te: Mapped[str] = mapped_column(Text, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
