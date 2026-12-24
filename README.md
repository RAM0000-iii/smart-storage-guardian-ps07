# Smart Storage Guardian | PS-07

AICUXORA • Agriculture • Round 1

Which part of a grain batch needs inspection first? Guardian compares upper, middle and lower sensor zones, evaluates recent changes and displays environmental risk in a 3D warehouse. It estimates moisture and flags conditions associated with spoilage. Only independent testing can establish grain quality or mycotoxin levels.

[Technical PDF](PS07-Technical.pdf) · [Run the Wokwi circuit](https://wokwi.com/projects/484260741858934785) · [Download the complete source](https://github.com/RAM0000-iii/smart-storage-guardian-ps07/raw/refs/heads/main/Guardian-Source.zip)

## Try it

For a visual preview, download Warehouse-Preview.html and open it in your browser. This standalone preview does not run the risk engine. For live data, extract Guardian-Source.zip first. The Python and Arduino files beside this README are review copies.

From inside the extracted folder, run these commands on Windows with 64-bit Python 3.12.

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B test_sync.py
.\.venv\Scripts\python.exe -B present.py --offline
~~~

Keep the terminal open. At http://127.0.0.1:8765/ choose Sensor feed, then Normal, Hotspot and Sensor fault in turn. Wait for two frames per change. Check for LOW, HIGH and DATA_UNAVAILABLE. Stop with Ctrl+C.

## Use the ESP32 simulation

Load the extracted Bridge directory as an unpacked extension in Chrome developer mode. It reads this project's visible serial output and forwards packets to the local server. Restart the command above without --offline. Press Play in Wokwi, keep the serial monitor visible alongside the warehouse and wait for the frame count to increase. Raise the middle DS18B20 probe from 29.5°C to 42°C, then restore it. If the browser suspends the simulator and its clock falls behind, restart Wokwi. See PRESENTATION.txt for manual import. Remove the extension when finished.

## Implementation and evidence

- serial-demo contains ESP32 firmware and wiring. The gas dials represent proxies.
- present.py validates incoming frames. backend handles risk, batch records and WebSocket updates. Each launch starts a fresh local SQLite database.
- frontend/dist contains the warehouse. ml_engine and edge_sim contain analysis and simulation code.
- backend/reports includes benchmark_metrics.json and api_latency.json. To rerun the simulation benchmark in a working copy, use the virtual environment Python with -m backend.train_and_benchmark. This can update generated reports.
- The held-out scenarios produced 94.99% F1 versus 66.86% for fixed alarms at 35°C or 75% relative humidity. False positives rose from 0.11% to 1.32%. All 428 simulated fault intervals passed the fault-handling check. The separate chronological test yielded 88.89% F1. These results describe synthetic labels only.
- Physical calibration, grain sampling and laboratory validation remain future work. See THIRD-PARTY.txt for software credits.

