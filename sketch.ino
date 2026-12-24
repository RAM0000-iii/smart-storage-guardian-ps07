#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <Wire.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <time.h>

// Smart Storage Guardian | serial simulation, no remote uploads
// 3x custom SHT31 chips on dual ESP32 I2C buses
// Wire  (SDA=21, SCL=22): sht_u (0x44), sht_m (0x45)
// Wire1 (SDA=32, SCL=33): sht_l (0x44)
const uint8_t SHT31_ADDR_U = 0x44;
const uint8_t SHT31_ADDR_M = 0x45;
const uint8_t SHT31_ADDR_L = 0x44;

// 3x DS18B20 Grain-Core Probes (each with 4.7k pull-up to 3V3)
OneWire owU(18), owM(19), owL(4);
DallasTemperature probeU(&owU), probeM(&owM), probeL(&owL);

// 2x CO2 Gas Proxy Dials (ADC1 — Wi-Fi safe)
const int CO2_MID_PIN   = 34;
const int CO2_LOWER_PIN = 35;

// Local Rack Alarm Hardware
const int LED_PIN    = 25;
const int BUZZER_PIN = 26;

uint32_t seqId = 0;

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
  if (now >= 1700000000) {
    struct tm tmUtc;
    gmtime_r(&now, &tmUtc);
    char buf[25];
    strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%SZ", &tmUtc);
    return String(buf);
  }
  return String("UNSYNCED");
}

String buildReading(const char* zone, const char* sensorId, const String& ts,
                    float t, float h, float coreT, float co2) {
  seqId++;
  bool airBad  = isnan(t) || isnan(h);
  bool coreBad = isnan(coreT) || coreT < -50.0f;
  String tStr   = airBad  ? "null" : String(t, 2);
  String hStr   = airBad  ? "null" : String(h, 2);
  String pStr   = coreBad ? "null" : String(coreT, 2);
  String status = (airBad || coreBad) ? "offline" : "ok";

  if(airBad||coreBad){tStr="null";hStr="null";pStr="null";}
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
    "\"gas_proxy_ppm\":" + String(co2, 1) + "," +
    "\"source_mode\":\"wokwi_esp32\"," +
    "\"sensor_status\":\"" + status + "\"" +
  "}";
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
  while (WiFi.status() != WL_CONNECTED && millis()<12000) {
    delay(300);
    Serial.print(".");
  }
  Serial.printf(" Connected! IP: %s\n", WiFi.localIP().toString().c_str());

  configTime(0, 0, "pool.ntp.org", "time.nist.gov");
  int tries = 0;
  while (time(nullptr) < 1700000000 && tries < 12) {
    delay(300);
    tries++;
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

  float co2M = map(analogRead(CO2_MID_PIN),   0, 4095, 400, 2000);
  float co2L = map(analogRead(CO2_LOWER_PIN), 0, 4095, 400, 2000);

  String ts = getIsoTimestamp();
  String payload = "[" +
    buildReading("ZONE-UPPER", "ESP32-WOKWI-SHT31-U", ts, tU, hU, coreU, 420.0f) + "," +
    buildReading("ZONE-MID",   "ESP32-WOKWI-SHT31-M", ts, tM, hM, coreM, co2M)   + "," +
    buildReading("ZONE-LOWER", "ESP32-WOKWI-SHT31-L", ts, tL, hL, coreL, co2L)   +
  "]";

  Serial.println(payload);
  bool alarm = tU>=35 || tM>=35 || tL>=35 || hU>=75 || hM>=75 || hL>=75 || coreU>=35 || coreM>=35 || coreL>=35;
  Serial.println(alarm ? "LOCAL THRESHOLD ALERT" : "Frame sent to serial monitor");
  digitalWrite(LED_PIN, alarm ? HIGH : LOW);
  if (alarm) digitalWrite(BUZZER_PIN, LOW);
  else noTone(BUZZER_PIN);

  delay(4000);
}