/*
 * Smart Storage Guardian (AICUXORA 2027 — Agriculture Track PS-07)
 * 8-Sensor ESP32 HTTP Telemetry Node + Capacitive Moisture + Calibrated MQ135 Sketch
 *
 * Physical 8-Sensor ESP32 Pinout:
 *  - DHT22 x2: GPIO 16 (ZONE-UPPER), GPIO 17 (ZONE-MID)
 *  - DS18B20 x3 (1-Wire bus): GPIO 4 (Upper=0, Mid=1, Lower=2 grain probes)
 *  - Capacitive Grain Moisture x2 (ADC1): GPIO 34 (Mid), GPIO 35 (Lower)
 *  - MQ135 Gas Sensor (ADC1): GPIO 32 (AOUT), GPIO 33 (DOUT)
 *  - Local outputs: SSD1306 OLED (GPIO 21/22), Buzzer (GPIO 25),
 *    LEDs (GPIO 26 Upper / GPIO 27 Mid / GPIO 14 Lower), Exhaust Relay (GPIO 13)
 */

#include <WiFi.h>
#include <HTTPClient.h>
#include <DHTesp.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <ArduinoJson.h>
#include <Wire.h>
#include <math.h>
#include <time.h>

const char* WIFI_SSID      = "YOUR_GODOWN_WIFI";
const char* WIFI_PASSWORD  = "YOUR_WIFI_PASSWORD";
const char* API_ENDPOINT   = "http://192.168.1.50:8000/api/device/readings";
const char* DEVICE_API_KEY = "YOUR_DEVICE_API_KEY";
const char* WAREHOUSE_ID   = "TS-DEMO-01";
const char* BATCH_ID       = "PADDY-2026-01";

#define DHT_TYPE          DHT22
#define PIN_PROBE_1W      4
#define PIN_DHT_UPPER     16
#define PIN_DHT_MID       17
#define PIN_MOIST_MID     34
#define PIN_MOIST_LOWER   35
#define PIN_MQ135_AOUT    32
#define PIN_MQ135_DOUT    33
#define PIN_OLED_SDA      21
#define PIN_OLED_SCL      22
#define PIN_BUZZER        25
#define PIN_LED_UPPER     26
#define PIN_LED_MID       27
#define PIN_LED_LOWER     14
#define PIN_EXHAUST_RELAY 13

DHTesp dhtUpper;
DHTesp dhtMid;
OneWire oneWire(PIN_PROBE_1W);
DallasTemperature grainProbes(&oneWire);

uint32_t seqCounter = 1;
unsigned long bootMs = 0;
int mqRing[5] = {0};
size_t mqIdx = 0, mqCount = 0;

float calibrateMoisturePct(int rawAdc) {
  if (rawAdc <= 80 || rawAdc >= 4050) return NAN;
  float norm = (3250.0f - static_cast<float>(rawAdc)) / (3250.0f - 1280.0f);
  norm = constrain(norm, 0.0f, 1.15f);
  float mc = 8.5f + (25.5f - 8.5f) * powf(norm, 1.08f);
  return roundf(constrain(mc, 5.0f, 38.0f) * 100.0f) / 100.0f;
}

float calibrateMq135Ppm(int rawAdc, float tempC, float rhPct) {
  if (rawAdc <= 15 || rawAdc >= 4085) return NAN;
  mqRing[mqIdx] = rawAdc;
  mqIdx = (mqIdx + 1) % 5;
  if (mqCount < 5) mqCount++;
  long sum = 0;
  for (size_t i = 0; i < mqCount; ++i) sum += mqRing[i];
  float filt = static_cast<float>(sum) / static_cast<float>(mqCount);
  float vOut = (filt / 4095.0f) * 3.3f;
  if (vOut <= 0.01f || vOut >= 3.29f) return NAN;
  float rs = 10.0f * ((3.3f - vOut) / vOut);
  float t = isnan(tempC) ? 25.0f : constrain(tempC, -10.0f, 60.0f);
  float h = isnan(rhPct) ? 60.0f : constrain(rhPct, 10.0f, 98.0f);
  float corr = constrain(0.00035f * t * t - 0.02718f * t + 1.39538f - (h - 33.0f) * 0.0018f, 0.55f, 1.65f);
  float ratio = max(0.08f, (rs / corr) / 76.63f);
  float ppm = constrain(400.0f + 116.6020682f * powf(ratio, -2.769034857f), 350.0f, 9999.0f);
  return roundf(ppm * 10.0f) / 10.0f;
}

void applyHardwareTwin(JsonObject twin) {
  String lu = twin["led_u"] | "GREEN";
  String lm = twin["led_m"] | "GREEN";
  String ll = twin["led_l"] | "GREEN";
  bool buz  = twin["buzzer_active"] | false;
  digitalWrite(PIN_LED_UPPER, lu != "GREEN" ? HIGH : LOW);
  digitalWrite(PIN_LED_MID,   lm != "GREEN" ? HIGH : LOW);
  digitalWrite(PIN_LED_LOWER, ll != "GREEN" ? HIGH : LOW);
  digitalWrite(PIN_BUZZER, buz ? HIGH : LOW);
  digitalWrite(PIN_EXHAUST_RELAY, (lu == "RED" || lm == "RED" || ll == "RED") ? HIGH : LOW);
}

String getUtcIsoTimestamp() {
  time_t nowSec = time(nullptr);
  if (nowSec < 1700000000L) {
    nowSec = static_cast<time_t>(1798013880UL + (millis() / 1000UL));
  }
  struct tm timeinfo;
  gmtime_r(&nowSec, &timeinfo);
  char buf[25];
  strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%SZ", &timeinfo);
  return String(buf);
}

void appendZoneFrame(
  JsonArray arr, const char* zoneId, const char* sensorId, size_t zoneIdx,
  float tempC, float rhPct, float probeTempC,
  float moistMid, float moistLower, int mqRaw, float mqPpm, bool warmingUp, const String& ts
) {
  JsonObject obj = arr.add<JsonObject>();
  bool offline = isnan(tempC) || isnan(rhPct);

  obj["seq_id"]           = seqCounter;
  obj["warehouse_id"]     = WAREHOUSE_ID;
  obj["zone_id"]          = zoneId;
  obj["batch_id"]         = BATCH_ID;
  obj["sensor_id"]        = sensorId;
  obj["timestamp"]        = ts;
  obj["source_mode"]      = "esp32_hardware";
  obj["buffered_offline"] = false;

  if (offline) {
    obj["temperature_c"]           = nullptr;
    obj["humidity_pct"]            = nullptr;
    obj["grain_probe_temp_c"]      = nullptr;
    obj["gas_proxy_ppm"]           = nullptr;
    obj["grain_moisture_measured"] = nullptr;
    obj["sensor_status"]           = "offline";
  } else {
    obj["temperature_c"] = roundf(tempC * 100.0f) / 100.0f;
    obj["humidity_pct"]  = roundf(rhPct * 100.0f) / 100.0f;
    if (!isnan(probeTempC) && probeTempC >= -20.0f && probeTempC <= 85.0f) {
      obj["grain_probe_temp_c"] = roundf(probeTempC * 100.0f) / 100.0f;
    } else {
      obj["grain_probe_temp_c"] = nullptr;
    }
    if (!warmingUp && !isnan(mqPpm)) {
      obj["gas_proxy_ppm"] = mqPpm;
      obj["mq135_ppm"]     = mqPpm;
    } else {
      obj["gas_proxy_ppm"] = nullptr;
      obj["mq135_ppm"]     = nullptr;
    }
    float zMoist = (zoneIdx == 1) ? moistMid : ((zoneIdx == 2) ? moistLower : NAN);
    obj["grain_moisture_measured"] = !isnan(zMoist) ? zMoist : nullptr;
    obj["sensor_status"] = (tempC < -20.0f || tempC > 85.0f || rhPct < 0.0f || rhPct > 100.0f) ? "implausible" : "ok";
  }

  if (mqRaw > 15 && mqRaw < 4085) obj["mq135_raw"] = mqRaw;
  if (!isnan(moistMid)) obj["moisture_mid"] = moistMid;
  if (!isnan(moistLower)) obj["moisture_lower"] = moistLower;
  JsonObject health = obj["sensor_health"].to<JsonObject>();
  health["mq135_warming_up"] = warmingUp;
  health["mq135_dout"] = digitalRead(PIN_MQ135_DOUT);
}

void setup() {
  Serial.begin(115200);
  bootMs = millis();
  analogReadResolution(12);
  dhtUpper.setup(PIN_DHT_UPPER, DHTesp::DHT22);
  dhtMid.setup(PIN_DHT_MID, DHTesp::DHT22);
  grainProbes.begin();
  Wire.begin(PIN_OLED_SDA, PIN_OLED_SCL);

  int outPins[] = {PIN_LED_UPPER, PIN_LED_MID, PIN_LED_LOWER, PIN_BUZZER, PIN_EXHAUST_RELAY};
  for (int p : outPins) pinMode(p, OUTPUT);
  pinMode(PIN_MQ135_DOUT, INPUT);

  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  while (WiFi.status() != WL_CONNECTED) { delay(500); Serial.print("."); }
  Serial.println("\nWiFi connected.");
  configTime(0, 0, "pool.ntp.org", "time.nist.gov");
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) { WiFi.reconnect(); delay(3000); return; }

  TempAndHumidity thU = dhtUpper.getTempAndHumidity();
  TempAndHumidity thM = dhtMid.getTempAndHumidity();
  float tU = thU.temperature, hU = thU.humidity;
  float tM = thM.temperature, hM = thM.humidity;
  grainProbes.requestTemperatures();
  float pU = grainProbes.getTempCByIndex(0);
  float pM = grainProbes.getTempCByIndex(1);
  float pL = grainProbes.getTempCByIndex(2);
  // Never mask a disconnected lower DS18B20 (-127 C) by silently copying tM; emit NAN -> offline fault guard.
  float tL = (pL > -50.0f && pL <= 85.0f) ? pL : NAN;
  float hL = hM;

  float moistMid   = calibrateMoisturePct(analogRead(PIN_MOIST_MID));
  float moistLower = calibrateMoisturePct(analogRead(PIN_MOIST_LOWER));
  int mqRaw        = analogRead(PIN_MQ135_AOUT);
  bool warmingUp   = (millis() - bootMs) < 20000UL;
  float mqPpm      = calibrateMq135Ppm(mqRaw, tM, hM);
  String ts        = getUtcIsoTimestamp();

  JsonDocument doc;
  JsonArray arr = doc.to<JsonArray>();
  appendZoneFrame(arr, "ZONE-UPPER", "ESP32-HW-U1", 0, tU, hU, pU, moistMid, moistLower, mqRaw, mqPpm, warmingUp, ts);
  appendZoneFrame(arr, "ZONE-MID",   "ESP32-HW-M1", 1, tM, hM, pM, moistMid, moistLower, mqRaw, mqPpm, warmingUp, ts);
  appendZoneFrame(arr, "ZONE-LOWER", "ESP32-HW-L1", 2, tL, hL, pL, moistMid, moistLower, mqRaw, mqPpm, warmingUp, ts);

  String body;
  serializeJson(doc, body);

  HTTPClient http;
  http.begin(API_ENDPOINT);
  http.addHeader("Content-Type", "application/json");
  if (strlen(DEVICE_API_KEY) > 0) http.addHeader("X-Device-API-Key", DEVICE_API_KEY);

  int httpCode = http.POST(body);
  if (httpCode > 0 && httpCode < 300) {
    JsonDocument respDoc;
    if (deserializeJson(respDoc, http.getString()) == DeserializationError::Ok) {
      JsonArray results = respDoc["results"];
      if (results.size() > 0) {
        JsonObject twin = results[results.size() - 1]["risk"]["hardware_twin"];
        if (!twin.isNull()) applyHardwareTwin(twin);
      }
    }
    seqCounter++;
  } else {
    Serial.printf("POST failed (HTTP %d)\n", httpCode);
  }
  http.end();
  delay(10000);
}
