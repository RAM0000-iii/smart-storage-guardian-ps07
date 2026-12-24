# Smart Storage Guardian

**AICUXORA · Agriculture · PS-07 · Round 1**

Which part of a paddy batch needs inspection first? Smart Storage Guardian compares air, humidity, grain temperature and gas proxies across three zones. It flags changes, explains the warning and helps operators decide where to inspect. A sensor fault is shown separately from a storage warning.

[**Download the complete Windows demo**](https://github.com/RAM0000-iii/smart-storage-guardian-ps07/raw/refs/heads/main/PS07-Final-Submission.zip) · [Technical presentation](PS07-Technical.pdf) · [Wokwi circuit](https://wokwi.com/projects/484260741858934785) · [Source ZIP](https://github.com/RAM0000-iii/smart-storage-guardian-ps07/raw/refs/heads/main/Guardian-Source.zip)

![Cutaway view of the 3D warehouse with paddy stacks and eight sensor positions](Warehouse.png)

## Run the prototype

1. Extract **PS07-Final-Submission.zip** to a short folder such as **C:/Guardian** on Windows x64 with Python 3.12 x64 installed. Keep the files together.
2. Double-click **PRESENT-OFFLINE.bat** and leave the terminal open. Follow the local URL shown there. Under **Sensor feed**, choose **Normal**, **Hotspot** and **Sensor fault**. Wait for two updates after each change.
3. For live simulation, stop the offline server with Ctrl+C. In Chrome, open chrome://extensions, enable Developer mode and load the extracted **Bridge** folder as an unpacked extension. Disable any older copy first.
4. Run **PRESENT.bat**. Press Play in Wokwi and keep the serial monitor and warehouse visible side by side. Wait for the ESP32 clock to synchronize. Look for **Wokwi synced** and an increasing frame count.
5. Change the middle DS18B20 probe from 29.5 °C to 42 °C, observe the zone warning, then restore 29.5 °C. Stop the simulation to demonstrate the pause indicator. Allow 21 seconds before using the offline feed.

For a quick visual tour, download [Warehouse-Preview.html](https://github.com/RAM0000-iii/smart-storage-guardian-ps07/raw/refs/heads/main/Warehouse-Preview.html) and open it locally. It runs without the backend. Use the full ZIP for live decisions.

![Middle-zone SHT31 in the warehouse, annotated with sample readings](Mid-Air-Sensor.png)

*Both images are annotated renders from the website’s Three.js scene. The interior view uses a simulated middle-zone reading from the live run.*

## Circuit

![ESP32 signal map showing I2C humidity sensors, three grain probes, gas dials and local alarms](ESP32-Circuit.svg)

The schematic groups signals by function. The source ZIP includes the exact wiring in **serial-demo/diagram.json** and the sketch in **serial-demo/sketch.ino**. The two potentiometers simulate gas response. They are not calibrated gas instruments.

## Project mind map

![Six branches cover sensing, transmission, data quality, forecasting, inspection and evidence](Project-Mind-Map.svg)

## Demonstration evidence

During a Wokwi run on 24 December 2026, the 3D dashboard acknowledged frames 4–7 after a pause. Each frame had three matching database records. The final frame contained the following values.

| Zone | Air | Relative humidity | Grain probe | Sequence | Risk |
| --- | ---: | ---: | ---: | ---: | --- |
| Upper | 28.4 °C | 61.5% | 29.0 °C | 641691 | Low |
| Middle | 29.0 °C | 62.0% | 29.5 °C | 641692 | Low |
| Lower | 27.8 °C | 63.0% | 28.5 °C | 641693 | Low |

The repeatable bridge test uses a simulated serial display and renderer with real HTTP and WebSocket connections. It checks missed updates, faults, pauses and reconnection. Wokwi can pause when hidden. The dashboard stops showing a fresh feed after 18 seconds without a new frame.

| Synthetic evaluation | Guardian | Fixed alarms |
| --- | ---: | ---: |
| Held-out scenario F1 | 94.99% | 66.86% |
| False-positive rate | 1.32% | 0.11% |
| Separate future air-threshold challenge F1 | 42.56% | 30.49% |

All 428 simulated fault intervals passed the fault check. The rising-humidity example gave 11.17 hours of warning over the fixed alarm. This is one scenario. The separate future-event challenge used 6,048 overlapping windows and achieved only 28.68% forest recall. The backend test measured a median of 2.69 ms and a 95th percentile of 4.21 ms for 100 offline-sensor requests, excluding the network. See **backend/reports** in the archive for the test definitions.

**Scope.** This is a simulation-first inspection aid. Estimated equilibrium moisture differs from direct grain-moisture measurement. The prototype cannot confirm pests, spoilage, grain safety or mycotoxins. Physical calibration and laboratory validation are pending.

## Source and tests

The repository root includes review copies. Extract **Guardian-Source.zip** for the full project without the Windows runtime packages. Run these commands inside the extracted folder with Python 3.12 and Node.js 22.

~~~powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B test_sync.py
.\.venv\Scripts\python.exe -B test_decisions.py
node frontend/test.cjs
.\.venv\Scripts\python.exe -B test_bridge_http.py
.\.venv\Scripts\python.exe -B present.py --offline
~~~

The local history stays in guardian-session.db. Keep that file and local configuration private. For field testing, fill in field-template.csv with independent moisture readings and run field_check.py against the completed file. Third-party credits are in THIRD-PARTY.txt.

## Presentation materials

[Technical PDF](PS07-Technical.pdf) · [Pitch script](PS07-Pitch.txt) · [Download the local recorder](https://github.com/RAM0000-iii/smart-storage-guardian-ps07/raw/refs/heads/main/PS07-Recorder.html)

The script and recorder support a one-take presentation. The team video must be recorded separately.
