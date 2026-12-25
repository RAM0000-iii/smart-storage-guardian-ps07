"""SQLAlchemy 2.0 Database Engine, Supabase Pooler Config & SQLite WAL Fallback.

Loads `backend/.env` via `python-dotenv`, normalizes PostgreSQL URIs to `postgresql+psycopg://`,
configures Supabase Session pooler (`:5432`, pooled + `sslmode=require`) or Transaction pooler
(`:6543`, `NullPool`), and cleanly falls back to local SQLite WAL (`backend/smart_storage.db`)
when `ALLOW_SQLITE_FALLBACK=true` and Supabase is unreachable.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Generator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine, event, inspect, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool, StaticPool

from backend.security import redact_secrets

logger = logging.getLogger("smart_storage.database")

BACKEND_DIR = Path(__file__).resolve().parent
REPO_ROOT = BACKEND_DIR.parent
ENV_FILE = BACKEND_DIR / ".env"
DEFAULT_SQLITE_URL = "sqlite:///./backend/smart_storage.db"

# Load backend/.env (utf-8-sig handles Windows Notepad UTF-8 BOM cleanly) without overriding explicit env vars.
if ENV_FILE.exists():
    load_dotenv(dotenv_path=ENV_FILE, encoding="utf-8-sig", override=False)


@dataclass(slots=True)
class DatabaseRuntime:
    """Active database engine + truthful connection mode metadata."""

    engine: Engine
    session_factory: sessionmaker[Session]
    db_mode: str  # "supabase_postgres" | "sqlite_local"
    db_fallback_reason: str | None
    resolved_url: str


def _is_truthy(value: str | None, *, default: bool = True) -> bool:
    if value is None:
        return default
    return value.strip().lower() not in {"0", "false", "no", "off", ""}


def _redact_url_secrets(message: str) -> str:
    """Remove any embedded URL credentials or DSN secret parameters from diagnostic strings."""
    return redact_secrets(message)


def resolve_sqlite_url() -> str:
    """Resolve canonical local SQLite WAL URL regardless of working directory."""
    if (Path.cwd() / "backend").is_dir():
        return DEFAULT_SQLITE_URL
    db_file = (BACKEND_DIR / "smart_storage.db").resolve()
    return f"sqlite:///{db_file.as_posix()}"


def normalize_database_url(raw_url: str) -> str:
    """Normalize PostgreSQL URLs to `postgresql+psycopg://` and enforce `sslmode=require`."""
    url = raw_url.strip()
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url.removeprefix("postgres://")
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url.removeprefix("postgresql://")

    if url.startswith("postgresql+psycopg://"):
        parts = urlsplit(url)
        query_items = dict(parse_qsl(parts.query, keep_blank_values=True))
        if "sslmode" not in query_items:
            query_items["sslmode"] = "require"
        new_query = urlencode(query_items)
        url = urlunsplit((parts.scheme, parts.netloc, parts.path, new_query, parts.fragment))

    return url


def resolve_database_url(database_url: str | None = None) -> str:
    """Return normalized database URL from explicit argument, env var, or SQLite default."""
    raw = database_url if database_url is not None else os.getenv("DATABASE_URL")
    if raw and raw.strip():
        return normalize_database_url(raw)
    return resolve_sqlite_url()


def _ensure_sqlite_parent_dir(url: str) -> None:
    if not url.startswith("sqlite:///") or ":memory:" in url:
        return
    raw_path = url.removeprefix("sqlite:///").split("?", 1)[0]
    if not raw_path:
        return
    db_path = Path(raw_path)
    if not db_path.is_absolute():
        db_path = Path.cwd() / db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)


def _attach_sqlite_wal_pragmas(target_engine: Engine) -> None:
    @event.listens_for(target_engine, "connect")
    def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA busy_timeout=5000;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
        finally:
            cursor.close()


def _build_sqlite_engine(sqlite_url: str) -> Engine:
    _ensure_sqlite_parent_dir(sqlite_url)
    kwargs: dict[str, Any] = {
        "connect_args": {"check_same_thread": False, "timeout": 5.0},
        "future": True,
    }
    if ":memory:" in sqlite_url:
        # Ensure all worker threads (run_in_threadpool / sync routes) share one in-memory SQLite DB.
        kwargs["poolclass"] = StaticPool
    sqlite_engine = create_engine(sqlite_url, **kwargs)
    _attach_sqlite_wal_pragmas(sqlite_engine)
    return sqlite_engine


def _build_postgres_engine(pg_url: str) -> Engine:
    parts = urlsplit(pg_url)
    query_items = dict(parse_qsl(parts.query, keep_blank_values=True))
    sslmode = query_items.get("sslmode", "require")
    is_tx_pooler = parts.port == 6543

    connect_args: dict[str, Any] = {
        "sslmode": sslmode,
        "connect_timeout": 5,
        # Disable server-side prepared statements so warm connection pools work safely
        # on BOTH Supabase Transaction pooler (:6543) and Session pooler (:5432).
        "prepare_threshold": None,
        "keepalives": 1,
        "keepalives_idle": 30,
        "keepalives_interval": 10,
        "keepalives_count": 3,
    }

    if is_tx_pooler:
        return create_engine(
            pg_url,
            connect_args=connect_args,
            future=True,
            poolclass=NullPool,
        )

    return create_engine(
        pg_url,
        connect_args=connect_args,
        future=True,
        pool_pre_ping=True,
        pool_recycle=240,
        pool_size=5,
        max_overflow=5,
    )


def create_session_factory(target_engine: Engine) -> sessionmaker[Session]:
    """Create a SQLAlchemy 2.0 sessionmaker bound to `target_engine`."""
    return sessionmaker(
        bind=target_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )


def create_db_runtime(
    database_url: str | None = None,
    *,
    allow_sqlite_fallback: bool | None = None,
) -> DatabaseRuntime:
    """Initialize SQLAlchemy engine with Supabase connectivity probe and SQLite WAL fallback."""
    explicit_url = database_url is not None
    fallback_allowed = (
        allow_sqlite_fallback
        if allow_sqlite_fallback is not None
        else _is_truthy(os.getenv("ALLOW_SQLITE_FALLBACK"), default=True)
    )

    raw_env_url = os.getenv("DATABASE_URL")
    resolved_url = resolve_database_url(database_url)

    if resolved_url.startswith("sqlite"):
        sqlite_engine = _build_sqlite_engine(resolved_url)
        reason = None if explicit_url else (
            None if (raw_env_url and raw_env_url.strip().startswith("sqlite"))
            else "DATABASE_URL not configured; using local SQLite WAL."
        )
        return DatabaseRuntime(
            engine=sqlite_engine,
            session_factory=create_session_factory(sqlite_engine),
            db_mode="sqlite_local",
            db_fallback_reason=reason,
            resolved_url=resolved_url,
        )

    # PostgreSQL / Supabase path
    pg_engine: Engine | None = None
    try:
        pg_engine = _build_postgres_engine(resolved_url)
        with pg_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return DatabaseRuntime(
            engine=pg_engine,
            session_factory=create_session_factory(pg_engine),
            db_mode="supabase_postgres",
            db_fallback_reason=None,
            resolved_url=resolved_url,
        )
    except Exception as exc:
        if pg_engine is not None:
            pg_engine.dispose()
        clean_reason = _redact_url_secrets(f"{type(exc).__name__}: {exc}")
        if not fallback_allowed:
            raise
        logger.warning("Supabase PostgreSQL unavailable (%s); falling back to SQLite WAL.", clean_reason)
        sqlite_url = resolve_sqlite_url()
        sqlite_engine = _build_sqlite_engine(sqlite_url)
        return DatabaseRuntime(
            engine=sqlite_engine,
            session_factory=create_session_factory(sqlite_engine),
            db_mode="sqlite_local",
            db_fallback_reason="Supabase unreachable; fell back to SQLite WAL.",
            resolved_url=sqlite_url,
        )


def create_db_engine(database_url: str | None = None) -> Engine:
    """Backward-compatible helper returning only the initialized SQLAlchemy Engine."""
    return create_db_runtime(database_url).engine


def ensure_schema_columns(target_engine: Engine) -> None:
    """Safely add additive columns if an existing SQLite or Postgres database predates this schema."""
    num_type = "DOUBLE PRECISION" if target_engine.dialect.name == "postgresql" else "FLOAT"
    bool_false = "BOOLEAN NOT NULL DEFAULT FALSE" if target_engine.dialect.name == "postgresql" else "BOOLEAN NOT NULL DEFAULT 0"
    additive_columns: dict[str, list[tuple[str, str]]] = {
        "storage_zones": [
            ("label", "VARCHAR(120)"),
        ],
        "grain_batches": [
            ("batch_label", "VARCHAR(160)"),
            ("qr_code_payload", "VARCHAR(160)"),
            ("batch_start_date", "VARCHAR(40)"),
            ("initial_moisture", f"{num_type} DEFAULT 12.8"),
            ("quantity", num_type),
            ("status", "VARCHAR(32) NOT NULL DEFAULT 'ACTIVE'"),
            ("safe_temp_limit_c", f"{num_type} DEFAULT 30.0"),
            ("safe_moisture_limit_pct", f"{num_type} DEFAULT 14.0"),
            ("safe_rh_limit_pct", f"{num_type} DEFAULT 70.0"),
            ("cum_degree_hours_above_safe", f"{num_type} NOT NULL DEFAULT 0.0"),
            ("cum_hours_above_safe_moisture", f"{num_type} NOT NULL DEFAULT 0.0"),
            ("cum_hours_above_safe_rh", f"{num_type} NOT NULL DEFAULT 0.0"),
            ("cum_hours_condensation_risk", f"{num_type} NOT NULL DEFAULT 0.0"),
            ("cum_hours_gas_risk", f"{num_type} NOT NULL DEFAULT 0.0"),
        ],
        "sensor_readings": [
            ("grain_probe_temp_c", num_type),
            ("received_at", "VARCHAR(40)"),
            ("moisture_mid", num_type),
            ("moisture_lower", num_type),
            ("mq135_raw", "INTEGER"),
            ("mq135_ppm", num_type),
            ("sensor_health", "TEXT"),
            ("is_quarantined", bool_false),
            ("quarantine_reason", "VARCHAR(64)"),
            ("calibrated_temp_c", num_type),
        ],
        "risk_alerts": [
            ("forecast_temp_6h", num_type),
            ("forecast_rh_6h", num_type),
            ("reason_code", "VARCHAR(64)"),
            ("explanation_en", "TEXT"),
            ("explanation_te", "TEXT"),
            ("evidence_json", "TEXT"),
            ("recommended_action_en", "TEXT"),
            ("recommended_action_te", "TEXT"),
        ],
        "inspection_logs": [
            ("photo_data_url", "TEXT"),
        ],
    }

    insp = inspect(target_engine)
    existing_tables = set(insp.get_table_names())
    with target_engine.begin() as conn:
        for table_name, cols in additive_columns.items():
            if table_name not in existing_tables:
                continue
            existing_cols = {c["name"] for c in insp.get_columns(table_name)}
            for col_name, col_type in cols:
                if col_name not in existing_cols:
                    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type}"))


default_runtime: DatabaseRuntime = create_db_runtime()
engine: Engine = default_runtime.engine
SessionLocal: sessionmaker[Session] = default_runtime.session_factory
db_mode: str = default_runtime.db_mode
db_fallback_reason: str | None = default_runtime.db_fallback_reason


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a database session with guaranteed cleanup."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
