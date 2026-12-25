-- Smart Storage Guardian (PS-07) — Strictly Additive Supabase / PostgreSQL Migration
-- Zero destructive DDL: preserves all 6 existing tables, constraints, indexes, and live rows.

-- 1. Extend grain_batches (Item 10: Storage Duration & Exposure Tracking)
ALTER TABLE grain_batches ADD COLUMN IF NOT EXISTS batch_start_date VARCHAR(40);
ALTER TABLE grain_batches ADD COLUMN IF NOT EXISTS initial_moisture DOUBLE PRECISION DEFAULT 12.8;
ALTER TABLE grain_batches ADD COLUMN IF NOT EXISTS quantity DOUBLE PRECISION;
ALTER TABLE grain_batches ADD COLUMN IF NOT EXISTS status VARCHAR(32) NOT NULL DEFAULT 'ACTIVE';
ALTER TABLE grain_batches ADD COLUMN IF NOT EXISTS safe_temp_limit_c DOUBLE PRECISION DEFAULT 30.0;
ALTER TABLE grain_batches ADD COLUMN IF NOT EXISTS safe_moisture_limit_pct DOUBLE PRECISION DEFAULT 14.0;
ALTER TABLE grain_batches ADD COLUMN IF NOT EXISTS safe_rh_limit_pct DOUBLE PRECISION DEFAULT 70.0;
ALTER TABLE grain_batches ADD COLUMN IF NOT EXISTS cum_degree_hours_above_safe DOUBLE PRECISION NOT NULL DEFAULT 0.0;
ALTER TABLE grain_batches ADD COLUMN IF NOT EXISTS cum_hours_above_safe_moisture DOUBLE PRECISION NOT NULL DEFAULT 0.0;
ALTER TABLE grain_batches ADD COLUMN IF NOT EXISTS cum_hours_above_safe_rh DOUBLE PRECISION NOT NULL DEFAULT 0.0;
ALTER TABLE grain_batches ADD COLUMN IF NOT EXISTS cum_hours_condensation_risk DOUBLE PRECISION NOT NULL DEFAULT 0.0;
ALTER TABLE grain_batches ADD COLUMN IF NOT EXISTS cum_hours_gas_risk DOUBLE PRECISION NOT NULL DEFAULT 0.0;

-- 2. Extend sensor_readings (Items 1, 3, 4, 14: Moisture, MQ135, Health & Quarantine)
ALTER TABLE sensor_readings ADD COLUMN IF NOT EXISTS received_at VARCHAR(40);
ALTER TABLE sensor_readings ADD COLUMN IF NOT EXISTS moisture_mid DOUBLE PRECISION;
ALTER TABLE sensor_readings ADD COLUMN IF NOT EXISTS moisture_lower DOUBLE PRECISION;
ALTER TABLE sensor_readings ADD COLUMN IF NOT EXISTS mq135_raw INTEGER;
ALTER TABLE sensor_readings ADD COLUMN IF NOT EXISTS mq135_ppm DOUBLE PRECISION;
ALTER TABLE sensor_readings ADD COLUMN IF NOT EXISTS sensor_health TEXT;
ALTER TABLE sensor_readings ADD COLUMN IF NOT EXISTS is_quarantined BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE sensor_readings ADD COLUMN IF NOT EXISTS quarantine_reason VARCHAR(64);
ALTER TABLE sensor_readings ADD COLUMN IF NOT EXISTS calibrated_temp_c DOUBLE PRECISION;
CREATE INDEX IF NOT EXISTS ix_sensor_readings_received_at ON sensor_readings (received_at);
CREATE INDEX IF NOT EXISTS ix_grain_batches_qr_code_payload ON grain_batches (qr_code_payload);

-- 3. Extend risk_alerts (Item 11: Explainable Alerts)
ALTER TABLE risk_alerts ADD COLUMN IF NOT EXISTS reason_code VARCHAR(64);
ALTER TABLE risk_alerts ADD COLUMN IF NOT EXISTS explanation_en TEXT;
ALTER TABLE risk_alerts ADD COLUMN IF NOT EXISTS explanation_te TEXT;
ALTER TABLE risk_alerts ADD COLUMN IF NOT EXISTS evidence_json TEXT;
ALTER TABLE risk_alerts ADD COLUMN IF NOT EXISTS recommended_action_en TEXT;
ALTER TABLE risk_alerts ADD COLUMN IF NOT EXISTS recommended_action_te TEXT;

-- 4. Sensor Registry, Calibration & Reliability Table (Items 1, 14)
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

-- 5. Stateful EWMA / CUSUM Persistence Table (Item 6)
CREATE TABLE IF NOT EXISTS analytics_states (
    state_key VARCHAR(128) PRIMARY KEY,
    batch_id VARCHAR(64) NOT NULL,
    zone_id VARCHAR(64) NOT NULL,
    metric_name VARCHAR(32) NOT NULL,
    state_json TEXT NOT NULL,
    updated_at VARCHAR(40) NOT NULL
);

-- 6. Append-Only Immutable Batch Traceability & Event Ledger (Item 13)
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

-- Enforce immutability on event_logs in PostgreSQL / Supabase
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

-- 6b. Manual Lab / Meter Moisture Samples (strictly separate from EMC proxy)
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

-- 7. Normalized Compatibility Views matching audit nomenclature without renaming existing tables
CREATE OR REPLACE VIEW zones AS SELECT * FROM storage_zones;
CREATE OR REPLACE VIEW batches AS SELECT * FROM grain_batches;
CREATE OR REPLACE VIEW alerts AS SELECT * FROM risk_alerts;
CREATE OR REPLACE VIEW inspections AS SELECT * FROM inspection_logs;
