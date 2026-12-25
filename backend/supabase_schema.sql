-- Smart Storage Guardian (AICUXORA 2027 - Agriculture PS-07)
-- Idempotent PostgreSQL / Supabase Schema DDL (10 Tables + Triggers + Compatibility Views)

CREATE TABLE IF NOT EXISTS warehouses (
    warehouse_id VARCHAR(64) PRIMARY KEY,
    name VARCHAR(160) NOT NULL,
    district VARCHAR(100) NOT NULL,
    region_office VARCHAR(100) NOT NULL,
    is_simulated BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS storage_zones (
    zone_id VARCHAR(64) PRIMARY KEY,
    warehouse_id VARCHAR(64) NOT NULL REFERENCES warehouses(warehouse_id) ON DELETE CASCADE,
    layer_position VARCHAR(32) NOT NULL,
    label VARCHAR(120)
);
CREATE INDEX IF NOT EXISTS ix_storage_zones_warehouse_id ON storage_zones (warehouse_id);

CREATE TABLE IF NOT EXISTS grain_batches (
    batch_id VARCHAR(64) PRIMARY KEY,
    zone_id VARCHAR(64) NOT NULL REFERENCES storage_zones(zone_id) ON DELETE CASCADE,
    grain_type VARCHAR(32) NOT NULL,
    batch_label VARCHAR(160),
    start_date VARCHAR(32) NOT NULL,
    batch_start_date VARCHAR(40),
    initial_moisture DOUBLE PRECISION DEFAULT 12.8,
    qty_mt DOUBLE PRECISION NOT NULL,
    quantity DOUBLE PRECISION,
    status VARCHAR(32) NOT NULL DEFAULT 'ACTIVE',
    safe_temp_limit_c DOUBLE PRECISION DEFAULT 30.0,
    safe_moisture_limit_pct DOUBLE PRECISION DEFAULT 14.0,
    safe_rh_limit_pct DOUBLE PRECISION DEFAULT 70.0,
    cum_degree_hours_above_safe DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    cum_hours_above_safe_moisture DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    cum_hours_above_safe_rh DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    cum_hours_condensation_risk DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    cum_hours_gas_risk DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    qr_code_payload VARCHAR(160)
);
CREATE INDEX IF NOT EXISTS ix_grain_batches_zone_id ON grain_batches (zone_id);
CREATE INDEX IF NOT EXISTS ix_grain_batches_qr_code_payload ON grain_batches (qr_code_payload);

CREATE TABLE IF NOT EXISTS sensor_readings (
    id SERIAL PRIMARY KEY,
    warehouse_id VARCHAR(64) NOT NULL,
    zone_id VARCHAR(64) NOT NULL,
    batch_id VARCHAR(64) NOT NULL,
    sensor_id VARCHAR(64) NOT NULL,
    seq_id INTEGER NOT NULL,
    timestamp VARCHAR(40) NOT NULL,
    received_at VARCHAR(40),
    temperature_c DOUBLE PRECISION,
    humidity_pct DOUBLE PRECISION,
    grain_probe_temp_c DOUBLE PRECISION,
    gas_proxy_ppm DOUBLE PRECISION,
    grain_moisture_measured DOUBLE PRECISION,
    moisture_mid DOUBLE PRECISION,
    moisture_lower DOUBLE PRECISION,
    mq135_raw INTEGER,
    mq135_ppm DOUBLE PRECISION,
    sensor_health TEXT,
    is_quarantined BOOLEAN NOT NULL DEFAULT FALSE,
    quarantine_reason VARCHAR(64),
    calibrated_temp_c DOUBLE PRECISION,
    source_mode VARCHAR(32) NOT NULL,
    buffered_offline BOOLEAN NOT NULL DEFAULT FALSE,
    sensor_status VARCHAR(32) NOT NULL,
    CONSTRAINT uq_sensor_seq UNIQUE (sensor_id, seq_id)
);
CREATE INDEX IF NOT EXISTS ix_sensor_readings_warehouse_id ON sensor_readings (warehouse_id);
CREATE INDEX IF NOT EXISTS ix_sensor_readings_timestamp ON sensor_readings (timestamp);
CREATE INDEX IF NOT EXISTS ix_sensor_readings_received_at ON sensor_readings (received_at);
CREATE INDEX IF NOT EXISTS ix_sensor_readings_batch_ts ON sensor_readings (batch_id, timestamp);
CREATE INDEX IF NOT EXISTS ix_sensor_readings_zone_ts ON sensor_readings (zone_id, timestamp);

CREATE TABLE IF NOT EXISTS risk_alerts (
    alert_id SERIAL PRIMARY KEY,
    batch_id VARCHAR(64) NOT NULL,
    zone_id VARCHAR(64) NOT NULL,
    timestamp VARCHAR(40) NOT NULL,
    data_status VARCHAR(32) NOT NULL,
    risk_level VARCHAR(32) NOT NULL,
    physics_score DOUBLE PRECISION,
    ml_risk_prob_12h DOUBLE PRECISION,
    forecast_temp_6h DOUBLE PRECISION,
    forecast_rh_6h DOUBLE PRECISION,
    disagreement_flag BOOLEAN NOT NULL DEFAULT FALSE,
    fixed_threshold_triggered BOOLEAN NOT NULL DEFAULT FALSE,
    explanation_json TEXT NOT NULL,
    reason_code VARCHAR(64),
    explanation_en TEXT,
    explanation_te TEXT,
    evidence_json TEXT,
    recommended_action_en TEXT,
    recommended_action_te TEXT,
    status VARCHAR(32) NOT NULL DEFAULT 'OPEN'
);
CREATE INDEX IF NOT EXISTS ix_risk_alerts_batch_id ON risk_alerts (batch_id);
CREATE INDEX IF NOT EXISTS ix_risk_alerts_zone_id ON risk_alerts (zone_id);
CREATE INDEX IF NOT EXISTS ix_risk_alerts_timestamp ON risk_alerts (timestamp);
CREATE INDEX IF NOT EXISTS ix_risk_alerts_risk_level ON risk_alerts (risk_level);
CREATE INDEX IF NOT EXISTS ix_risk_alerts_status_ts ON risk_alerts (status, timestamp);
CREATE INDEX IF NOT EXISTS ix_risk_alerts_batch_zone ON risk_alerts (batch_id, zone_id);

CREATE TABLE IF NOT EXISTS inspection_logs (
    inspection_id SERIAL PRIMARY KEY,
    alert_id INTEGER REFERENCES risk_alerts(alert_id) ON DELETE SET NULL,
    batch_id VARCHAR(64) NOT NULL,
    zone_id VARCHAR(64) NOT NULL,
    inspector_name VARCHAR(120) NOT NULL,
    finding TEXT NOT NULL,
    action_taken TEXT NOT NULL,
    photo_data_url TEXT,
    created_at VARCHAR(40) NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_inspection_logs_alert_id ON inspection_logs (alert_id);
CREATE INDEX IF NOT EXISTS ix_inspection_logs_batch_id ON inspection_logs (batch_id);
CREATE INDEX IF NOT EXISTS ix_inspection_logs_zone_id ON inspection_logs (zone_id);
CREATE INDEX IF NOT EXISTS ix_inspection_logs_created_at ON inspection_logs (created_at);

CREATE TABLE IF NOT EXISTS moisture_samples (
    id SERIAL PRIMARY KEY,
    batch_id VARCHAR(64) NOT NULL REFERENCES grain_batches(batch_id) ON DELETE CASCADE,
    zone_id VARCHAR(32) NOT NULL,
    sample_id VARCHAR(64) UNIQUE NOT NULL,
    inspector VARCHAR(80) NOT NULL,
    method VARCHAR(100) NOT NULL,
    moisture_pct DOUBLE PRECISION NOT NULL CHECK (moisture_pct > 0 AND moisture_pct < 100),
    created_at VARCHAR(40) NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_moisture_samples_batch_id ON moisture_samples (batch_id);

CREATE TABLE IF NOT EXISTS sensors (
    sensor_id VARCHAR(64) PRIMARY KEY,
    warehouse_id VARCHAR(64) NOT NULL DEFAULT 'TS-DEMO-01',
    zone_id VARCHAR(64) NOT NULL,
    sensor_type VARCHAR(32) NOT NULL,
    gpio_pin VARCHAR(32),
    calibration_offset_c DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    calibration_scale DOUBLE PRECISION NOT NULL DEFAULT 1.0,
    r0_clean_air_kohm DOUBLE PRECISION DEFAULT 76.63,
    expected_interval_sec DOUBLE PRECISION NOT NULL DEFAULT 10.0,
    uptime_pct DOUBLE PRECISION NOT NULL DEFAULT 100.0,
    packet_delivery_rate_pct DOUBLE PRECISION NOT NULL DEFAULT 100.0,
    completeness_pct DOUBLE PRECISION NOT NULL DEFAULT 100.0,
    fault_count INTEGER NOT NULL DEFAULT 0,
    reliability_score DOUBLE PRECISION NOT NULL DEFAULT 100.0,
    active_fault_code VARCHAR(64),
    validation_status VARCHAR(32) NOT NULL DEFAULT 'VALID',
    last_seen_at VARCHAR(40),
    updated_at VARCHAR(40)
);
CREATE INDEX IF NOT EXISTS ix_sensors_zone_id ON sensors (zone_id);

CREATE TABLE IF NOT EXISTS analytics_states (
    state_key VARCHAR(128) PRIMARY KEY,
    batch_id VARCHAR(64) NOT NULL,
    zone_id VARCHAR(64) NOT NULL,
    metric_name VARCHAR(32) NOT NULL,
    state_json TEXT NOT NULL,
    updated_at VARCHAR(40) NOT NULL
);

CREATE TABLE IF NOT EXISTS event_logs (
    event_id SERIAL PRIMARY KEY,
    batch_id VARCHAR(64) NOT NULL,
    warehouse_id VARCHAR(64) NOT NULL DEFAULT 'TS-DEMO-01',
    zone_id VARCHAR(64),
    sensor_id VARCHAR(64),
    alert_id INTEGER,
    inspection_id INTEGER,
    event_type VARCHAR(48) NOT NULL,
    actor VARCHAR(120) NOT NULL DEFAULT 'SYSTEM',
    summary_en TEXT NOT NULL,
    summary_te TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at VARCHAR(40) NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_event_logs_batch_ts ON event_logs (batch_id, created_at);
CREATE INDEX IF NOT EXISTS ix_event_logs_type_ts ON event_logs (event_type, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS uq_event_logs_alert_type
    ON event_logs (alert_id, event_type)
    WHERE alert_id IS NOT NULL AND event_type IN ('ALERT_RAISED', 'SENSOR_QUARANTINE');

CREATE OR REPLACE FUNCTION prevent_event_logs_mutation()
RETURNS TRIGGER AS $$
BEGIN
    RAISE EXCEPTION 'event_logs is strictly append-only and immutable';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_immutable_event_logs ON event_logs;
CREATE TRIGGER trg_immutable_event_logs
BEFORE UPDATE OR DELETE ON event_logs
FOR EACH ROW EXECUTE FUNCTION prevent_event_logs_mutation();

CREATE OR REPLACE VIEW zones AS SELECT * FROM storage_zones;
CREATE OR REPLACE VIEW batches AS SELECT * FROM grain_batches;
CREATE OR REPLACE VIEW alerts AS SELECT * FROM risk_alerts;
CREATE OR REPLACE VIEW inspections AS SELECT * FROM inspection_logs;
