#include <WiFi.h>
#include <WiFiClient.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <Wire.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <math.h>
#include <string.h>
#include <time.h>

// Backend ingestion URL:
//  - Wokwi Private Gateway (local): "http://host.wokwi.internal:8000/api/readings"
//  - Public Cloudflare Tunnel:      "https://<your-tunnel>.trycloudflare.com/api/readings"
// If no backend tunnel is active, copy the Serial JSON array into Insights -> Wokwi connection.
const char* API_URL        = "http://host.wokwi.internal:8000/api/readings";
const char* DEVICE_API_KEY = "";  // Set if backend DEVICE_API_KEY is enabled
// For HTTPS deployments/tunnels, paste your Root CA PEM here (never disable TLS verification in production).
const char* ROOT_CA_PEM    = "";

// 3x custom SHT31 chips on dual ESP32 I2C buses
// Wire  (SDA=21, SCL=22): sht_u (0x44), sht_m (0x45)
// Wire1 (SDA=32, SCL=33): sht_l (0x44)
const uint8_t SHT31_ADDR_U = 0x44;
const uint8_t SHT31_ADDR_M = 0x45;
const uint8_t SHT31_ADDR_L = 0x44;

// 3x DS18B20 Grain-Core Probes (each with dedicated 4.7k pull-up to 3V3)
OneWire owU(18), owM(19), owL(4);
DallasTemperature probeU(&owU), probeM(&owM), probeL(&owL);

// 2x CO2 Gas Proxy Dials (ADC1 — Wi-Fi safe: GPIO 34, 35)
const int CO2_MID_PIN   = 34;
const int CO2_LOWER_PIN = 35;

// Local Rack Alarm Hardware (digital outputs)
const int LED_PIN    = 25;
const int BUZZER_PIN = 26;

// Fallback UTC epoch if NTP has not synced yet: 2026-12-23T08:18:00Z
static const time_t FALLBACK_EPOCH_UTC = 1798013880UL;

uint32_t seqId = 0;
uint8_t consecutiveHttpFailures = 0;
uint32_t loopCounter = 0;

uint8_t sht31Crc8(uint8_t b0, uint8_t b1) {
  uint8_t crc = 0xFF;
  uint8_t bytes[2] = { b0, b1 };
  for (int i = 0; i < 2; i++) {
    crc ^= bytes[i];
    for (int bit = 0; bit < 8; bit++) {
      if (crc & 0x80) crc = (uint8_t)((crc << 1) ^ 0x31);
      else crc = (uint8_t)(crc << 1);
    }
  }
  return crc;
}

bool readSHT31(const char* label, TwoWire &bus, uint8_t addr, float &tempC, float &humPct) {
  bus.beginTransmission(addr);
  bus.write(0x24);
  bus.write(0x00);
  uint8_t txErr = bus.endTransmission();
  if (txErr != 0) {
    Serial.printf("I2C ERR [%s 0x%02X]: endTransmission=%u\n", label, addr, txErr);
    tempC = NAN;
    humPct = NAN;
    return false;
  }
  delay(20);
  size_t got = bus.requestFrom((int)addr, 6);
  if (got != 6) {
    Serial.printf("I2C ERR [%s 0x%02X]: got %u bytes (expected 6)\n", label, addr, (unsigned)got);
    tempC = NAN;
    humPct = NAN;
    return false;
  }
  uint8_t b[6];
  for (int i = 0; i < 6; i++) b[i] = bus.read();
  if (sht31Crc8(b[0], b[1]) != b[2] || sht31Crc8(b[3], b[4]) != b[5]) {
    Serial.printf("I2C ERR [%s 0x%02X]: CRC mismatch\n", label, addr);
    tempC = NAN;
    humPct = NAN;
    return false;
  }
  uint16_t rawT = ((uint16_t)b[0] << 8) | b[1];
  uint16_t rawH = ((uint16_t)b[3] << 8) | b[4];
  tempC  = -45.0f + 175.0f * ((float)rawT / 65535.0f);
  humPct = 100.0f * ((float)rawH / 65535.0f);
  return true;
}

String getIsoTimestamp() {
  time_t now = time(nullptr);
  if (now < 1700000000L) {
    // Epoch-based UTC fallback prevents Dec-31 / month-end rollover bugs
    now = FALLBACK_EPOCH_UTC + static_cast<time_t>(millis() / 1000UL);
  }
  struct tm tmUtc;
  gmtime_r(&now, &tmUtc);
  char buf[25];
  strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%SZ", &tmUtc);
  return String(buf);
}

String buildReading(const char* zone, const char* sensorId, const String& ts,
                    float t, float h, float coreT, bool hasCo2, float co2) {
  seqId++;
  bool airBad = isnan(t) || isnan(h);

  // Fault isolation: if SHT31 I2C fails (airBad), mark sensor_status="offline" with null fields.
  // If DS18B20 core probe reports a disconnect sentinel (-127C) or out-of-range slider value,
  // emit the numeric probe reading so backend FaultGuard isolates it as DATA_UNAVAILABLE
  // while preserving healthy SHT31 air & CO2 channels, then recovers immediately when restored.
  String tStr   = airBad ? "null" : String(t, 2);
  String hStr   = airBad ? "null" : String(h, 2);
  String pStr   = (airBad || isnan(coreT)) ? "null" : String(coreT, 2);
  String gStr   = (airBad || !hasCo2 || isnan(co2)) ? "null" : String(co2, 1);
  String status = airBad ? "offline" : "ok";

  return String("{") +
    "\"warehouse_id\":\"TS-DEMO-01\"," +
    "\"zone_id\":\"" + zone + "\"," +
    "\"batch_id\":\"PADDY-2026-01\"," +
    "\"sensor_id\":\"" + sensorId + "\"," +
    "\"seq_id\":" + String(seqId) + "," +
    "\"timestamp\":\"" + ts + "\"," +
    "\"temperature_c\":" + tStr + "," +
    "\"humidity_pct\":" + hStr + "," +
    "\"grain_probe_temp_c\":" + pStr + "," +
    "\"gas_proxy_ppm\":" + gStr + "," +
    "\"grain_moisture_measured\":null," +
    "\"source_mode\":\"wokwi_esp32\"," +
    "\"buffered_offline\":false," +
    "\"sensor_status\":\"" + status + "\"" +
  "}";
}

int postPayload(const String& payload, String& responseOut) {
  HTTPClient http;
  http.setConnectTimeout(2500);
  http.setTimeout(5000);
  int code = -1;

  if (strncmp(API_URL, "https://", 8) == 0) {
    if (strlen(ROOT_CA_PEM) == 0) {
      Serial.println("TLS ERR: Set ROOT_CA_PEM before posting to https:// endpoint.");
      return -2;
    }
    WiFiClientSecure secureClient;
    secureClient.setCACert(ROOT_CA_PEM);
    if (http.begin(secureClient, API_URL)) {
      http.addHeader("Content-Type", "application/json");
      if (strlen(DEVICE_API_KEY) > 0) http.addHeader("X-Device-API-Key", DEVICE_API_KEY);
      code = http.POST(payload);
      responseOut = code > 0 ? http.getString() : "";
      http.end();
    }
  } else {
    WiFiClient plainClient;
    if (http.begin(plainClient, API_URL)) {
      http.addHeader("Content-Type", "application/json");
      if (strlen(DEVICE_API_KEY) > 0) http.addHeader("X-Device-API-Key", DEVICE_API_KEY);
      code = http.POST(payload);
      responseOut = code > 0 ? http.getString() : "";
      http.end();
    }
  }
  return code;
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);

  Wire.begin(21, 22);
  Wire1.begin(32, 33);
  delay(20);

  probeU.begin();
  probeM.begin();
  probeL.begin();
  probeU.setResolution(10);
  probeM.setResolution(10);
  probeL.setResolution(10);

  WiFi.begin("Wokwi-GUEST", "", 6);
  Serial.print("Connecting Wokwi WiFi");
  while (WiFi.status() != WL_CONNECTED && millis() < 12000UL) {
    delay(300);
    Serial.print(".");
  }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf(" Connected! IP: %s\n", WiFi.localIP().toString().c_str());
  } else {
    Serial.println(" Continuing in Serial-Bridge mode (no WiFi)");
  }

  if (WiFi.status() == WL_CONNECTED) {
    configTime(0, 0, "pool.ntp.org", "time.nist.gov");
    int tries = 0;
    while (time(nullptr) < 1700000000L && tries < 12) {
      delay(300);
      tries++;
    }
  }
  Serial.println("Clock Ready: " + getIsoTimestamp());

  // Randomize starting seq_id to prevent duplicate collisions after restarts
  seqId = 500000UL + (esp_random() % 400000UL);
}

void loop() {
  float tU, hU, tM, hM, tL, hL;
  readSHT31("U", Wire,  SHT31_ADDR_U, tU, hU);
  readSHT31("M", Wire,  SHT31_ADDR_M, tM, hM);
  readSHT31("L", Wire1, SHT31_ADDR_L, tL, hL);

  probeU.requestTemperatures();
  probeM.requestTemperatures();
  probeL.requestTemperatures();
  float coreU = probeU.getTempCByIndex(0);
  float coreM = probeM.getTempCByIndex(0);
  float coreL = probeL.getTempCByIndex(0);
  if (loopCounter == 0) {
    if (fabsf(coreU - 85.0f) < 0.01f) coreU = NAN;
    if (fabsf(coreM - 85.0f) < 0.01f) coreM = NAN;
    if (fabsf(coreL - 85.0f) < 0.01f) coreL = NAN;
  }

  float co2M = map(analogRead(CO2_MID_PIN),   0, 4095, 400, 2000);
  float co2L = map(analogRead(CO2_LOWER_PIN), 0, 4095, 400, 2000);

  String ts = getIsoTimestamp();
  // Upper bay has no physical CO2 sensor (hasCo2=false -> gas_proxy_ppm: null)
  String payload = "[" +
    buildReading("ZONE-UPPER", "ESP32-WOKWI-SHT31-U", ts, tU, hU, coreU, false, NAN) + "," +
    buildReading("ZONE-MID",   "ESP32-WOKWI-SHT31-M", ts, tM, hM, coreM, true,  co2M) + "," +
    buildReading("ZONE-LOWER", "ESP32-WOKWI-SHT31-L", ts, tL, hL, coreL, true,  co2L) +
  "]";

  Serial.println(payload);
  loopCounter++;

  String resp;
  int code = -1;
  bool isDefaultPrivateGw = (strstr(API_URL, "host.wokwi.internal") != nullptr);
  bool shouldAttemptHttp = (WiFi.status() == WL_CONNECTED) && (strlen(API_URL) > 0) &&
                           (!isDefaultPrivateGw || consecutiveHttpFailures < 2 || (loopCounter % 8 == 0));
  if (shouldAttemptHttp) {
    code = postPayload(payload, resp);
    if (code >= 200 && code < 300) consecutiveHttpFailures = 0;
    else if (consecutiveHttpFailures < 250) consecutiveHttpFailures++;
  }
  Serial.printf("Guardian HTTP %d (Chrome Bridge or Insights -> Wokwi import reads JSON line above)\n", code);

  bool localThresholdOrFault =
      isnan(tU) || isnan(hU) || isnan(tM) || isnan(hM) || isnan(tL) || isnan(hL) ||
      isnan(coreU) || isnan(coreM) || isnan(coreL) ||
      tU >= 35.0f || tM >= 35.0f || tL >= 35.0f ||
      hU >= 75.0f || hM >= 75.0f || hL >= 75.0f ||
      coreU >= 38.0f || coreM >= 38.0f || coreL >= 38.0f ||
      coreU < -10.0f || coreM < -10.0f || coreL < -10.0f ||
      co2M >= 1300.0f || co2L >= 1300.0f;
  // Parse explicit risk_level / buzzer_active JSON fields rather than loose substring matches.
  bool serverAlarm = (resp.indexOf("\"buzzer_active\":true") >= 0 ||
                      resp.indexOf("\"risk_level\":\"HIGH\"") >= 0 ||
                      resp.indexOf("\"risk_level\":\"CRITICAL\"") >= 0 ||
                      resp.indexOf("\"risk_level\":\"DATA_UNAVAILABLE\"") >= 0);
  bool alarm = (code >= 200 && code < 300) ? serverAlarm : localThresholdOrFault;
  digitalWrite(LED_PIN, alarm ? HIGH : LOW);
  if (alarm) tone(BUZZER_PIN, 1000, 400);
  else noTone(BUZZER_PIN);

  delay(4000);
}
