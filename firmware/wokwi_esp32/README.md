# Smart Storage Guardian — Wokwi ESP32 3-Zone Firmware (`firmware/wokwi_esp32`)

Zero-cost, browser-simulatable ESP32 edge node emitting the 13 canonical JSONL telemetry keys defined in `edge_sim/schema.py` (`SensorReading`) plus optional hardware/diagnostic extension fields (`grain_probe_temp_c`, `mq135_*`, `moisture_*`, `sensor_health`) accepted by `backend/schemas.py`.

---

## Run in Wokwi Browser in 60 Seconds (5 Steps)

1. **Open Wokwi ESP32 Starter:** Go to [https://wokwi.com/projects/new/esp32](https://wokwi.com/projects/new/esp32).
2. **Paste Firmware:** Replace the contents of `sketch.ino` with [`sketch.ino`](./sketch.ino).
3. **Paste Circuit Diagram:** Switch to the `diagram.json` tab and replace everything with [`diagram.json`](./diagram.json).
4. **Add Required Libraries:** Open the `Library Manager` tab (or create `libraries.txt`) and paste the exact two lines from [`libraries.txt`](./libraries.txt):
   - `DHT sensor library for ESPx`
   - `ArduinoJson` (requires **v7+** for `JsonDocument doc;` syntax)
5. **Click the Green Play Button:** Watch the Serial Monitor (115200 baud) stream canonical 3-zone JSON telemetry (`ZONE-UPPER`, `ZONE-MID`, `ZONE-LOWER`).
   - **Live Judge Demo 1 (Hotspot / Moisture Alert):** Click the middle `DHT22` (`dht_mid`) and drag its temperature slider above **33°C** (or humidity above **75%**)—the Green `SAFE` LED turns off, the Red `RISK/FAULT` LED illuminates, and the buzzer chirps.
   - **Live Judge Demo 2 (Hardware Fault Injection):** Click the red **`INJECT FAULT`** pushbutton (`GPIO 22`) to cycle live fault modes:
     - **1st press:** Simulates `ZONE-MID` wire disconnect $\rightarrow$ emits `"temperature_c": null, "humidity_pct": null, "gas_proxy_ppm": null, "sensor_status": "offline"` (never `0.0`!).
     - **2nd press:** Simulates `ZONE-LOWER` rail spike $\rightarrow$ emits `"temperature_c": 145.0, "sensor_status": "implausible"`.
     - **3rd press:** Simulates `ZONE-UPPER` register freeze $\rightarrow$ repeats frozen values with `"sensor_status": "stuck"`.
     - **4th press:** Restores normal live 3-zone sensing.

---

## Verified ESP32-DevKitC V4 Pin Assignment

All selected GPIOs avoid input-only pins (`GPIO 34–39`), SPI flash pins (`GPIO 6–11`), and boot-strapping pins (`GPIO 0, 2, 5, 12, 15`):

| Silo Function | Wokwi Component | ESP32 Pin | Notes |
| :--- | :--- | :--- | :--- |
| `ZONE-UPPER` (`WOKWI-ESP32-U1`) | `wokwi-dht22` (`dht_upper`) | `GPIO 4` | `VCC` $\rightarrow$ `3V3`, `GND` $\rightarrow$ `GND.1` |
| `ZONE-MID` (`WOKWI-ESP32-M1`) | `wokwi-dht22` (`dht_mid`) | `GPIO 16` | `VCC` $\rightarrow$ `3V3`, `GND` $\rightarrow$ `GND.1` |
| `ZONE-LOWER` (`WOKWI-ESP32-L1`) | `wokwi-dht22` (`dht_lower`) | `GPIO 17` | `VCC` $\rightarrow$ `3V3`, `GND` $\rightarrow$ `GND.2` |
| Green Safe Status LED | `wokwi-led` + `220Ω` resistor | `GPIO 18` | Current-limited via `r_green` (`220Ω`) |
| Red Risk / Fault LED | `wokwi-led` + `220Ω` resistor | `GPIO 19` | Current-limited via `r_red` (`220Ω`) |
| Local Audible Alarm | `wokwi-buzzer` (`bz1`) | `GPIO 21` | `bz1:2` (+) $\rightarrow$ `GPIO 21`, `bz1:1` (-) $\rightarrow$ `GND.2` |
| Fault Injection Pushbutton | `wokwi-pushbutton` (`btn_fault`) | `GPIO 22` | Active-LOW with internal `INPUT_PULLUP` |

---

## Offline Finals Hardware Swap: `3x DHT22` $\rightarrow$ `3x SHT31-D + TCA9548A`

For physical grain-bag probe deployment in Offline Finals:

1. **I²C Wiring:** Connect ESP32 I²C (`SDA = GPIO 21`, `SCL = GPIO 22`) to the **TCA9548A I²C Multiplexer** (`0x70`), and move the Buzzer and Fault Button to `GPIO 25` and `GPIO 26`.
2. **Channel Mapping:** Wire the three `SHT31-D` probes (all sharing default I²C address `0x44`) to multiplexer channels `SD0/SC0` (`ZONE-UPPER`), `SD1/SC1` (`ZONE-MID`), and `SD2/SC2` (`ZONE-LOWER`).
3. **Drop-In Reader Replacement (`Adafruit SHT31 Library`):**
   ```cpp
   void tcaSelect(uint8_t channel) {
     if (channel > 7) return;
     Wire.beginTransmission(0x70);
     Wire.write(1 << channel);
     Wire.endTransmission();
   }
   ```
   Call `tcaSelect(i); float t = sht31.readTemperature(); float h = sht31.readHumidity();` inside the zone loop—our existing `isnan(t) || isnan(h)` guard automatically handles probe disconnects with `null` + `"sensor_status": "offline"`.
4. **Enable Wi-Fi HTTP Ingestion:** In `sketch.ino`, flip `#define ENABLE_PHYSICAL_WIFI_POST 1` and configure:
   - `WIFI_SSID` and `WIFI_PASS`
   - `BACKEND_INGEST_URL` (use `https://.../api/device/readings` with `ROOT_CA_PEM` pinned in production so `DEVICE_API_KEY` is encrypted in transit)
   - `DEVICE_API_KEY` matching the backend's `DEVICE_API_KEY` env var
   - **MQ-135 hardware wiring note:** Power the MQ-135 heater at **5 V** and feed `AOUT` through a **10 kΩ / 20 kΩ voltage divider** (`× 0.667`) before `GPIO 32` so the 3.3 V ESP32 ADC1 is never over-volted; allow ≥ 3 min warmup (24 h burn-in per datasheet).
   - **Lower-zone RH honesty note:** In the 2× DHT22 physical layout, `ZONE-LOWER` does **not** alias `ZONE-MID` humidity—fit a 3rd DHT22/SHT31 for live `ZONE-LOWER` RH so the backend never receives duplicated sibling RH.
   - **DS18B20 note:** Set `USE_FIXED_DS18B20_ROMS = true` after scanning 64-bit ROM addresses so probe order cannot swap if one probe is unplugged.
   - Payload switches `source_mode` to `"esp32_hardware"` and `sensor_id` to `"ESP32-HW-U1/M1/L1"`.
