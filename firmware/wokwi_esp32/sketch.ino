/*
 * Smart Storage Guardian — Wokwi & Physical ESP32 8-Sensor 3-Zone Edge Node Firmware
 * AICUXORA 2027 (Agriculture PS-07: Spoilage, Moisture & Mycotoxin-Risk Early Warning)
 *
 * Physical 8-Sensor ESP32 Hardware Pin Layout (`ENABLE_PHYSICAL_WIFI_POST 1`):
 *  - DHT22 x2: GPIO 16 (ZONE-UPPER), GPIO 17 (ZONE-MID)
 *  - DS18B20 x3 (1-Wire bus): GPIO 4 (Upper, Mid, Lower grain core probes)
 *  - Capacitive Grain Moisture x2 (ADC1): GPIO 34 (Mid), GPIO 35 (Lower)
 *  - MQ135 Gas Sensor (ADC1): GPIO 32 (AOUT), GPIO 33 (DOUT)
 *  - Local outputs: SSD1306 OLED (GPIO 21 SDA / GPIO 22 SCL), Buzzer (GPIO 25),
 *    Zone LEDs (GPIO 26 Upper / GPIO 27 Mid / GPIO 14 Lower), Exhaust Relay (GPIO 13)
 *
 * Browser Wokwi Mode (`ENABLE_PHYSICAL_WIFI_POST 0`):
 *  - Preserves 100% compatibility with `diagram.json` (3x DHT22 on GPIO 4/16/17, LEDs 18/19,
 *    Buzzer 21, Fault Button 22) and emits all 13 canonical JSONL keys + optional MQ135/moisture keys
 *    without fake simulated gas formulas in live mode.
 */

#include <Arduino.h>
#include <ArduinoJson.h>
#include <DHTesp.h>
#include <Preferences.h>
#include <math.h>
#include <time.h>

#define ENABLE_PHYSICAL_WIFI_POST 0

#if ENABLE_PHYSICAL_WIFI_POST
#include <DallasTemperature.h>
#include <HTTPClient.h>
#include <OneWire.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <Wire.h>
static const char* WIFI_SSID = "YOUR_WAREHOUSE_WIFI_SSID";
static const char* WIFI_PASS = "YOUR_WAREHOUSE_WIFI_PASSWORD";
// Use https:// with a pinned root CA PEM in production so DEVICE_API_KEY is encrypted in transit.
static const char* BACKEND_INGEST_URL = "https://your-server.example.com/api/device/readings";
static const char* DEVICE_API_KEY     = "YOUR_DEVICE_API_KEY";
static const char* ROOT_CA_PEM        = "";

// Optional: set true after scanning your physical DS18B20 64-bit ROM addresses.
static const bool USE_FIXED_DS18B20_ROMS = false;
static DeviceAddress DS18B20_ADDR_UPPER = {0};
static DeviceAddress DS18B20_ADDR_MID   = {0};
static DeviceAddress DS18B20_ADDR_LOWER = {0};

// Physical 8-Sensor ESP32-DevKitC V4 GPIO Map
static const uint8_t PIN_ONEWIRE_PROBES = 4;   // 3x DS18B20 (Upper=0, Mid=1, Lower=2)
static const uint8_t PIN_DHT_UPPER      = 16;  // DHT22 Upper
static const uint8_t PIN_DHT_MID        = 17;  // DHT22 Mid
static const uint8_t PIN_MOISTURE_MID   = 34;  // Capacitive Grain Moisture Mid (ADC1)
static const uint8_t PIN_MOISTURE_LOWER = 35;  // Capacitive Grain Moisture Lower (ADC1)
static const uint8_t PIN_MQ135_AOUT     = 32;  // MQ135 Analog Output (ADC1)
static const uint8_t PIN_MQ135_DOUT     = 33;  // MQ135 Digital Threshold Output
static const uint8_t PIN_OLED_SDA       = 21;  // SSD1306 I2C SDA
static const uint8_t PIN_OLED_SCL       = 22;  // SSD1306 I2C SCL
static const uint8_t PIN_BUZZER         = 25;  // Active Piezo Buzzer
static const uint8_t PIN_LED_UPPER      = 26;  // Zone Upper Status LED
static const uint8_t PIN_LED_MID        = 27;  // Zone Mid Status LED
static const uint8_t PIN_LED_LOWER      = 14;  // Zone Lower Status LED
static const uint8_t PIN_EXHAUST_RELAY  = 13;  // Exhaust Ventilation Relay

static OneWire g_oneWire(PIN_ONEWIRE_PROBES);
static DallasTemperature g_ds18b20(&g_oneWire);
#else
// Browser Wokwi safe GPIO map matching diagram.json
static const uint8_t PIN_DHT_UPPER = 4;
static const uint8_t PIN_DHT_MID   = 16;
static const uint8_t PIN_DHT_LOWER = 17;
static const uint8_t PIN_LED_GREEN = 18;
static const uint8_t PIN_LED_RED   = 19;
static const uint8_t PIN_BUZZER    = 21;
static const uint8_t PIN_FAULT_BTN = 22;
static const uint8_t PIN_MQ135_AOUT     = 32;
static const uint8_t PIN_MOISTURE_MID   = 34;
static const uint8_t PIN_MOISTURE_LOWER = 35;
#endif

// Local edge early-warning thresholds
static const float WARN_TEMP_C         = 32.0f;
static const float WARN_HUMIDITY_PCT   = 75.0f;
static const float WARN_MOISTURE_PCT   = 14.5f;
static const float WARN_GAS_PPM        = 950.0f;
static const float HOTSPOT_DELTA_C     = 4.0f;

// Plausible physical bounds (-20C to 85C)
static const float MIN_PLAUSIBLE_TEMP_C = -20.0f;
static const float MAX_PLAUSIBLE_TEMP_C = 85.0f;
static const float MIN_PLAUSIBLE_RH_PCT = 0.0f;
static const float MAX_PLAUSIBLE_RH_PCT = 100.0f;

// Capacitive grain moisture probe calibration constants (12-bit ESP32 ADC: 0..4095)
static const int   MOISTURE_ADC_DRY_AIR       = 3250;
static const int   MOISTURE_ADC_WET_SATURATED = 1280;
static const float MOISTURE_DRY_MC_PCT        = 8.5f;
static const float MOISTURE_WET_MC_PCT        = 25.5f;

// Physical MQ135 circuit & datasheet constants (5V heater + 10k/20k divider -> 3.3V-safe ADC1)
static const float MQ135_RL_KOHM           = 10.0f;
static const float MQ135_R0_CLEAN_AIR_KOHM = 76.63f;
static const float MQ135_VCC_VOLTS         = 5.0f;
static const float MQ135_DIVIDER_RATIO     = 0.667f;
static const unsigned long MQ135_WARMUP_MS = 180000UL;  // 3-min min warmup (24h burn-in per datasheet)
static const size_t MQ135_MA_WINDOW        = 5;
static const uint32_t SEQ_BOOT_STRIDE      = 1000UL;

static const char* WAREHOUSE_ID = "TS-DEMO-01";
static const char* BATCH_ID     = "PADDY-2026-01";

#if ENABLE_PHYSICAL_WIFI_POST
static const char* SOURCE_MODE = "esp32_hardware";
#else
static const char* SOURCE_MODE = "wokwi_esp32";
#endif

struct ZoneNode {
  const char* zoneId;
  const char* sensorId;
  const char* nvsKey;
  uint8_t dhtPin;
  bool hasDht;
  DHTesp dht;
  uint32_t lastSeqId;
  float stuckTempC;
  float stuckHumidityPct;
  bool hasStuckSnapshot;
};

static ZoneNode g_zones[3] = {
#if ENABLE_PHYSICAL_WIFI_POST
  {"ZONE-UPPER", "ESP32-HW-U1", "seq_u1", PIN_DHT_UPPER, true,  DHTesp(), 0, 29.0f, 62.0f, false},
  {"ZONE-MID",   "ESP32-HW-M1", "seq_m1", PIN_DHT_MID,   true,  DHTesp(), 0, 28.0f, 64.0f, false},
  {"ZONE-LOWER", "ESP32-HW-L1", "seq_l1", 0,             false, DHTesp(), 0, 27.0f, 65.0f, false},
#else
  {"ZONE-UPPER", "WOKWI-ESP32-U1", "seq_u1", PIN_DHT_UPPER, true, DHTesp(), 0, 29.0f, 62.0f, false},
  {"ZONE-MID",   "WOKWI-ESP32-M1", "seq_m1", PIN_DHT_MID,   true, DHTesp(), 0, 28.0f, 64.0f, false},
  {"ZONE-LOWER", "WOKWI-ESP32-L1", "seq_l1", PIN_DHT_LOWER, true, DHTesp(), 0, 27.0f, 65.0f, false},
#endif
};

static Preferences g_prefs;
static uint8_t g_faultMode = 0;  // 0=normal, 1=mid_offline, 2=lower_implausible, 3=upper_stuck
static bool g_rawBtnState = HIGH;
static bool g_stableBtnState = HIGH;
static unsigned long g_lastDebounceMs = 0;
static unsigned long g_lastTelemetryMs = 0;
static unsigned long g_lastWifiRetryMs = 0;
static unsigned long g_bootMs = 0;
static bool g_firstProbeRead = true;
static const unsigned long TELEMETRY_INTERVAL_MS = 2000;

// MQ135 moving-average ring buffer
static int g_mq135Ring[MQ135_MA_WINDOW] = {0};
static size_t g_mq135Idx = 0;
static size_t g_mq135Count = 0;

// Base UTC epoch fallback for offline browser simulation: 2026-12-16T15:30:00Z
static const time_t BASE_SIM_EPOCH_UTC = 1797435000UL;

static float round1(float val) {
  return roundf(val * 10.0f) / 10.0f;
}

static float round2(float val) {
  return roundf(val * 100.0f) / 100.0f;
}

static float calibrateCapacitiveMoisturePct(int rawAdc) {
  // Guard against shorted (<=80) or floating/open-rail (>=4050) ADC inputs
  if (rawAdc <= 80 || rawAdc >= 4050) {
    return NAN;
  }
  float span = static_cast<float>(MOISTURE_ADC_DRY_AIR - MOISTURE_ADC_WET_SATURATED);
  float norm = static_cast<float>(MOISTURE_ADC_DRY_AIR - rawAdc) / span;
  if (norm < 0.0f) norm = 0.0f;
  if (norm > 1.15f) norm = 1.15f;
  float mc = MOISTURE_DRY_MC_PCT + (MOISTURE_WET_MC_PCT - MOISTURE_DRY_MC_PCT) * powf(norm, 1.08f);
  if (mc < 5.0f) mc = 5.0f;
  if (mc > 38.0f) mc = 38.0f;
  return round2(mc);
}

static float computeMq135CompensatedPpm(int rawAdc, float tempC, float rhPct, float* outRsR0) {
  if (rawAdc <= 15 || rawAdc >= 4085) {
    if (outRsR0) *outRsR0 = NAN;
    return NAN;
  }
  g_mq135Ring[g_mq135Idx] = rawAdc;
  g_mq135Idx = (g_mq135Idx + 1) % MQ135_MA_WINDOW;
  if (g_mq135Count < MQ135_MA_WINDOW) g_mq135Count++;

  long sumAdc = 0;
  for (size_t i = 0; i < g_mq135Count; ++i) sumAdc += g_mq135Ring[i];
  float filtAdc = static_cast<float>(sumAdc) / static_cast<float>(g_mq135Count);

  float vAdc = (filtAdc / 4095.0f) * 3.3f;
  float vOut = vAdc / MQ135_DIVIDER_RATIO;
  if (vOut <= 0.01f || vOut >= (MQ135_VCC_VOLTS - 0.01f)) {
    if (outRsR0) *outRsR0 = NAN;
    return NAN;
  }
  float rsKohm = MQ135_RL_KOHM * ((MQ135_VCC_VOLTS - vOut) / vOut);

  // Clamp tRef <= 38.8C (vertex of quadratic curve) so correction never inverts at high temps.
  float tRef = isnan(tempC) ? 25.0f : constrain(tempC, -10.0f, 38.8f);
  float hRef = isnan(rhPct) ? 60.0f : constrain(rhPct, 10.0f, 98.0f);
  float corr = 0.00035f * tRef * tRef - 0.02718f * tRef + 1.39538f - (hRef - 33.0f) * 0.0018f;
  corr = constrain(corr, 0.55f, 1.65f);

  float rsComp = rsKohm / corr;
  float ratio = rsComp / MQ135_R0_CLEAN_AIR_KOHM;
  if (ratio < 0.08f) ratio = 0.08f;
  if (outRsR0) *outRsR0 = round2(ratio);

  // GeorgK power-law yields absolute ppm (do not add +400 ppm baseline twice).
  float ppm = constrain(116.6020682f * powf(ratio, -2.769034857f), 350.0f, 9999.0f);
  return round1(ppm);
}

static void formatUtcIsoTimestamp(char* outBuf, size_t outLen) {
  time_t nowSec = 0;
#if ENABLE_PHYSICAL_WIFI_POST
  time(&nowSec);
#endif
  if (nowSec < 1700000000L) {
    nowSec = BASE_SIM_EPOCH_UTC + static_cast<time_t>(millis() / 1000UL);
  }
  struct tm utcTm;
  gmtime_r(&nowSec, &utcTm);
  strftime(outBuf, outLen, "%Y-%m-%dT%H:%M:%SZ", &utcTm);
}

static uint32_t nextPersistedSeqId(ZoneNode& node) {
  // Boot-block NVS strategy: block was reserved once in setup(), increment in RAM to avoid flash wear.
  node.lastSeqId += 1;
  return node.lastSeqId;
}

static void pollFaultButton() {
#if !ENABLE_PHYSICAL_WIFI_POST
  bool reading = digitalRead(PIN_FAULT_BTN);
  unsigned long nowMs = millis();
  if (reading != g_rawBtnState) {
    g_rawBtnState = reading;
    g_lastDebounceMs = nowMs;
  }
  if ((nowMs - g_lastDebounceMs) > 60 && reading != g_stableBtnState) {
    g_stableBtnState = reading;
    if (g_stableBtnState == LOW) {
      g_faultMode = (g_faultMode + 1) % 4;
      if (g_faultMode != 3) {
        g_zones[0].hasStuckSnapshot = false;
      }
    }
  }
#endif
}

static void driveLocalAlerts(bool riskOrFaultActive, const bool zoneAlerts[3]) {
#if ENABLE_PHYSICAL_WIFI_POST
  digitalWrite(PIN_LED_UPPER, zoneAlerts[0] ? HIGH : LOW);
  digitalWrite(PIN_LED_MID,   zoneAlerts[1] ? HIGH : LOW);
  digitalWrite(PIN_LED_LOWER, zoneAlerts[2] ? HIGH : LOW);
  digitalWrite(PIN_EXHAUST_RELAY, riskOrFaultActive ? HIGH : LOW);
  if (riskOrFaultActive) {
    tone(PIN_BUZZER, 2200, 160);
  } else {
    noTone(PIN_BUZZER);
  }
#else
  (void)zoneAlerts;
  if (riskOrFaultActive) {
    digitalWrite(PIN_LED_GREEN, LOW);
    digitalWrite(PIN_LED_RED, HIGH);
    tone(PIN_BUZZER, 2200, 160);
  } else {
    digitalWrite(PIN_LED_RED, LOW);
    digitalWrite(PIN_LED_GREEN, HIGH);
    noTone(PIN_BUZZER);
  }
#endif
}

static void emitZoneReading(
    ZoneNode& node,
    size_t zoneIdx,
    const char* isoTimestamp,
    bool isOffline,
    float tempC,
    float humidityPct,
    float probeTempC,
    float moistureMidPct,
    float moistureLowerPct,
    int mq135Raw,
    float mq135Ppm,
    float mq135RsR0,
    bool mq135WarmingUp,
    const char* sensorStatus) {
  JsonDocument doc;

  uint32_t seqId = nextPersistedSeqId(node);
  doc["seq_id"]          = seqId;
  doc["warehouse_id"]    = WAREHOUSE_ID;
  doc["zone_id"]         = node.zoneId;
  doc["batch_id"]        = BATCH_ID;
  doc["sensor_id"]       = node.sensorId;
  doc["timestamp"]       = isoTimestamp;

  if (isOffline) {
    doc["temperature_c"]           = nullptr;
    doc["humidity_pct"]            = nullptr;
    doc["grain_probe_temp_c"]      = nullptr;
    doc["gas_proxy_ppm"]           = nullptr;
    doc["grain_moisture_measured"] = nullptr;
  } else {
    doc["temperature_c"] = round1(tempC);
    doc["humidity_pct"]  = round1(humidityPct);
    if (!isnan(probeTempC) && probeTempC >= MIN_PLAUSIBLE_TEMP_C && probeTempC <= MAX_PLAUSIBLE_TEMP_C) {
      doc["grain_probe_temp_c"] = round1(probeTempC);
    } else {
      doc["grain_probe_temp_c"] = nullptr;
    }

    // Real MQ135 calibrated gas-proxy ppm (null while warming up or when ADC pin is unattached)
    if (!mq135WarmingUp && !isnan(mq135Ppm)) {
      doc["gas_proxy_ppm"] = mq135Ppm;
      doc["mq135_ppm"]     = mq135Ppm;
    } else {
      doc["gas_proxy_ppm"] = nullptr;
      doc["mq135_ppm"]     = nullptr;
    }

    // Calibrated physical capacitive moisture probe (Mid=GPIO 34, Lower=GPIO 35)
#if ENABLE_PHYSICAL_WIFI_POST
    float zoneMoist = (zoneIdx == 1) ? moistureMidPct : ((zoneIdx == 2) ? moistureLowerPct : NAN);
    if (!isnan(zoneMoist)) {
      doc["grain_moisture_measured"] = zoneMoist;
    } else {
      doc["grain_moisture_measured"] = nullptr;
    }
#else
    doc["grain_moisture_measured"] = nullptr;
#endif
  }

  if (!isOffline) {
    if (mq135Raw > 15 && mq135Raw < 4085) {
      doc["mq135_raw"] = mq135Raw;
    }
#if ENABLE_PHYSICAL_WIFI_POST
    if (zoneIdx == 1 && !isnan(moistureMidPct)) {
      doc["moisture_mid"] = moistureMidPct;
    }
    if (zoneIdx == 2 && !isnan(moistureLowerPct)) {
      doc["moisture_lower"] = moistureLowerPct;
    }
#endif
  }

  JsonObject health = doc["sensor_health"].to<JsonObject>();
  health["mq135_warming_up"] = mq135WarmingUp;
  if (!isnan(mq135RsR0)) {
    health["mq135_rs_r0"] = mq135RsR0;
  }
  health["probe_attached"] = !isnan(probeTempC) && probeTempC > -50.0f;

  doc["source_mode"]      = SOURCE_MODE;
  doc["buffered_offline"] = false;
  doc["sensor_status"]    = sensorStatus;

  String jsonLine;
  serializeJson(doc, jsonLine);
  Serial.println(jsonLine);

#if ENABLE_PHYSICAL_WIFI_POST
  if (WiFi.status() == WL_CONNECTED) {
    HTTPClient http;
    http.setConnectTimeout(4000);
    http.setTimeout(5000);
    bool began = false;
    bool isHttps = strncmp(BACKEND_INGEST_URL, "https://", 8) == 0;
    WiFiClientSecure tlsClient;
    if (isHttps) {
      if (strlen(ROOT_CA_PEM) > 0) {
        tlsClient.setCACert(ROOT_CA_PEM);
        began = http.begin(tlsClient, BACKEND_INGEST_URL);
      } else {
        Serial.println("{\"warn\":\"ROOT_CA_PEM_unset_skipping_https_post\"}");
      }
    } else {
      began = http.begin(BACKEND_INGEST_URL);
    }
    if (began) {
      http.addHeader("Content-Type", "application/json");
      if (strlen(DEVICE_API_KEY) > 0) {
        http.addHeader("X-Device-API-Key", DEVICE_API_KEY);
      }
      int httpCode = http.POST(jsonLine);
      if (httpCode < 200 || httpCode >= 300) {
        Serial.printf("{\"warn\":\"http_post_failed\",\"status\":%d}\n", httpCode);
      }
      http.end();
    }
  }
#endif
}

void setup() {
  Serial.begin(115200);
  g_bootMs = millis();
  analogReadResolution(12);

#if ENABLE_PHYSICAL_WIFI_POST
  pinMode(PIN_LED_UPPER, OUTPUT);
  pinMode(PIN_LED_MID, OUTPUT);
  pinMode(PIN_LED_LOWER, OUTPUT);
  pinMode(PIN_EXHAUST_RELAY, OUTPUT);
  pinMode(PIN_BUZZER, OUTPUT);
  pinMode(PIN_MQ135_DOUT, INPUT);
  Wire.begin(PIN_OLED_SDA, PIN_OLED_SCL);
  g_ds18b20.begin();
#else
  pinMode(PIN_LED_GREEN, OUTPUT);
  pinMode(PIN_LED_RED, OUTPUT);
  pinMode(PIN_BUZZER, OUTPUT);
  pinMode(PIN_FAULT_BTN, INPUT_PULLUP);
  digitalWrite(PIN_LED_GREEN, HIGH);
  digitalWrite(PIN_LED_RED, LOW);
#endif

  g_prefs.begin("ssg_seq", false);
  for (size_t i = 0; i < 3; ++i) {
    if (g_zones[i].hasDht) {
      g_zones[i].dht.setup(g_zones[i].dhtPin, DHTesp::DHT22);
    }
    uint32_t savedBase = g_prefs.getULong(g_zones[i].nvsKey, 0UL);
    uint32_t nextBase = savedBase + SEQ_BOOT_STRIDE;
    g_prefs.putULong(g_zones[i].nvsKey, nextBase);
    g_zones[i].lastSeqId = nextBase;
  }

#if ENABLE_PHYSICAL_WIFI_POST
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  unsigned long wifiStart = millis();
  while (WiFi.status() != WL_CONNECTED && (millis() - wifiStart) < 8000UL) {
    delay(250);
  }
  if (WiFi.status() == WL_CONNECTED) {
    configTime(0, 0, "pool.ntp.org", "time.nist.gov");
  }
#endif
}

void loop() {
  pollFaultButton();

  unsigned long nowMs = millis();
#if ENABLE_PHYSICAL_WIFI_POST
  if (WiFi.status() != WL_CONNECTED && (nowMs - g_lastWifiRetryMs) > 15000UL) {
    g_lastWifiRetryMs = nowMs;
    WiFi.reconnect();
  }
#endif
  if (nowMs - g_lastTelemetryMs < TELEMETRY_INTERVAL_MS) {
    delay(20);
    return;
  }
  g_lastTelemetryMs = nowMs;

  char isoTimestamp[25];
  formatUtcIsoTimestamp(isoTimestamp, sizeof(isoTimestamp));

  float temps[3]       = {NAN, NAN, NAN};
  float humidities[3]  = {NAN, NAN, NAN};
  float probeTemps[3]  = {NAN, NAN, NAN};
  bool offlineFlags[3] = {false, false, false};
  bool zoneAlerts[3]   = {false, false, false};
  const char* statuses[3] = {"ok", "ok", "ok"};

#if ENABLE_PHYSICAL_WIFI_POST
  g_ds18b20.requestTemperatures();
  DeviceAddress* fixedAddrs[3] = {&DS18B20_ADDR_UPPER, &DS18B20_ADDR_MID, &DS18B20_ADDR_LOWER};
  for (size_t i = 0; i < 3; ++i) {
    float pt = USE_FIXED_DS18B20_ROMS
        ? g_ds18b20.getTempC(*fixedAddrs[i])
        : g_ds18b20.getTempCByIndex(static_cast<uint8_t>(i));
    if (pt > -50.0f && pt <= 85.0f && !(g_firstProbeRead && fabsf(pt - 85.0f) < 0.01f)) {
      probeTemps[i] = pt;
    }
  }
  g_firstProbeRead = false;
  int rawMoistMid   = analogRead(PIN_MOISTURE_MID);
  int rawMoistLower = analogRead(PIN_MOISTURE_LOWER);
  float moistMidPct   = calibrateCapacitiveMoisturePct(rawMoistMid);
  float moistLowerPct = calibrateCapacitiveMoisturePct(rawMoistLower);
  int mq135Raw = analogRead(PIN_MQ135_AOUT);
  bool mq135WarmingUp = (nowMs - g_bootMs) < MQ135_WARMUP_MS;
#else
  float moistMidPct   = NAN;
  float moistLowerPct = NAN;
  // Do not read unconnected/floating GPIO 32 in browser Wokwi diagram.json mode
  int mq135Raw = 0;
  bool mq135WarmingUp = false;
#endif

  bool alertTriggered = false;

  for (size_t i = 0; i < 3; ++i) {
    float t = NAN;
    float h = NAN;
    if (g_zones[i].hasDht) {
      TempAndHumidity th = g_zones[i].dht.getTempAndHumidity();
      t = th.temperature;
      h = th.humidity;
    } else {
      // Never alias sibling ZONE-MID RH onto ZONE-LOWER; fit a 3rd DHT22/SHT31 for lower RH.
      t = probeTemps[i];
      h = NAN;
    }

    // Live pushbutton fault injection modes for browser demos
    if (g_faultMode == 1 && i == 1) {
      t = NAN;
      h = NAN;
    } else if (g_faultMode == 2 && i == 2) {
      t = 145.0f;
    } else if (g_faultMode == 3 && i == 0) {
      if (!g_zones[i].hasStuckSnapshot && !isnan(t) && !isnan(h)) {
        g_zones[i].stuckTempC = round1(t);
        g_zones[i].stuckHumidityPct = round1(h);
        g_zones[i].hasStuckSnapshot = true;
      }
      t = g_zones[i].stuckTempC;
      h = g_zones[i].stuckHumidityPct;
      statuses[i] = "stuck";
      zoneAlerts[i] = true;
      alertTriggered = true;
    }

    if (isnan(t) || isnan(h)) {
      offlineFlags[i] = true;
      statuses[i] = "offline";
      zoneAlerts[i] = true;
      alertTriggered = true;
      continue;
    }

    if (t < MIN_PLAUSIBLE_TEMP_C || t > MAX_PLAUSIBLE_TEMP_C ||
        h < MIN_PLAUSIBLE_RH_PCT || h > MAX_PLAUSIBLE_RH_PCT) {
      statuses[i] = "implausible";
      zoneAlerts[i] = true;
      alertTriggered = true;
    } else if (strcmp(statuses[i], "stuck") != 0) {
      statuses[i] = "ok";
      if (t >= WARN_TEMP_C || h >= WARN_HUMIDITY_PCT) {
        zoneAlerts[i] = true;
        alertTriggered = true;
      }
    }

    temps[i]      = t;
    humidities[i] = h;
  }

  float refT = !isnan(temps[1]) ? temps[1] : temps[0];
  float refH = !isnan(humidities[1]) ? humidities[1] : humidities[0];
  float mq135RsR0 = NAN;
  float mq135Ppm = computeMq135CompensatedPpm(mq135Raw, refT, refH, &mq135RsR0);

  if ((!isnan(moistMidPct) && moistMidPct >= WARN_MOISTURE_PCT) ||
      (!isnan(moistLowerPct) && moistLowerPct >= WARN_MOISTURE_PCT) ||
      (!mq135WarmingUp && !isnan(mq135Ppm) && mq135Ppm >= WARN_GAS_PPM)) {
    alertTriggered = true;
  }

  if (!offlineFlags[0] && !offlineFlags[1] && !offlineFlags[2]) {
    if ((temps[1] - temps[0]) > HOTSPOT_DELTA_C && (temps[1] - temps[2]) > HOTSPOT_DELTA_C) {
      zoneAlerts[1] = true;
      alertTriggered = true;
    }
  }

  driveLocalAlerts(alertTriggered, zoneAlerts);

  for (size_t i = 0; i < 3; ++i) {
    emitZoneReading(
        g_zones[i],
        i,
        isoTimestamp,
        offlineFlags[i],
        temps[i],
        humidities[i],
        probeTemps[i],
        moistMidPct,
        moistLowerPct,
        mq135Raw,
        mq135Ppm,
        mq135RsR0,
        mq135WarmingUp,
        statuses[i]);
  }
}
