# Smart Storage Guardian — Edge Simulator (`edge_sim`)

**AICUXORA 2027 · Agriculture PS-07: Spoilage, Moisture and Mycotoxin-Risk Early Warning**  
*Member 1 Deliverable: Virtual 3-Zone Grain Silo Telemetry, Crash-Safe Offline Ring Buffer, and Team Data Contract*

---

## Scientific Honesty & Design Guarantees

1. **Environmental Risk Early Warning (Not Direct Mycotoxin Detection):**  
   `gas_proxy_ppm` models a non-specific VOC/$\text{CO}_2$ biological respiration proxy and `grain_moisture_measured` is strictly `null` unless a calibrated physical grain moisture meter is attached.
2. **Never Fake "Safe" Zeros on Faults:**  
   Disconnected sensors (`sensor_status: "offline"`) emit `null` for `temperature_c`, `humidity_pct`, and `gas_proxy_ppm`—never `0.0`. Stuck and implausible hardware faults preserve raw readings with explicit `"stuck"` / `"implausible"` status tags.
3. **Crash-Safe Persistent Sequence IDs & Store-and-Forward:**  
   `edge_sim/offline_buffer.db` (SQLite WAL mode, 5,000-row FIFO ring cap $\approx$ 24h+) persists per-sensor `seq_id` across restarts and deletes queued records **only** on HTTP `200`, `201`, or `409` (idempotent duplicate ACK).

---

## Quickstart (Windows PowerShell)

Run all commands from the repository root:

### 1. Create Virtual Environment & Install Dependencies
```powershell
python -m venv edge_sim\.venv
.\edge_sim\.venv\Scripts\python.exe -m pip install -r edge_sim\requirements.txt
```

### 2. Export Frozen Contract + 14-Day Benchmark CSV (For Members 2, 3, and 4)
```powershell
.\edge_sim\.venv\Scripts\python.exe -m edge_sim.runner --export-csv edge_sim\exports\benchmark_14day.csv
```
- Writes `edge_sim\contract_example.json` (canonical Pydantic v2 JSON payload).
- Writes `edge_sim\exports\benchmark_14day.csv` (14 days @ 5-min intervals $\times$ 3 zones = **12,096 rows**, including `scenario_label` ground truth across `normal`, 20 `transient_spikes`, `humidity_creep`, `hotspot_mid`, `sensor_disconnect`, `sensor_stuck`, and `sensor_implausible`).

### 3. Run 100% Offline Dry-Run Mode (Zero Backend Dependency)
```powershell
.\edge_sim\.venv\Scripts\python.exe -m edge_sim.runner --mode dry-run --scenario hotspot_mid --interval 1.0 --cycles 5
```
- Appends validated JSONL lines to `edge_sim\logs\live_dry_run.jsonl`.

### 4. Stream Live Telemetry to Backend (`http://127.0.0.1:8000/api/readings`)
```powershell
.\edge_sim\.venv\Scripts\python.exe -m edge_sim.runner --mode live --url http://127.0.0.1:8000/api/readings --scenario humidity_creep --interval 2.0
```

### 5. Live Demo: Prove Offline SQLite Buffering & Zero-Duplicate Catch-Up Sync
```powershell
.\edge_sim\.venv\Scripts\python.exe -m edge_sim.runner --mode live --url http://127.0.0.1:8000/api/readings --scenario normal --interval 1.5 --simulate-outage-after 10 --outage-duration 8
```
- **Interactive Stage Hotkey (Windows Console):** Press **`O`** at any time during `--mode live` to toggle a simulated Wi-Fi outage ON/OFF, or **`Q`** to stop cleanly.

### 6. Available Deterministic Scenarios (`--scenario <name>`)
| Scenario | Behavior |
| :--- | :--- |
| `normal` | Safe paddy storage diurnal baseline across `ZONE-UPPER`, `ZONE-MID`, `ZONE-LOWER` |
| `humidity_creep` | Gradual monsoon moisture rise + shrinking dew-point margin |
| `hotspot_mid` | Localized self-heating pocket in `ZONE-MID` ($\Delta T > 4^\circ\text{C}$ vs Upper/Lower) |
| `transient_spikes` | 20 brief door-opening gusts for persistence/false-alarm rejection testing |
| `sensor_disconnect` | `ZONE-MID` drops offline (`null` readings + `sensor_status: "offline"`) |
| `sensor_stuck` | `ZONE-UPPER` repeats identical frozen reading + `sensor_status: "stuck"` |
| `sensor_implausible` | Physically impossible spike (`145.0°C` / `-40.0°C`) + `sensor_status: "implausible"` |
| `wifi_outage_sync` | Cuts transport mid-run, buffers locally in SQLite, replays FIFO with `buffered_offline: true` |
| `mixed_14day_benchmark` | Full 14-day multi-regime chronological dataset |

### 7. Run Automated Self-Verification Suite
```powershell
.\edge_sim\.venv\Scripts\python.exe -m pytest -v edge_sim\tests\
```
