# Smart Storage Guardian — Backend Module

**AICUXORA 2027 — Agriculture Track PS-07:** Spoilage, Moisture and Mycotoxin-Risk Early Warning.

> **Scientific Honesty:** Environmental spoilage-risk early warning only — does not directly detect mycotoxins or replace lab testing.

---

## Architecture Highlights

- **Database Layer (`backend/database.py`, `backend/models.py`, `backend/supabase_schema.sql`):**
  - Loads `backend/.env` via `python-dotenv`, normalizes `postgres://`/`postgresql://` to `postgresql+psycopg://`, respects URL `sslmode` (defaults to `sslmode=require`), uses pooled connections (`pool_size=5, max_overflow=5, pool_pre_ping=True`) for Supabase Session pooler (`:5432`) and `NullPool` for Transaction pooler (`:6543`).
  - Automatic graceful fallback to local SQLite WAL (`backend/smart_storage.db`) when `ALLOW_SQLITE_FALLBACK=true` and Supabase is unreachable, truthfully reported via `db_mode` (`"supabase_postgres"` vs `"sqlite_local"`) and redacted `db_fallback_reason` in `GET /api/health`.
  - **10 tables:** `warehouses`, `storage_zones`, `grain_batches`, `sensor_readings` (`uq_sensor_seq` on `(sensor_id, seq_id)`), `risk_alerts`, `inspection_logs`, `event_logs`, `moisture_samples`, `sensor_calibrations`, and `spc_states` (see `backend/supabase_schema.sql`).
- **Security Layer (`backend/security.py`):**
  - Fail-closed production mode (`GUARDIAN_ENV=production` requires `DEVICE_API_KEY`, `ADMIN_API_KEY`, explicit `CORS_ALLOWED_ORIGINS`, disables unauthenticated demo routes). Local demo mode allows unauthenticated loopback-only (`127.0.0.1`/`::1`) access when `ENABLE_DEMO_ENDPOINTS=true` and `ALLOW_UNAUTH_LOCAL_DEMO=true` with no proxy forwarding headers.
  - Constant-time key checks (`hmac.compare_digest`), strict WebSocket origin + token checks, connection caps, CSV formula sanitization, and secret redaction.
- **Self-Contained 8-Stage Hybrid Risk & Decision Engine (`backend/risk_engine.py`):**
  0. Pre-Scoring Sensor Fault Guard (`offline`, `null`, implausible bounds, `|dT|>8°C`/`|dRH|>25%` jumps, stuck/frozen ≥5 readings → `DATA_UNAVAILABLE`, never `LOW`/`SAFE`).
  1. Magnus-Tetens dew point & condensation margin (`T - T_dew`), ASABE Modified Henderson `estimated_emc_pct` (`paddy`/`wheat`), and `water_activity_proxy`.
  2. Gust-resistant smoothing, slopes, cross-zone `delta_T` (>3.5°C hot spot), and `grain_probe_temp_c` delta.
  3. Weighted Risk Score (0–100) + Cumulative Spoilage Index (CSI).
  4. Linear Regression 6-hour forecast (`forecast_temp_6h`, `forecast_rh_6h`).
  5. Random Forest 12-hour classifier (`backend/artifacts/forest.json`, portable JSON CART ensemble exported from chronological 70%/30% split with 12h purged gap) + Physics-vs-ML `disagreement_flag`.
  6. Explainable Bilingual Decision Tree (`top_contributors`, English + UTF-8 Telugu `alert_telugu`, `hardware_twin` LEDs/buzzer, honest `disclaimer`).
  7. Fixed-Threshold comparison (`T > 35.0°C` or `RH > 75.0%`) for Live Alarm Race proof.

---

## REST & WebSocket Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/health` | Truthful `db_mode`, `db_fallback_reason`, table count, RF model & WS status |
| `POST` | `/api/readings` | Single object (`201`, duplicate `409`) or JSON array (`200`, skips duplicates) |
| `POST` | `/api/device/readings` | ESP32 alias with optional `DEVICE_API_KEY` (`X-Device-API-Key`) check |
| `GET` | `/api/dashboard/overview` | Live 3-zone silo state, `hardware_twin`, and 5 simulated TGSWC regional hubs |
| `GET` | `/api/batches/{batch_id}` | QR batch lookup (`PADDY-2026-01` or `SSG:TS-DEMO-01:PADDY-2026-01`) |
| `GET` | `/api/batches/{batch_id}/history` | Chronological time-series & per-zone history (`?limit=200`) |
| `GET` | `/api/alerts` | Filterable hydrated alerts (`?status=ALL&limit=50`) with Telugu guidance |
| `POST` / `GET` | `/api/inspections` | Operator inspection logs with optional `photo_data_url` (≤ 2 MB, strict base64) & alert linking |
| `POST` | `/api/inspections/mark-inspected` | Marks zone/alert inspected (validates batch & alert ownership; operator auth) |
| `GET` | `/api/inspections/priority-queue` | Ranked inspection triage queue |
| `GET` | `/api/batches/{batch_id}/traceability` | Exposure & event-ledger timeline (`?format=json\|csv`, formula-escaped CSV) |
| `GET` / `POST` | `/api/fleet`, `/api/fleet/demo` | Multi-warehouse feeds & gated demo publisher |
| `GET` / `POST` | `/api/station`, `/api/samples`, `/api/trace` | Station status, moisture lab samples & bounded trace log |
| `GET` | `/api/plan` | 24-hour What-If drying/aeration planner with outdoor weather proxy |
| `GET` / `POST` | `/api/sensors/calibration` | Sensor calibration offsets (operator auth on POST) |
| `POST` | `/api/simulate/scenario` | Non-blocking `asyncio` runner (`normal`, `humidity_creep`, `hotspot_mid`, `transient_spikes`, `sensor_disconnect`, `sensor_stuck`, `sensor_implausible`, `wifi_outage_sync`, `stop`) |
| `GET` | `/api/benchmarks` | Measured metrics from `backend/reports/benchmark_metrics.json` |
| `WS` | `/ws/live` | Real-time broadcast of readings, risk, `hardware_twin`, alerts, and race updates (origin + token checked in prod) |

---

## PowerShell Quickstart (Windows)

```powershell
# 1. Activate workspace venv and install dependencies
.\.venv\Scripts\Activate.ps1
pip install -r backend\requirements.txt

# 2. Train Random Forest model & generate quantitative benchmark report
python -m backend.train_and_benchmark

# 3. Run automated verification test suite
pytest -v backend\tests\

# 4. Launch FastAPI backend on loopback (pass --host 0.0.0.0 only with API keys configured)
uvicorn backend.main:app --host 127.0.0.1 --port 8000

# 5. Optional: stream simulated ESP32 hardware frames
python -m backend.test_esp32_sender --scenario humidity_creep --steps 12 --interval 0.5
```
