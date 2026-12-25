# Smart Storage Guardian | PS-07

**AICUXORA • Agriculture • Round 1 — Early-Warning Environmental Spoilage, Moisture Proxy & Inspection Triage System**

**[Technical Deck (6-Slide PDF)](docs/submission/PS07-Technical.pdf)** · **[2:57 Pitch Script](docs/submission/PS07-Pitch.txt)** · **[Pitch Recorder](docs/submission/PS07-Recorder.html)** · **[Technical Architecture & Reports](backend/README.md)** · **[Benchmark Metrics (`benchmark_metrics.json`)](backend/reports/benchmark_metrics.json)** · **[Run Wokwi Virtual Circuit](https://wokwi.com/projects/484260741858934785)** · **[Standalone 3D HTML Preview](outputs/Guardian-Warehouse.html)** · **[Teammate Setup (`SETUP.txt`)](SETUP.txt)** · **[Live Presentation Runbook (`PRESENTATION.txt`)](PRESENTATION.txt)**

![Smart Storage Guardian 6-Branch Architecture Mind Map](docs/images/project-mindmap.svg)

---

## 1. 30-Second Problem & Solution Overview

**The Problem:** Traditional grain warehouses rely on manual probing or fixed single-point alarms (`T > 35°C` or `RH > 75%`). Fixed thresholds warn late after internal self-heating has already spread, fire nuisance alarms during brief door-opening gusts, and stay dangerously silent when a sensor disconnects or drifts.

**The Solution:** **Smart Storage Guardian** instruments a 3-zone grain warehouse (`ZONE-UPPER`, `ZONE-MID`, `ZONE-LOWER`) with an 8-sensor ESP32 layout (3× SHT31 aisle air Temp/RH nodes, 3× deep-stack DS18B20 grain-core probes, and 2× low-mounted CO₂ respiration gas proxy channels) connected to a single-origin FastAPI + WebSocket + Three.js 3D digital twin:
- **Fault Guard First:** Missing, offline, flatlined, or out-of-bounds readings are quarantined immediately as `DATA_UNAVAILABLE` (amber stripes, zero false spoilage alarms, withheld projections) so broken hardware is never reported as safe grain.
- **Physics + ML + 3D Spatial Triage:** Combines Magnus-Tetens dew-point margin, ASABE Modified Henderson/Chung-Pfost equilibrium moisture content (EMC) proxy, 3D MAD spatial hotspot localization (`hotspotHalo`), EWMA/CUSUM + ARIMA trend forecasting, `IsolationForest` anomaly scoring, and an exact TreeSHAP-explained 12-hour Random Forest classifier.
- **100% English + Telugu (`తెలుగు`) Operator Parity:** Every 3D pin, quick-demo control, 18-second Wokwi sync/pause pill, explainable alert, inspection audit ledger, and 24-hour What-If intervention planner renders bilingually (`EN`, `తెలుగు`, or `Both`).

| 3D Warehouse Cutaway & 8 Physical Sensors | Thermal X-Ray, 3D Hotspot Halo & Insights Drawer |
| :---: | :---: |
| ![3D Warehouse Cutaway View](docs/images/warehouse-cutaway.png) | ![Interior Thermal X-Ray and Insights](docs/images/interior-thermal-insights.png) |

> **Standalone Visual Preview:** Double-click [`outputs/Guardian-Warehouse.html`](outputs/Guardian-Warehouse.html) directly in Chrome or Edge to explore the interactive 3D warehouse offline. *(Note: the standalone HTML file is a visual preview using local mock data and does not run the live FastAPI risk engine.)*

---

## 2. Quick Setup & One-Click Launchers (Python 3.10–3.14)

No `.env` file or cloud account is required—out of the box, the server persists to Supabase PostgreSQL when configured in `backend/.env` and automatically falls back to local SQLite WAL (`backend/smart_storage.db`).

### First-Time Setup (Windows PowerShell)
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\pip.exe install -r requirements.txt
```

### One-Click & CLI Launchers (`127.0.0.1:8000` default, `--lan` for `0.0.0.0`)
```powershell
# 1. Portable One-Click Offline Local SQLite Launcher (opens http://127.0.0.1:8000/):
.\PRESENT-OFFLINE.bat

# 2. Portable One-Click Persistent Launcher (Supabase if configured, else SQLite):
.\PRESENT.bat

# 3. Classic Uvicorn Console Launcher (or clean isolated temporary DB reset / LAN mode):
.\start_demo.bat
.\.venv\Scripts\python.exe -B present.py --offline --fresh-demo
.\.venv\Scripts\python.exe -B present.py --lan   # set DEVICE_API_KEY & ADMIN_API_KEY first
```

### macOS / Linux
```bash
python3 -m venv .venv
./.venv/bin/pip install --upgrade pip
./.venv/bin/pip install -r requirements.txt
./.venv/bin/python -B present.py --offline
```

---

## 3. 60-Second Offline Judge Demo Walkthrough

1. **Instant 3-State Transitions (`Normal -> Hotspot -> Sensor Fault`):**
   - Use the top **Demo** strip (`Normal` · `Hotspot` · `Sensor Fault`):
     - Click **Normal** → all 3 zones settle to **`LOW`** (green LEDs) within 2 frames.
     - Click **Hotspot** → `ZONE-MID` rises to **`HIGH`** (`42.0°C` grain core probe, `34.8°C` air, `76.5%` RH, `1320 ppm` CO₂) within 2 frames and activates the pulsing red 3D **`hotspotHalo`** on the Mid Core Probe (`Explore` or scroll inside + `Thermal X-Ray`).
     - Click **Sensor Fault** → `ZONE-MID` isolates as **`DATA_UNAVAILABLE`** (amber/slate striped stacks, amber fault LED, zero false spoilage alerts). Click **Normal** (or **Stop**) when ready to inspect planning.
2. **Explainable Insights & Exact TreeSHAP:**
   - Click **Insights** (top-left toolbar) → expand **Why this score?** on any zone to inspect exact **TreeSHAP** percentage-point contributions, ASABE EMC %, dew-point margin, `IsolationForest` score, and EWMA/CUSUM/ARIMA trends.
3. **24-Hour What-If Drying / Aeration Simulator:**
   - Inside **Insights → Compare actions · 24 hours**, compare **Drying** vs. **Aeration** vs. **No action** (optionally pulling live Medchal weather or manual outdoor °C/RH) to see 24h projected peak risk, dew-point aeration safety gating, and exposed inventory (`₹`). *(Automatically withheld when any zone is `DATA_UNAVAILABLE`.)*
4. **English + Telugu (`తెలుగు`) Parity & Multi-Warehouse Feeds:**
   - Switch the top-right language selector between **`EN`**, **`తెలుగు`**, and **`Both`**.
   - Inside **Insights → Additional warehouses**, click **Send two demo frames** and **Check feeds** (`/api/fleet`) to inspect independent multi-warehouse batch streams, or visit **Alarm Race & Proof** and **Alerts & Log** for QR traceability and immutable audit export.

---

## 4. Live Wokwi ESP32 Simulation & Verified Sync Proof

![8-Sensor ESP32 Wiring and Telemetry Map](docs/images/esp32-circuit-map.svg)

Open the 8-sensor ESP32 circuit ([`circuit/sketch.ino`](circuit/sketch.ino)) at **[https://wokwi.com/projects/484260741858934785](https://wokwi.com/projects/484260741858934785)** and click **Play**. Choose whichever connection path you prefer:

- **Option A — Manual Serial JSON Paste (Zero Setup):** Copy any complete single-line 3-zone JSON array `[...]` from the Wokwi Serial Monitor into **Insights → Wokwi connection → Import three zones**.
- **Option B — Optional Chrome `Bridge` Extension (Automatic Live Slider Sync):** Load [`tools/wokwi_bridge_extension`](tools/wokwi_bridge_extension) via `chrome://extensions` → **Developer mode** → **Load unpacked**. Keep Wokwi's Serial Monitor visible side-by-side with `http://127.0.0.1:8000/`. While packets arrive, the dashboard displays **`Wokwi synced (N frames)` / `వోక్వి సింక్ అయింది (N ఫ్రేమ్‌లు)`** and automatically switches to **`Wokwi paused (>18s)` / `వోక్వి విరామం (>18 సె.)`** if Wokwi is paused or backgrounded for >18 seconds (while keeping the 120s hardware safety lease intact). *(Remote URLs in the extension require `https://` and reject embedded credentials.)*
- **Option C — `cloudflared` Quick Tunnel / Wokwi Private Gateway:** Expose port `8000` (`cloudflared tunnel --url http://127.0.0.1:8000`), configure `DEVICE_API_KEY`, `ADMIN_API_KEY`, and explicit `CORS_ALLOWED_ORIGINS` (wildcard `*.trycloudflare.com` / `*.onrender.com` CORS is disabled), and point `API_URL` in [`circuit/sketch.ino`](circuit/sketch.ino) or the Chrome Bridge popup to `https://<your-tunnel>.trycloudflare.com/api/readings`.

### Live Wokwi Sync Proof (`backend/tests/test_bridge_http.py` — automated HTTP/WS test harness)

| Wokwi Transition Step | Serial `seq_id` Triplet (`U/M/L`) | `ZONE-MID` Telemetry (`source_mode="wokwi_esp32"`) | HTTP & WS Delivery | Evaluated `ZONE-MID` Risk & 3D Twin State |
| :--- | :--- | :--- | :--- | :--- |
| **1. Baseline Normal** | `600101` · `600102` · `600103` | Air `29.0°C`, RH `62.0%`, Core **`29.5°C`**, CO₂ `462 ppm` (`status="ok"`) | `HTTP 200` (`accepted=3`) + 3 `/ws/live` events | **`LOW`** (`7.67 / 100`, 12h RF `27.95%`, Est. EMC `12.24%`, `led_m=GREEN`, Halo `Off`) |
| **2. Mid Probe Hotspot** | `600104..600109` (2 frames, +4s) | Air `29.0°C`, RH `62.0%`, Core **`42.0°C`**, CO₂ `462 ppm` (`status="ok"`) | `HTTP 200` (`accepted=3`) + 3 `/ws/live` events | **`HIGH`** (`74.94 / 100`, 12h RF `75.42%`, `led_m=RED`, Buzzer `ON`, **3D `hotspotHalo` on Node `4`**, restores to **`LOW`** at `29.5°C`) |
| **3. Fault Isolation & >18s Pause** | `600113` · `600114` · `600115` | `temperature_c=null`, `humidity_pct=null`, `core=null` (`status="offline"`) | `HTTP 200` (`0` false spoilage alerts; replay `duplicates_skipped=3`) | **`DATA_UNAVAILABLE`** (`led_m=AMBER_FAULT`, `ZONE-UPPER`/`LOWER` stay `LOW`; >18s idle shows `Wokwi paused (>18s)`, reconnect recovers to **`LOW`**) |

---

## 5. Field Moisture Validation & Automated Verification Commands

Compare physical moisture-meter or oven-dry grain samples against Smart Storage Guardian's frozen ASABE EMC proxy (`compute_asabe_emc_pct`) using [`field-template.csv`](field-template.csv) and [`field_check.py`](field_check.py):

```powershell
# Evaluate field moisture CSV (prints Markdown summary of MAE, RMSE, Bias, Max Error, n):
.\.venv\Scripts\python.exe field_check.py field-template.csv --out backend/reports/field_validation.json

# Run repeatable Wokwi HTTP + WebSocket bridge test suite:
.\.venv\Scripts\python.exe -m pytest backend/tests/test_bridge_http.py -q

# Run full backend + sync + edge simulator + frontend 3D/Telugu test suites:
.\.venv\Scripts\python.exe -m pytest backend/tests edge_sim/tests
node frontend/test.cjs
```

---

## 6. Benchmark Evidence & Scientific Disclaimers

Reproducible artifacts live in [`backend/reports/benchmark_metrics.json`](backend/reports/benchmark_metrics.json), [`backend/reports/paddy_emc.json`](backend/reports/paddy_emc.json), and [`backend/reports/api_latency.json`](backend/reports/api_latency.json) (re-runnable via `python -m backend.train_and_benchmark` and `python -m backend.check_paddy`):

| Evaluation Dimension | Fixed Threshold (`35°C` / `75% RH`) | Smart Storage Guardian (Physics + RF) |
| :--- | :--- | :--- |
| **Held-Out Scenario Suite F1** (`12,100` valid rows) | `66.86%` (Prec `98.30%`, Rec `50.66%`) | **`94.99%`** (Prec `90.58%`, Rec `99.85%`) |
| **Held-Out False-Positive Rate (FPR)** | `0.11%` (`75.00%` false alarms on door gusts) | **`1.32%`** (**`0.00%`** false alarms on door gusts) |
| **Chronological 30% Test Split F1 / FPR** (purged gap) | `54.27%` F1 / `0.11%` FPR | **`88.89%`** F1 / **`3.74%`** FPR |
| **Early Warning Lead Time** | `0.00 h` baseline | **`+11.17 h`** (humidity creep) to **`+25.08 h`** (mid-zone hotspot) |
| **Sensor Fault Safety Rate** (`428` fault intervals) | `0.0%` (`0 / 428` guarded) | **`100.0%`** (**`428 / 428`** isolated as `DATA_UNAVAILABLE`) |
| **Response Time Under Simulated Faults** (`api_latency.json`, `n = 100`, no network) | — | **`7.56 ms` median / `9.68 ms` p95** HTTP offline-sensor (`0.14 ms` median / `0.34 ms` p95 fault engine, `1.43 ms` max) |
| **Paddy Sorption EMC Proxy Validation** (`n = 40` lab points) | — | **`0.795%` MAE** wet basis (`1.011%` RMSE vs. published Table 5 data) |

*(Note: [`docs/submission/PS07-Technical.pdf`](docs/submission/PS07-Technical.pdf) reports `2.69 ms` median / `4.21 ms` p95 from an earlier local test run; current repo artifacts in [`backend/reports/api_latency.json`](backend/reports/api_latency.json) record `7.56 ms` median / `9.68 ms` p95.)*

### Mandatory Scientific & Operational Disclaimers
- **Synthetic Benchmark Labels:** Classification F1, recall, FPR, and lead-time figures evaluate simulated storage trajectories and synthetic ground-truth risk labels—not multi-season physical warehouse trials.
- **Environmental Proxy Only:** Smart Storage Guardian flags microclimate conditions (heat, humidity, condensation margin, estimated ASABE EMC proxy, and simulated CO₂/MQ-135 gas proxy) associated with grain spoilage risk. **It cannot directly detect mycotoxins, aflatoxins, or insect species.**
- **Field Validation Required:** Physical sensor calibration, multi-point grain spear sampling, calibrated moisture-meter checks (`field_check.py`), and **independent laboratory testing** are strictly required to confirm spoilage or mycotoxin levels before any grain quality or dispatch decision.

---

## 7. Indicative Hardware BOM (₹2,500–₹7,000 Target Budget)

Round 1 uses a **100% browser-simulated ESP32 Wokwi circuit** (`circuit/sketch.ino`) with zero mold culturing or contaminated grain exposure. For a sealed tabletop hardware build, indicative Indian retail estimates for the exact matching components are:

| Component | Qty | Role in PS-07 Node | Est. Cost (INR) |
| :--- | :---: | :--- | ---: |
| **ESP32 DevKit V1** (Wi-Fi/BLE MCU) | 1 | Edge telemetry, CRC-8 I²C reads, local alarm logic | `₹350 – ₹500` |
| **SHT31-D** I²C Air Temp/RH Breakout | 3 | Aisle air Temp/RH (`ZONE-UPPER`, `MID`, `LOWER`) | `₹750 – ₹1,200` |
| **DS18B20** Waterproof Probe + `4.7 kΩ` Pull-Up | 3 | Deep-stack grain-core temperature probes | `₹360 – ₹600` |
| **MQ-135** Gas Proxy Module (ADC1) | 2 | Low-mounted non-specific VOC/respiration proxy (`MID`, `LOWER`) — **requires 5V heater + 10k/20k voltage divider to protect 3.3V ADC1** | `₹240 – ₹400` |
| **Local Rack Alarm** (5mm LED, `220 Ω`, Piezo Buzzer) | 1 set | Audible/visual zone alert & fault indicator | `₹50 – ₹100` |
| **TCA9548A** I²C Multiplexer *(optional single-bus)* | 1 | Alternate wiring for identical `0x44` SHT31 addresses | `₹120 – ₹220` |
| **Sealed Tabletop Container, Breadboard, Wires & 5V USB** | 1 kit | Safe sealed prototype enclosure & power | `₹650 – ₹1,200` |
| **Estimated Total** | — | **Within PS-07 `₹2,500–₹7,000` indicative budget** | **`₹2,520 – ₹4,220`** |

*(Prices are indicative retail estimates for a future physical build; remaining budget headroom to `₹7,000` supports an IP65 enclosure, a calibrated CO₂ module such as MH-Z19B/SCD41, or humidity calibration reference kits. No physical hardware accuracy claim is made in Round 1.)*

See [`THIRD-PARTY.txt`](THIRD-PARTY.txt) for open-source software credits and licenses.
