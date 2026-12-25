"""Pydantic v2 Request & Response Schemas for Smart Storage Guardian Backend."""

from __future__ import annotations

import base64
import math
import re
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ZoneId = Literal["ZONE-UPPER", "ZONE-MID", "ZONE-LOWER"]
GrainType = Literal["paddy", "wheat"]
SourceMode = Literal["virtual_silo", "wokwi_esp32", "esp32_hardware"]
SensorStatus = Literal["ok", "offline", "stuck", "implausible", "fault", "error"]
DataStatus = Literal["VALID", "DATA_UNAVAILABLE", "SENSOR_FAULT"]
RiskLevel = Literal["LOW", "MODERATE", "HIGH", "CRITICAL", "DATA_UNAVAILABLE"]
AlertStatus = Literal["OPEN", "ACKNOWLEDGED", "RESOLVED"]
LedColor = Literal["GREEN", "ORANGE", "RED", "AMBER_FAULT"]
ScenarioCommand = Literal[
    "normal",
    "humidity_creep",
    "hotspot_mid",
    "transient_spikes",
    "sensor_disconnect",
    "sensor_stuck",
    "sensor_implausible",
    "wifi_outage_sync",
    "stop",
    "resume_hardware",
]

ORDERED_ZONES: tuple[ZoneId, ...] = ("ZONE-UPPER", "ZONE-MID", "ZONE-LOWER")
MAX_PHOTO_DATA_URL_BYTES = 2 * 1024 * 1024  # 2 MB cap
_SAFE_PHOTO_DATA_URL_RE = re.compile(
    r"^data:image/(?:png|jpeg|webp);base64,[A-Za-z0-9+/=]+$",
    re.IGNORECASE,
)

HONEST_DISCLAIMER: str = (
    "Environmental spoilage-risk early warning only — does not directly detect "
    "mycotoxins or replace lab testing."
)


def utc_now_iso(dt: datetime | None = None, *, timespec: str = "seconds") -> str:
    """Return a strict timezone-aware UTC ISO-8601 timestamp ending in 'Z'."""
    target = dt if dt is not None else datetime.now(timezone.utc)
    if target.tzinfo is None:
        raise ValueError("Datetime must be timezone-aware (UTC).")
    return target.astimezone(timezone.utc).isoformat(timespec=timespec).replace("+00:00", "Z")


def parse_utc_timestamp(ts: str) -> datetime:
    """Parse an ISO-8601 UTC string into a timezone-aware UTC datetime."""
    if not isinstance(ts, str) or "T" not in ts:
        raise ValueError(f"Invalid UTC ISO-8601 timestamp: {ts!r}")
    normalized = ts[:-1] + "+00:00" if ts.endswith("Z") else ts
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        raise ValueError(f"Timestamp must include UTC timezone or trailing 'Z': {ts!r}")
    return parsed.astimezone(timezone.utc)


class HardwareTwinState(BaseModel):
    """Synchronized ESP32 hardware twin actuator state (3 RGB LEDs + Buzzer)."""

    model_config = ConfigDict(extra="forbid")

    led_u: LedColor = "GREEN"
    led_m: LedColor = "GREEN"
    led_l: LedColor = "GREEN"
    buzzer_active: bool = False


class SensorReadingPayload(BaseModel):
    """Incoming edge telemetry payload (accepts raw sensor faults for FaultGuard triage)."""

    model_config = ConfigDict(extra="forbid")

    seq_id: int = Field(..., ge=1)
    warehouse_id: str = Field(default="TS-DEMO-01", min_length=1)
    zone_id: ZoneId
    batch_id: str = Field(default="PADDY-2026-01", min_length=1)
    sensor_id: str = Field(..., min_length=1)
    timestamp: str
    temperature_c: float | None = Field(default=None)
    humidity_pct: float | None = Field(default=None)
    grain_probe_temp_c: float | None = Field(default=None)
    gas_proxy_ppm: float | None = Field(default=None)
    grain_moisture_measured: float | None = Field(default=None)
    moisture_mid: float | None = Field(default=None)
    moisture_lower: float | None = Field(default=None)
    mq135_raw: int | None = Field(default=None, ge=0, le=4095)
    mq135_ppm: float | None = Field(default=None)
    sensor_health: dict[str, Any] | str | None = Field(default=None)
    source_mode: SourceMode = Field(default="virtual_silo")
    buffered_offline: bool = Field(default=False)
    sensor_status: SensorStatus = Field(default="ok")

    @field_validator("seq_id", mode="before")
    @classmethod
    def _reject_bool_seq_id(cls, value: Any) -> Any:
        if isinstance(value, bool):
            raise ValueError("seq_id must be an integer >= 1, not boolean.")
        return value

    @field_validator(
        "temperature_c",
        "humidity_pct",
        "grain_probe_temp_c",
        "gas_proxy_ppm",
        "grain_moisture_measured",
        "moisture_mid",
        "moisture_lower",
        "mq135_ppm",
        mode="before",
    )
    @classmethod
    def _clean_float_or_none(cls, value: Any) -> Any:
        if value is None or value == "":
            return None
        if isinstance(value, bool):
            raise ValueError("Numeric sensor field cannot be boolean.")
        if isinstance(value, str) and value.strip().lower() in {"nan", "+nan", "-nan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"}:
            raise ValueError("Non-finite numeric sensor value is not allowed.")
        if isinstance(value, (int, float)) and (math.isnan(value) or math.isinf(value)):
            return None
        return value

    @field_validator("timestamp")
    @classmethod
    def _validate_utc_z_timestamp(cls, value: str) -> str:
        if not isinstance(value, str) or "T" not in value:
            raise ValueError("timestamp must be a valid UTC ISO-8601 string ending in 'Z'.")
        dt = parse_utc_timestamp(value)
        return utc_now_iso(dt)

    @model_validator(mode="after")
    def _enforce_scientific_honesty(self) -> SensorReadingPayload:
        if self.grain_moisture_measured is not None:
            if self.source_mode in ("virtual_silo", "wokwi_esp32"):
                raise ValueError(
                    "Scientific honesty violation: grain_moisture_measured must be null "
                    f"when source_mode is '{self.source_mode}'."
                )
            if not (0.0 < self.grain_moisture_measured <= 50.0):
                raise ValueError("Calibrated grain_moisture_measured must be within (0, 50]%.")

        for field_name in ("moisture_mid", "moisture_lower"):
            m_val = getattr(self, field_name)
            if m_val is not None:
                if self.source_mode in ("virtual_silo", "wokwi_esp32"):
                    raise ValueError(
                        f"Scientific honesty violation: {field_name} must be null "
                        f"when source_mode is '{self.source_mode}'."
                    )
                if not (0.0 < m_val <= 50.0):
                    raise ValueError(f"Calibrated {field_name} must be within (0, 50]%.")

        if self.sensor_status == "offline":
            if self.source_mode == "esp32_hardware":
                # Hardware nodes may share ADC/1-Wire pins across zones when one DHT22 goes offline;
                # clear offline zone metrics so sibling healthy zones in the same batch still ingest cleanly.
                self.temperature_c = None
                self.humidity_pct = None
                self.grain_probe_temp_c = None
                self.gas_proxy_ppm = None
                self.moisture_mid = None
                self.moisture_lower = None
                self.mq135_raw = None
                self.mq135_ppm = None
            elif (
                self.temperature_c is not None
                or self.humidity_pct is not None
                or self.grain_probe_temp_c is not None
                or self.gas_proxy_ppm is not None
                or self.moisture_mid is not None
                or self.moisture_lower is not None
                or self.mq135_raw is not None
                or self.mq135_ppm is not None
            ):
                raise ValueError(
                    "Offline sensors must emit null for temperature, humidity, probe, moisture, and gas fields."
                )
        return self


class FeatureContributionPayload(BaseModel):
    """Per-feature ranked contribution bar item for explainable AI cards."""

    model_config = ConfigDict(extra="forbid")

    factor: str
    impact_pct: float = Field(..., ge=0.0, le=100.0)
    value_summary: str


class MoistureSanityPayload(BaseModel):
    """EMC sanity cross-check against physical capacitive grain moisture probe."""

    model_config = ConfigDict(extra="forbid")

    measured_moisture_pct: float | None = None
    emc_henderson_pct: float | None = None
    emc_chung_pfost_pct: float | None = None
    emc_consensus_pct: float | None = None
    divergence_pct: float | None = None
    sanity_status: str = "PROXY_ONLY"
    note_en: str = ""
    note_te: str = ""


class ExposureMetricsPayload(BaseModel):
    """Cumulative storage stress exposure metrics (Item 10)."""

    model_config = ConfigDict(extra="forbid")

    degree_hours_above_safe_temp: float = 0.0
    hours_above_safe_moisture: float = 0.0
    hours_above_safe_rh: float = 0.0
    hours_in_condensation_risk: float = 0.0
    hours_in_gas_risk: float = 0.0
    safe_temp_limit_c: float = 30.0
    safe_moisture_limit_pct: float = 14.0
    safe_rh_limit_pct: float = 70.0


class BilingualTextPayload(BaseModel):
    """English + UTF-8 Telugu localized string pair."""

    model_config = ConfigDict(extra="forbid")

    en: str
    te: str


class MarkInspectedRequest(BaseModel):
    """1-click 'Mark Inspected' request from the Inspection Priority Queue card."""

    model_config = ConfigDict(extra="forbid")

    batch_id: str = Field(default="PADDY-2026-01", min_length=1)
    zone_id: ZoneId
    inspector_name: str = Field(default="Duty Supervisor", min_length=1, max_length=120)
    notes: str = Field(default="Priority queue stack inspection completed.", min_length=1, max_length=2000)
    alert_id: int | None = Field(default=None, ge=1)


class RiskAssessmentPayload(BaseModel):
    """Unified explainable risk evaluation output aligned with frontend + forecast + hardware twin."""

    model_config = ConfigDict(extra="forbid")

    batch_id: str
    zone_id: ZoneId
    timestamp: str
    data_status: DataStatus
    fault_reason: str | None = None
    is_quarantined: bool = False
    quarantine_reason: str | None = None
    detected_faults: list[str] = Field(default_factory=list)
    reliability_score: float | None = None
    calibrated_temp_c: float | None = None
    calibration_offset_c: float = 0.0
    rh_ma_short_pct: float | None = None
    rh_ma_medium_pct: float | None = None
    rh_slope_1h_pct_per_hr: float | None = None
    rh_slope_6h_pct_per_hr: float | None = None
    rh_slope_24h_pct_per_hr: float | None = None
    rh_trend_label: str | None = None
    rh_trend_label_te: str | None = None
    moisture_emc_sanity: MoistureSanityPayload | None = None
    mq135_warming_up: bool = False
    mq135_rs_r0_ratio: float | None = None
    condensation_risk_tier: str | None = None
    condensation_risk_tier_te: str | None = None
    ewma_cusum: dict[str, Any] | None = None
    spatial_hotspot: dict[str, Any] | None = None
    pest_risk_score: float | None = None
    spoilage_risk_score: float | None = None
    safe_storage_index: float | None = None
    anomaly_score: float | None = None
    indicator_flags: list[str] = Field(default_factory=list)
    predicted_breach_eta_hours: float | None = None
    dew_point_c: float | None = None
    condensation_margin_c: float | None = None
    estimated_emc_pct: float | None = None
    water_activity_proxy: float | None = None
    cumulative_spoilage_index: float | None = None
    cross_zone_delta_t_c: float | None = None
    physics_score: float | None = None
    physics_risk_score: float | None = None
    risk_score: float | None = None
    model_inputs: list[float] | None = Field(default=None, exclude=True)
    ml_risk_prob_12h: float | None = None
    raw_ml_risk_prob_12h: float | None = None
    safety_floor_overridden: bool = False
    forecast_temp_6h: float | None = None
    forecast_rh_6h: float | None = None
    risk_level: RiskLevel
    disagreement_flag: bool
    disagreement_note: str | None = None
    fixed_threshold_triggered: bool
    top_contributors: list[FeatureContributionPayload] = Field(default_factory=list)
    reason_code: str | None = None
    explanation: BilingualTextPayload | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)
    recommended_action: BilingualTextPayload | None = None
    alert_english: str
    alert_telugu: str
    hardware_twin: HardwareTwinState | None = None
    disclaimer: str = Field(default=HONEST_DISCLAIMER)


class IngestedItemSummary(BaseModel):
    """Per-reading ingestion outcome returned by `POST /api/readings`."""

    reading: SensorReadingPayload
    risk: RiskAssessmentPayload
    alert_id: int | None = None


class SingleReadingIngestResponse(BaseModel):
    """Response for a single-object `POST /api/readings` (`201 Created`)."""

    accepted: int = 1
    duplicates_skipped: int = 0
    alerts_created: int
    reading: SensorReadingPayload
    risk: RiskAssessmentPayload
    alert_id: int | None = None


class BatchReadingIngestResponse(BaseModel):
    """Response for a JSON-array `POST /api/readings` (`200 OK`)."""

    accepted: int
    duplicates_skipped: int
    alerts_created: int
    suppressed_by_hardware_lease: bool = False
    suppressed_by_demo_override: bool = False
    results: list[IngestedItemSummary]


class AlertResponse(BaseModel):
    """Hydrated alert object with parsed UTF-8 explanation JSON and bilingual guidance."""

    alert_id: int
    batch_id: str
    zone_id: str
    timestamp: str
    data_status: DataStatus
    risk_level: RiskLevel
    physics_score: float | None = None
    risk_score: float | None = None
    ml_risk_prob_12h: float | None = None
    forecast_temp_6h: float | None = None
    forecast_rh_6h: float | None = None
    disagreement_flag: bool
    disagreement_note: str | None = None
    fixed_threshold_triggered: bool
    status: AlertStatus
    fault_reason: str | None = None
    dew_point_c: float | None = None
    condensation_margin_c: float | None = None
    estimated_emc_pct: float | None = None
    water_activity_proxy: float | None = None
    cumulative_spoilage_index: float | None = None
    cross_zone_delta_t_c: float | None = None
    top_contributors: list[FeatureContributionPayload] = Field(default_factory=list)
    reason_code: str | None = None
    explanation: BilingualTextPayload | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)
    recommended_action: BilingualTextPayload | None = None
    alert_english: str
    alert_telugu: str
    hardware_twin: HardwareTwinState | None = None
    disclaimer: str = Field(default=HONEST_DISCLAIMER)


class InspectionCreate(BaseModel):
    """Operator physical warehouse inspection submission payload (optional photo <= 2 MB)."""

    model_config = ConfigDict(extra="forbid")

    alert_id: int | None = Field(default=None, ge=1)
    batch_id: str = Field(default="PADDY-2026-01", min_length=1)
    zone_id: ZoneId
    inspector_name: str = Field(..., min_length=1, max_length=120)
    finding: str = Field(..., min_length=1, max_length=2000)
    action_taken: str = Field(..., min_length=1, max_length=2000)
    photo_data_url: str | None = Field(default=None)
    alert_status: Literal["ACKNOWLEDGED", "RESOLVED"] = Field(default="RESOLVED")

    @field_validator("photo_data_url")
    @classmethod
    def _validate_photo_size(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        cleaned = value.strip()
        if len(cleaned.encode("utf-8")) > MAX_PHOTO_DATA_URL_BYTES:
            raise ValueError("photo_data_url exceeds maximum allowed size of 2 MB.")
        if not _SAFE_PHOTO_DATA_URL_RE.match(cleaned):
            raise ValueError(
                "photo_data_url must be a valid base64 data:image/(png|jpeg|webp) URI."
            )
        b64_part = cleaned.split(",", 1)[1]
        try:
            base64.b64decode(b64_part, validate=True)
        except Exception as exc:
            raise ValueError("photo_data_url contains invalid base64 data.") from exc
        return cleaned


class InspectionResponse(BaseModel):
    """Persisted inspection log response with linked alert status update outcome."""

    inspection_id: int
    alert_id: int | None = None
    linked_alert_status: AlertStatus | None = None
    batch_id: str
    zone_id: str
    inspector_name: str
    finding: str
    action_taken: str
    photo_data_url: str | None = None
    created_at: str


class ScenarioTriggerRequest(BaseModel):
    """1-click live demo scenario runner request payload."""

    model_config = ConfigDict(extra="forbid")

    scenario: ScenarioCommand = Field(default="humidity_creep")
    speed_sec: float = Field(default=0.6, ge=0.02, le=10.0)
    steps: int = Field(default=24, ge=1, le=200)
    force: bool = Field(default=False)
    override_hardware_lease: bool = Field(default=False)


class ScenarioStatusResponse(BaseModel):
    """Status snapshot for the background live scenario simulator."""

    running: bool
    scenario: str | None = None
    steps_completed: int = 0
    total_steps: int = 0
    speed_sec: float | None = None
    offline_queue_depth: int = 0
    lease_overridden: bool = False
    suppressed_by_hardware_lease: bool = False
    message: str


class SimulatedTelanganaRegion(BaseModel):
    """Explicitly tagged regional Telangana TGSWC demo warehouse summary."""

    warehouse_id: str
    name: str
    district: str
    region_office: str
    is_simulated: Literal[True] = True
    demo_badge: str = "SIMULATED DEMO DATA"
    grain_type: GrainType
    storage_days: int
    qty_mt: float
    simulated_temp_c: float
    simulated_humidity_pct: float
    simulated_emc_proxy_pct: float
    simulated_risk_level: Literal["LOW", "MODERATE", "HIGH"]
    simulated_red_count: int = 0
    simulated_orange_count: int = 0
    simulated_fault_count: int = 0
    status_note: str


class ZoneOverviewCard(BaseModel):
    """Live zone telemetry + risk + freshness state for `GET /api/dashboard/overview`."""

    zone_id: ZoneId
    layer_position: str
    label: str | None = None
    latest_reading: SensorReadingPayload | None = None
    risk: RiskAssessmentPayload
    freshness_seconds: float | None = None
    is_stale: bool
    is_offline: bool


class DashboardOverviewResponse(BaseModel):
    """Primary dashboard payload combining live `TS-DEMO-01` zones and flagged regional demo data."""

    generated_at: str
    warehouse_id: str
    warehouse_name: str
    district: str
    region_office: str
    is_simulated: bool
    batch_id: str
    grain_type: GrainType
    batch_start_date: str | None = None
    initial_moisture: float | None = None
    quantity: float | None = None
    batch_status: str = "ACTIVE"
    storage_days: int
    storage_duration_hours: float | None = None
    storage_duration_days: float | None = None
    exposure_metrics: ExposureMetricsPayload | None = None
    qty_mt: float
    qr_code_payload: str | None = None
    stale_threshold_seconds: float
    active_alert_count: int
    total_readings_ingested: int
    active_scenario: ScenarioStatusResponse
    hardware_twin: HardwareTwinState | None = None
    zones: list[ZoneOverviewCard]
    simulated_telangana_regions: list[SimulatedTelanganaRegion]
    disclaimer: str = Field(default=HONEST_DISCLAIMER)


class BatchDetailResponse(BaseModel):
    """QR batch lookup payload for `GET /api/batches/{batch_id}`."""

    batch_id: str
    warehouse_id: str
    warehouse_name: str
    zone_id: str
    grain_type: GrainType
    batch_label: str | None = None
    start_date: str
    batch_start_date: str | None = None
    initial_moisture: float | None = None
    quantity: float | None = None
    status: str = "ACTIVE"
    storage_days: int
    storage_duration_hours: float = 0.0
    storage_duration_days: float = 0.0
    exposure_metrics: ExposureMetricsPayload = Field(default_factory=ExposureMetricsPayload)
    qty_mt: float
    qr_code_payload: str
    open_alert_count: int
    total_readings: int
    latest_zones: list[ZoneOverviewCard]
    hardware_twin: HardwareTwinState | None = None
    disclaimer: str = Field(default=HONEST_DISCLAIMER)


class SensorCalibrationUpdateRequest(BaseModel):
    """Update per-sensor temperature calibration offset."""

    model_config = ConfigDict(extra="forbid")

    sensor_id: str = Field(..., min_length=1, max_length=64)
    calibration_offset_c: float = Field(..., ge=-15.0, le=15.0)
    batch_id: str = Field(default="PADDY-2026-01", min_length=1)
    actor: str = Field(default="Supervisor", min_length=1, max_length=120)


class HistoryPoint(BaseModel):
    """Single chronological telemetry + physics + ML race point for `GET /api/batches/{batch_id}/history`."""

    seq_id: int
    zone_id: ZoneId
    sensor_id: str
    timestamp: str
    sensor_status: SensorStatus
    buffered_offline: bool
    temperature_c: float | None = None
    humidity_pct: float | None = None
    grain_probe_temp_c: float | None = None
    gas_proxy_ppm: float | None = None
    dew_point_c: float | None = None
    condensation_margin_c: float | None = None
    estimated_emc_pct: float | None = None
    water_activity_proxy: float | None = None
    cumulative_spoilage_index: float | None = None
    cross_zone_delta_t_c: float | None = None
    physics_score: float | None = None
    risk_score: float | None = None
    ml_risk_prob_12h: float | None = None
    forecast_temp_6h: float | None = None
    forecast_rh_6h: float | None = None
    data_status: DataStatus
    risk_level: RiskLevel
    disagreement_flag: bool
    fixed_threshold_triggered: bool


class BatchHistoryResponse(BaseModel):
    """Chronological time-series arrays for charts and the Fixed-vs-Guardian Live Race."""

    batch_id: str
    grain_type: GrainType
    storage_days: int
    limit_per_zone: int
    total_points: int
    series: list[HistoryPoint]
    by_zone: dict[str, list[HistoryPoint]]
    disclaimer: str = Field(default=HONEST_DISCLAIMER)
