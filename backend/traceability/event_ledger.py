"""Item 13: Immutable Append-Only Batch Traceability & Event Ledger (`event_logs`).

Provides:
- SQLite + PostgreSQL immutability triggers (`BEFORE UPDATE` / `BEFORE DELETE` raise abort)
- Bilingual (English + UTF-8 Telugu) event append helpers for:
  `BATCH_INTAKE`, `CALIBRATION`, `ALERT_RAISED`, `ALERT_ACK`, `INSPECTION`, `CORRECTIVE_ACTION`, `SENSOR_QUARANTINE`
- Chronological timeline query + JSON and UTF-8 CSV export helpers
"""

from __future__ import annotations

import csv
import io
import json
import logging
from typing import Any

from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.models import EventLogRecord, GrainBatch, RiskAlert, StorageZone
from backend.security import sanitize_csv_cell

logger = logging.getLogger("smart_storage.event_ledger")


def install_immutability_guards_and_views(target_engine: Engine) -> None:
    """Install append-only immutability triggers on `event_logs` and normalized compatibility views."""
    dialect = target_engine.dialect.name
    with target_engine.begin() as conn:
        if dialect == "sqlite":
            conn.execute(
                text(
                    """
                    CREATE TRIGGER IF NOT EXISTS trg_event_logs_no_update
                    BEFORE UPDATE ON event_logs
                    BEGIN
                        SELECT RAISE(ABORT, 'event_logs is strictly append-only and immutable');
                    END;
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE TRIGGER IF NOT EXISTS trg_event_logs_no_delete
                    BEFORE DELETE ON event_logs
                    BEGIN
                        SELECT RAISE(ABORT, 'event_logs is strictly append-only and immutable');
                    END;
                    """
                )
            )
            conn.execute(
                text(
                    """
                    CREATE UNIQUE INDEX IF NOT EXISTS uq_event_logs_alert_type
                    ON event_logs (alert_id, event_type)
                    WHERE alert_id IS NOT NULL AND event_type IN ('ALERT_RAISED', 'SENSOR_QUARANTINE');
                    """
                )
            )
            for view_name, src_table in (
                ("zones", "storage_zones"),
                ("batches", "grain_batches"),
                ("alerts", "risk_alerts"),
                ("inspections", "inspection_logs"),
            ):
                conn.execute(text(f"CREATE VIEW IF NOT EXISTS {view_name} AS SELECT * FROM {src_table};"))
        elif dialect == "postgresql":
            try:
                with conn.begin_nested():
                    conn.execute(
                        text(
                            """
                            CREATE UNIQUE INDEX IF NOT EXISTS uq_event_logs_alert_type
                            ON event_logs (alert_id, event_type)
                            WHERE alert_id IS NOT NULL AND event_type IN ('ALERT_RAISED', 'SENSOR_QUARANTINE');
                            """
                        )
                    )
                    conn.execute(
                        text(
                            """
                            CREATE OR REPLACE FUNCTION prevent_event_logs_mutation()
                            RETURNS TRIGGER AS $$
                            BEGIN
                                RAISE EXCEPTION 'event_logs is strictly append-only and immutable';
                            END;
                            $$ LANGUAGE plpgsql;
                            """
                        )
                    )
                    conn.execute(text("DROP TRIGGER IF EXISTS trg_immutable_event_logs ON event_logs;"))
                    conn.execute(
                        text(
                            """
                            CREATE TRIGGER trg_immutable_event_logs
                            BEFORE UPDATE OR DELETE ON event_logs
                            FOR EACH ROW EXECUTE FUNCTION prevent_event_logs_mutation();
                            """
                        )
                    )
                    for view_name, src_table in (
                        ("zones", "storage_zones"),
                        ("batches", "grain_batches"),
                        ("alerts", "risk_alerts"),
                        ("inspections", "inspection_logs"),
                    ):
                        conn.execute(text(f"CREATE OR REPLACE VIEW {view_name} AS SELECT * FROM {src_table};"))
            except Exception as exc:
                logger.warning("Could not install PostgreSQL event_logs immutability trigger/views: %s", exc)


def append_event_log(
    db: Session,
    *,
    batch_id: str,
    event_type: str,
    summary_en: str,
    summary_te: str,
    created_at: str,
    warehouse_id: str = "TS-DEMO-01",
    zone_id: str | None = None,
    sensor_id: str | None = None,
    alert_id: int | None = None,
    inspection_id: int | None = None,
    actor: str = "SYSTEM",
    payload: dict[str, Any] | None = None,
) -> EventLogRecord:
    """Stage an immutable `EventLogRecord` on `db` (caller commits or flushes in batch)."""
    rec = EventLogRecord(
        batch_id=batch_id,
        warehouse_id=warehouse_id,
        zone_id=zone_id,
        sensor_id=sensor_id,
        alert_id=alert_id,
        inspection_id=inspection_id,
        event_type=event_type,
        actor=actor,
        summary_en=summary_en,
        summary_te=summary_te,
        payload_json=json.dumps(payload or {}, ensure_ascii=False, allow_nan=False, sort_keys=True),
        created_at=created_at,
    )
    db.add(rec)
    return rec


def sync_missing_alert_events(db: Session, batch_id: str) -> None:
    """Idempotently materialize any persisted `RiskAlert` rows into append-only `event_logs`
    outside the hot ESP32 ingestion transaction so ingestion stays <=5 SQL statements (<150 ms).
    """
    logged_alert_ids = set(
        db.execute(
            select(EventLogRecord.alert_id).where(
                EventLogRecord.batch_id == batch_id,
                EventLogRecord.alert_id.is_not(None),
                EventLogRecord.event_type.in_(("ALERT_RAISED", "SENSOR_QUARANTINE")),
            )
        )
        .scalars()
        .all()
    )
    unlogged_alerts = (
        db.execute(
            select(RiskAlert)
            .where(RiskAlert.batch_id == batch_id)
            .order_by(RiskAlert.alert_id.asc())
        )
        .scalars()
        .all()
    )
    batch_row = db.get(GrainBatch, batch_id)
    zone_row = db.get(StorageZone, batch_row.zone_id) if batch_row is not None else None
    real_wh_id = zone_row.warehouse_id if zone_row is not None else "TS-DEMO-01"

    added = False
    for al in unlogged_alerts:
        if al.alert_id in logged_alert_ids:
            continue
        try:
            parsed = json.loads(al.explanation_json)
        except Exception:
            parsed = {}
        is_fault = al.risk_level == "DATA_UNAVAILABLE" or al.data_status != "VALID"
        ev_type = "SENSOR_QUARANTINE" if is_fault else "ALERT_RAISED"
        sum_en = str(al.explanation_en or parsed.get("alert_english") or f"Alert #{al.alert_id} raised ({al.risk_level}).")
        sum_te = str(al.explanation_te or parsed.get("alert_telugu") or f"హెచ్చరిక #{al.alert_id} ({al.risk_level}).")
        try:
            with db.begin_nested():
                db.add(
                    EventLogRecord(
                        batch_id=al.batch_id,
                        warehouse_id=real_wh_id,
                        zone_id=al.zone_id,
                        alert_id=al.alert_id,
                        event_type=ev_type,
                        actor="GUARDIAN_ENGINE",
                        summary_en=sum_en,
                        summary_te=sum_te,
                        payload_json=json.dumps(
                            {
                                "risk_level": al.risk_level,
                                "physics_score": al.physics_score,
                                "reason_code": al.reason_code,
                            },
                            ensure_ascii=False,
                            allow_nan=False,
                            sort_keys=True,
                        ),
                        created_at=al.timestamp,
                    )
                )
                db.flush()
            added = True
        except IntegrityError:
            continue
    if added:
        db.commit()


def query_batch_timeline(
    db: Session,
    batch_id: str,
    *,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Fetch chronological audit trail events for `batch_id` (newest first)."""
    sync_missing_alert_events(db, batch_id)
    rows = (
        db.execute(
            select(EventLogRecord)
            .where(EventLogRecord.batch_id == batch_id)
            .order_by(EventLogRecord.created_at.desc(), EventLogRecord.event_id.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
    events: list[dict[str, Any]] = []
    for r in rows:
        try:
            parsed_payload = json.loads(r.payload_json)
        except Exception:
            parsed_payload = {}
        events.append(
            {
                "event_id": r.event_id,
                "batch_id": r.batch_id,
                "warehouse_id": r.warehouse_id,
                "zone_id": r.zone_id,
                "sensor_id": r.sensor_id,
                "alert_id": r.alert_id,
                "inspection_id": r.inspection_id,
                "event_type": r.event_type,
                "actor": r.actor,
                "summary_en": r.summary_en,
                "summary_te": r.summary_te,
                "payload": parsed_payload,
                "created_at": r.created_at,
            }
        )
    return events


def format_timeline_as_csv(events: list[dict[str, Any]]) -> str:
    """Serialize batch traceability events into a clean UTF-8 CSV document."""
    buf = io.StringIO()
    fieldnames = [
        "event_id",
        "created_at",
        "batch_id",
        "warehouse_id",
        "zone_id",
        "sensor_id",
        "event_type",
        "actor",
        "alert_id",
        "inspection_id",
        "summary_en",
        "summary_te",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames)
    writer.writeheader()
    for ev in events:
        writer.writerow(
            {
                k: sanitize_csv_cell(ev.get(k)) if ev.get(k) is not None else ""
                for k in fieldnames
            }
        )
    return buf.getvalue()
