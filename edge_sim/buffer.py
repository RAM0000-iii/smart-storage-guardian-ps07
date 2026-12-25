"""Crash-safe, Windows-safe SQLite FIFO Ring Buffer + Persistent Sequence State.

Guarantees:
1. Per-sensor monotonic `seq_id` persisted on disk (never resets to 1 on restart).
2. Bounded FIFO ring queue (default 5,000 rows >= 24h+ telemetry).
3. Atomic ACK-before-delete: deletes a queued reading ONLY when backend returns
   HTTP 200, 201, or 409 (duplicate). Retains all un-ACKed rows on timeout or 5xx.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from edge_sim.schema import SensorReading, utc_now_iso

ACK_HTTP_STATUS_CODES: frozenset[int] = frozenset({200, 201, 409})
DEFAULT_DB_PATH: Path = Path(__file__).resolve().parent / "offline_buffer.db"
DEFAULT_MAX_ROWS: int = 5000


@dataclass(frozen=True)
class QueuedRecord:
    """Single SQLite FIFO row deserialized back into a validated SensorReading."""

    row_id: int
    reading: SensorReading
    created_at: str


@dataclass(frozen=True)
class FlushResult:
    """Summary of an offline queue catch-up sync attempt."""

    attempted: int
    acked_2xx: int
    acked_409_duplicate: int
    remaining: int
    halted_reason: str | None = None


def _safe_rollback(conn: sqlite3.Connection) -> None:
    if conn.in_transaction:
        conn.execute("ROLLBACK;")


class OfflineRingBuffer:
    """SQLite-backed persistent sequence store and bounded FIFO telemetry queue."""

    def __init__(
        self,
        db_path: Path | str = DEFAULT_DB_PATH,
        *,
        max_rows: int = DEFAULT_MAX_ROWS,
    ) -> None:
        if max_rows < 1:
            raise ValueError("max_rows must be >= 1.")
        self.db_path = Path(db_path)
        self.max_rows = max_rows
        self.evicted_total = 0

        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn: sqlite3.Connection | None = sqlite3.connect(
            str(self.db_path),
            timeout=10.0,
            isolation_level=None,  # Explicit BEGIN IMMEDIATE / COMMIT transactions
        )
        self._init_db()

    def _require_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("OfflineRingBuffer SQLite connection is already closed.")
        return self._conn

    def _init_db(self) -> None:
        conn = self._require_conn()
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sensor_seq_state (
                sensor_id TEXT PRIMARY KEY,
                last_seq_id INTEGER NOT NULL CHECK (last_seq_id >= 0),
                updated_at TEXT NOT NULL
            );
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS offline_queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sensor_id TEXT NOT NULL,
                seq_id INTEGER NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(sensor_id, seq_id)
            );
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_offline_queue_fifo
            ON offline_queue(id ASC);
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS offline_queue_corrupt (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                original_row_id INTEGER,
                payload_json TEXT NOT NULL,
                error_detail TEXT NOT NULL,
                quarantined_at TEXT NOT NULL
            );
            """
        )

    def close(self) -> None:
        """Explicitly close SQLite connection so Windows releases WAL/SHM file handles."""
        if self._conn is not None:
            try:
                self._conn.close()
            finally:
                self._conn = None

    def __enter__(self) -> OfflineRingBuffer:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def get_last_seq_id(self, sensor_id: str) -> int:
        """Return last persisted seq_id for sensor_id (0 if never seen)."""
        conn = self._require_conn()
        row = conn.execute(
            "SELECT last_seq_id FROM sensor_seq_state WHERE sensor_id = ?;",
            (sensor_id,),
        ).fetchone()
        return int(row[0]) if row is not None else 0

    def next_seq_id(self, sensor_id: str) -> int:
        """Atomically increment and persist monotonic seq_id (>= 1) for sensor_id."""
        conn = self._require_conn()
        now_str = utc_now_iso()
        conn.execute("BEGIN IMMEDIATE;")
        try:
            row = conn.execute(
                "SELECT last_seq_id FROM sensor_seq_state WHERE sensor_id = ?;",
                (sensor_id,),
            ).fetchone()
            next_val = (int(row[0]) + 1) if row is not None else 1
            conn.execute(
                """
                INSERT INTO sensor_seq_state (sensor_id, last_seq_id, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(sensor_id) DO UPDATE SET
                    last_seq_id = excluded.last_seq_id,
                    updated_at = excluded.updated_at;
                """,
                (sensor_id, next_val, now_str),
            )
            conn.execute("COMMIT;")
            return next_val
        except BaseException:
            _safe_rollback(conn)
            raise

    def count(self) -> int:
        """Return number of pending readings currently buffered on disk."""
        conn = self._require_conn()
        row = conn.execute("SELECT COUNT(*) FROM offline_queue;").fetchone()
        return int(row[0]) if row is not None else 0

    def enqueue(self, reading: SensorReading) -> bool:
        """Persist a reading to the FIFO ring buffer with buffered_offline=True.

        Returns True if newly inserted, False if (sensor_id, seq_id) was already queued.
        """
        conn = self._require_conn()
        buffered_reading = reading.model_copy(update={"buffered_offline": True})
        # Re-validate via Pydantic contract before persisting to disk
        validated = SensorReading.model_validate(buffered_reading.model_dump(mode="json"))
        payload_json = validated.model_dump_json()
        now_str = utc_now_iso()

        conn.execute("BEGIN IMMEDIATE;")
        try:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO offline_queue (sensor_id, seq_id, payload_json, created_at)
                VALUES (?, ?, ?, ?);
                """,
                (validated.sensor_id, validated.seq_id, payload_json, now_str),
            )
            inserted = cursor.rowcount > 0

            total_row = conn.execute("SELECT COUNT(*) FROM offline_queue;").fetchone()
            total_count = int(total_row[0]) if total_row is not None else 0
            overflow = total_count - self.max_rows
            if overflow > 0:
                conn.execute(
                    """
                    DELETE FROM offline_queue
                    WHERE id IN (
                        SELECT id FROM offline_queue
                        ORDER BY id ASC
                        LIMIT ?
                    );
                    """,
                    (overflow,),
                )
                self.evicted_total += overflow

            conn.execute("COMMIT;")
            return inserted
        except BaseException:
            _safe_rollback(conn)
            raise

    def peek_fifo(self, limit: int = 250) -> list[QueuedRecord]:
        """Read up to `limit` oldest queued records in strict FIFO order without deleting."""
        if limit < 1:
            return []
        conn = self._require_conn()
        records: list[QueuedRecord] = []
        while len(records) < limit:
            remaining = limit - len(records)
            rows = conn.execute(
                """
                SELECT id, payload_json, created_at
                FROM offline_queue
                ORDER BY id ASC
                LIMIT ?;
                """,
                (remaining,),
            ).fetchall()
            if not rows:
                break

            quarantined_any = False
            for row_id, payload_json, created_at in rows:
                try:
                    parsed = SensorReading.model_validate_json(payload_json)
                except Exception as exc:
                    conn.execute("BEGIN IMMEDIATE;")
                    try:
                        conn.execute(
                            """
                            INSERT INTO offline_queue_corrupt (original_row_id, payload_json, error_detail, quarantined_at)
                            VALUES (?, ?, ?, ?);
                            """,
                            (int(row_id), str(payload_json), f"{type(exc).__name__}: {exc}", utc_now_iso()),
                        )
                        conn.execute("DELETE FROM offline_queue WHERE id = ?;", (int(row_id),))
                        conn.execute("COMMIT;")
                    except BaseException:
                        _safe_rollback(conn)
                        raise
                    quarantined_any = True
                    continue

                if not parsed.buffered_offline:
                    parsed = parsed.model_copy(update={"buffered_offline": True})
                records.append(
                    QueuedRecord(
                        row_id=int(row_id),
                        reading=parsed,
                        created_at=str(created_at),
                    )
                )
            if not quarantined_any:
                break
        return records

    def ack_if_accepted(self, row_id: int, http_status: int) -> bool:
        """Delete queued row ONLY if http_status is in {200, 201, 409}."""
        if http_status not in ACK_HTTP_STATUS_CODES:
            return False
        conn = self._require_conn()
        conn.execute("BEGIN IMMEDIATE;")
        try:
            conn.execute("DELETE FROM offline_queue WHERE id = ?;", (row_id,))
            conn.execute("COMMIT;")
            return True
        except BaseException:
            _safe_rollback(conn)
            raise

    def flush(
        self,
        send_fn: Callable[[SensorReading], int],
        *,
        batch_size: int = 250,
    ) -> FlushResult:
        """Replay queued readings in strict FIFO order using atomic ACK-before-delete.

        `send_fn(reading)` must return an HTTP status code or raise an exception on
        timeout/network failure. Flushing stops immediately at the first non-ACKable
        response or exception so FIFO order and zero data loss are preserved.
        """
        attempted = 0
        acked_2xx = 0
        acked_409 = 0
        halted_reason: str | None = None

        while True:
            batch = self.peek_fifo(limit=batch_size)
            if not batch:
                break

            for record in batch:
                attempted += 1
                try:
                    status = send_fn(record.reading)
                except Exception as exc:
                    halted_reason = f"{type(exc).__name__}: {exc}"
                    return FlushResult(
                        attempted=attempted,
                        acked_2xx=acked_2xx,
                        acked_409_duplicate=acked_409,
                        remaining=self.count(),
                        halted_reason=halted_reason,
                    )

                if not self.ack_if_accepted(record.row_id, status):
                    halted_reason = f"HTTP {status} (not ACKable)"
                    return FlushResult(
                        attempted=attempted,
                        acked_2xx=acked_2xx,
                        acked_409_duplicate=acked_409,
                        remaining=self.count(),
                        halted_reason=halted_reason,
                    )

                if status == 409:
                    acked_409 += 1
                else:
                    acked_2xx += 1

        return FlushResult(
            attempted=attempted,
            acked_2xx=acked_2xx,
            acked_409_duplicate=acked_409,
            remaining=self.count(),
            halted_reason=None,
        )
