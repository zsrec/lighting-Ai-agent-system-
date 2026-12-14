/*
 * HighTech Team - RoboCraft 2.0.0 (Green Economy & Energy Track)
 * Smart Feeder Pillar Controller (ESP32 Firmware - v2.1 Dual-Circuit Staggered)
 * Architecture: R1, R2, S1, S2, T1, T2 Alternating Circuits (Zero Dark Streets)
 * SECURITY: Do NOT commit real Wi-Fi credentials to GitHub!
 */

#include <WiFi.h>
#include <WebServer.h>
#include <math.h>

const char* WIFI_SSID     = "REPLACE_WITH_LOCAL_WIFI_SSID";
const char* WIFI_PASSWORD = "REPLACE_WITH_LOCAL_WIFI_PASSWORD";

#define SIMULATION_MODE   true
#define RELAY_ACTIVE_LOW  true

const float PROTOTYPE_CURRENT_SCALE = 1.0f;
const float NOMINAL_VOLTAGE_V  = 230.0f;
const float POWER_FACTOR       = 0.95f;
const float KW_CRITICAL_HOSP   = 2.70f;
const float KW_ALL_NIGHT       = 3.15f;
const float KW_HALF_NIGHT      = 3.15f;
const float BASELINE_POWER_KW  = 9.00f;
const float TARIFF_JOD_PER_KWH = 0.14f;
const float CO2_KG_PER_KWH     = 0.50f;
const float MAX_PHASE_CURRENT_A = 16.0f;
const float MAX_IMBALANCE_PCT   = 15.0f;

const int PIN_CURR_R        = 36;
const int PIN_CURR_S        = 39;
const int PIN_CURR_T        = 34;
const int PIN_VOLT_SENSOR   = 35;
const int PIN_LDR_SENSOR    = 32;

const int PIN_RELAY_CRIT    = 25;
const int PIN_RELAY_ALL_N   = 26;
const int PIN_RELAY_HALF_N  = 27;
const int PIN_RELAY_ALARM   = 16;
const int PIN_MANUAL_OVR    = 17;

const float ADC_VREF             = 3.3f;
const float ADC_MAX_COUNT        = 4095.0f;
const float VOLTAGE_DIVIDER_GAIN = (10.0f + 15.0f) / 15.0f;
const float ACS712_ZERO_V        = 2.5f;
const float ACS712_SENSITIVITY   = 0.185f;

struct FeederState {
  float iR, iS, iT, vPhase;
  float pR, pS, pT, pTotalKw, imbalancePct;
  int   ldrRaw;
  bool  isNight, relayCritical, relayAllNight, relayHalfNight, alarmActive, manualOverride;
  double energyConsumedKwh, energyBaselineKwh, energySavedKwh, moneySavedJod, co2SavedKg;
  char lastEvent[112];
};

FeederState state;
WebServer server(80);
unsigned long lastSampleMs = 0;
const unsigned long SAMPLE_INTERVAL_MS = 2000;

void setRelay(int pin, bool turnOn) {
  digitalWrite(pin, RELAY_ACTIVE_LOW ? (turnOn ? LOW : HIGH) : (turnOn ? HIGH : LOW));
}

void applyRelays() {
  if (state.manualOverride) {
    state.relayCritical  = true;
    state.relayAllNight  = true;
    state.relayHalfNight = true;
  }
  if (state.isNight && !state.relayCritical) {
    state.relayCritical = true;
    snprintf(state.lastEvent, sizeof(state.lastEvent), "HOSPITAL_VETO_403");
  }
  if (state.isNight && !state.relayAllNight && !state.relayHalfNight) {
    state.relayAllNight = true;
    snprintf(state.lastEvent, sizeof(state.lastEvent), "ZERO_BLACKOUT_403");
  }
  setRelay(PIN_RELAY_CRIT,   state.relayCritical);
  setRelay(PIN_RELAY_ALL_N,  state.relayAllNight);
  setRelay(PIN_RELAY_HALF_N, state.relayHalfNight);
  setRelay(PIN_RELAY_ALARM,  state.alarmActive);
}

float readCurrentAmps(int adcPin) {
  const int samples = 200;
  float sumSq = 0.0f;
  for (int i = 0; i < samples; i++) {
    float vPin = (analogRead(adcPin) / ADC_MAX_COUNT) * ADC_VREF;
    float currentInst = ((vPin * VOLTAGE_DIVIDER_GAIN) - ACS712_ZERO_V) / ACS712_SENSITIVITY;
    sumSq += currentInst * currentInst;
    delayMicroseconds(200);
  }
  float iRms = sqrtf(sumSq / samples);
  return (iRms < 0.08f ? 0.0f : iRms) * PROTOTYPE_CURRENT_SCALE;
}

void updateMeasurementsAndMath() {
  state.manualOverride = (digitalRead(PIN_MANUAL_OVR) == LOW);
  if (SIMULATION_MODE) {
    state.isNight = true;
    state.ldrRaw  = 450;
    state.vPhase  = NOMINAL_VOLTAGE_V;
    float activeKw = (state.relayCritical  ? KW_CRITICAL_HOSP : 0.0f) +
                     (state.relayAllNight  ? KW_ALL_NIGHT     : 0.0f) +
                     (state.relayHalfNight ? KW_HALF_NIGHT    : 0.0f);
    float baseI = (activeKw * 1000.0f / 3.0f) / (state.vPhase * POWER_FACTOR);
    state.iR = baseI * (1.00f + random(-15, 16) / 1000.0f);
    state.iS = baseI * (1.00f + random(-15, 16) / 1000.0f);
    state.iT = baseI * (1.00f + random(-15, 16) / 1000.0f);
  } else {
    state.ldrRaw  = analogRead(PIN_LDR_SENSOR);
    state.isNight = (state.ldrRaw < 1500);
    state.vPhase  = NOMINAL_VOLTAGE_V;
    state.iR = readCurrentAmps(PIN_CURR_R);
    state.iS = readCurrentAmps(PIN_CURR_S);
    state.iT = readCurrentAmps(PIN_CURR_T);
  }

  state.pR = (state.vPhase * state.iR * POWER_FACTOR) / 1000.0f;
  state.pS = (state.vPhase * state.iS * POWER_FACTOR) / 1000.0f;
  state.pT = (state.vPhase * state.iT * POWER_FACTOR) / 1000.0f;
  state.pTotalKw = state.pR + state.pS + state.pT;

  float iAvg = (state.iR + state.iS + state.iT) / 3.0f;
  if (iAvg > 0.1f) {
    float maxDev = fmaxf(fabsf(state.iR - iAvg), fmaxf(fabsf(state.iS - iAvg), fabsf(state.iT - iAvg)));
    state.imbalancePct = (maxDev / iAvg) * 100.0f;
  } else {
    state.imbalancePct = 0.0f;
  }

  bool overCurrent = (state.iR > MAX_PHASE_CURRENT_A || state.iS > MAX_PHASE_CURRENT_A || state.iT > MAX_PHASE_CURRENT_A);
  bool highImbalance = (state.imbalancePct > MAX_IMBALANCE_PCT);

  if (overCurrent) {
    state.alarmActive = true;
    if (state.relayHalfNight) {
      state.relayHalfNight = false;
      snprintf(state.lastEvent, sizeof(state.lastEvent), "AUTO_SHED_OVERCURRENT_16A");
    }
  } else if (highImbalance) {
    state.alarmActive = true;
    snprintf(state.lastEvent, sizeof(state.lastEvent), "PHASE_IMBALANCE_GT_15PCT");
  } else {
    state.alarmActive = false;
  }

  double dtHours = (double)SAMPLE_INTERVAL_MS / 3600000.0;
  if (state.isNight && !overCurrent && !highImbalance && !state.relayHalfNight) {
    state.energyConsumedKwh += state.pTotalKw * dtHours;
    state.energyBaselineKwh += BASELINE_POWER_KW * dtHours;
    state.energySavedKwh     = fmax(0.0, state.energyBaselineKwh - state.energyConsumedKwh);
    state.moneySavedJod      = state.energySavedKwh * TARIFF_JOD_PER_KWH;
    state.co2SavedKg         = state.energySavedKwh * CO2_KG_PER_KWH;
  }
  applyRelays();
}

void buildTelemetryJson(char* buf, size_t len) {
  snprintf(buf, len,
    "{\"mode\":\"DUAL_CIRCUIT_STAGGERED\","
    "\"v_phase\":%.1f,\"i_r\":%.2f,\"i_s\":%.2f,\"i_t\":%.2f,"
    "\"p_r_kw\":%.2f,\"p_s_kw\":%.2f,\"p_t_kw\":%.2f,\"p_total_kw\":%.2f,"
    "\"imbalance_pct\":%.2f,\"is_night\":%s,\"manual_override\":%s,\"alarm\":%s,"
    "\"relays\":{\"critical_hospital\":%d,\"all_night_circuit\":%d,\"half_night_circuit\":%d},"
    "\"savings\":{\"kwh\":%.4f,\"jod\":%.4f,\"co2_kg\":%.4f},"
    "\"last_event\":\"%s\"}",
    state.vPhase, state.iR, state.iS, state.iT,
    state.pR, state.pS, state.pT, state.pTotalKw,
    state.imbalancePct,
    state.isNight ? "true" : "false",
    state.manualOverride ? "true" : "false",
    state.alarmActive ? "true" : "false",
    state.relayCritical ? 1 : 0, state.relayAllNight ? 1 : 0, state.relayHalfNight ? 1 : 0,
    state.energySavedKwh, state.moneySavedJod, state.co2SavedKg,
    state.lastEvent
  );
}

void handleGetTelemetry() {
  char json[640];
  buildTelemetryJson(json, sizeof(json));
  server.sendHeader("Access-Control-Allow-Origin", "*");
  server.send(200, "application/json", json);
}

void handlePostControl() {
  bool vetoTriggered = false;
  bool reqCrit  = server.hasArg("critical_hospital")  ? (server.arg("critical_hospital").toInt() == 1)  : state.relayCritical;
  bool reqAllN  = server.hasArg("all_night_circuit")  ? (server.arg("all_night_circuit").toInt() == 1)  : state.relayAllNight;
  bool reqHalfN = server.hasArg("half_night_circuit") ? (server.arg("half_night_circuit").toInt() == 1) : state.relayHalfNight;

  if (state.isNight && !reqCrit) {
    vetoTriggered = true;
    snprintf(state.lastEvent, sizeof(state.lastEvent), "HOSPITAL_VETO_403");
  } else if (state.isNight && !reqAllN && !reqHalfN) {
    vetoTriggered = true;
    snprintf(state.lastEvent, sizeof(state.lastEvent), "ZERO_BLACKOUT_403");
  } else {
    state.relayCritical  = reqCrit;
    state.relayAllNight  = reqAllN;
    state.relayHalfNight = reqHalfN;
    snprintf(state.lastEvent, sizeof(state.lastEvent),
             state.relayHalfNight ? "AI_CMD_FULL_100PCT" : "AI_CMD_STAGGERED_50PCT");
  }
  applyRelays();
  char json[640];
  buildTelemetryJson(json, sizeof(json));
  server.sendHeader("Access-Control-Allow-Origin", "*");
  server.send(vetoTriggered ? 403 : 200, "application/json", json);
}

void handleEmergencyBoost() {
  state.relayCritical  = true;
  state.relayAllNight  = true;
  state.relayHalfNight = true;
  snprintf(state.lastEvent, sizeof(state.lastEvent), "EMERGENCY_BOOST_100PCT");
  applyRelays();
  char json[640];
  buildTelemetryJson(json, sizeof(json));
  server.sendHeader("Access-Control-Allow-Origin", "*");
  server.send(200, "application/json", json);
}

void handleSerialCommands() {
  if (!Serial.available()) return;
  String cmd = Serial.readStringUntil('\n');
  cmd.trim();
  if (cmd == "C0")      snprintf(state.lastEvent, sizeof(state.lastEvent), "HOSPITAL_VETO_403");
  else if (cmd == "A0") snprintf(state.lastEvent, sizeof(state.lastEvent), state.relayHalfNight ? "CMD_ALL_NIGHT_OFF" : "ZERO_BLACKOUT_403");
  else if (cmd == "H0") { state.relayHalfNight = false; snprintf(state.lastEvent, sizeof(state.lastEvent), "CMD_STAGGERED_50PCT"); }
  else if (cmd == "H1") { state.relayHalfNight = true;  snprintf(state.lastEvent, sizeof(state.lastEvent), "CMD_FULL_100PCT"); }
  else if (cmd == "E1") { state.relayCritical = state.relayAllNight = state.relayHalfNight = true; snprintf(state.lastEvent, sizeof(state.lastEvent), "EMERGENCY_BOOST_100PCT"); }
  applyRelays();
}

void setup() {
  Serial.begin(115200);
  analogReadResolution(12);
  pinMode(PIN_RELAY_CRIT, OUTPUT);
  pinMode(PIN_RELAY_ALL_N, OUTPUT);
  pinMode(PIN_RELAY_HALF_N, OUTPUT);
  pinMode(PIN_RELAY_ALARM, OUTPUT);
  pinMode(PIN_MANUAL_OVR, INPUT_PULLUP);

  state.relayCritical = state.relayAllNight = state.relayHalfNight = true;
  state.alarmActive = false;
  snprintf(state.lastEvent, sizeof(state.lastEvent), "SYSTEM_BOOT_OK_DUAL_CIRCUIT");
  applyRelays();

  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  int retries = 0;
  while (WiFi.status() != WL_CONNECTED && retries < 20) { delay(500); retries++; }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("\nESP32 IP: "); Serial.println(WiFi.localIP());
    server.on("/api/telemetry",       HTTP_GET,  handleGetTelemetry);
    server.on("/api/control",         HTTP_POST, handlePostControl);
    server.on("/api/emergency_boost", HTTP_POST, handleEmergencyBoost);
    server.begin();
  }
}

void loop() {
  if (WiFi.status() == WL_CONNECTED) server.handleClient();
  handleSerialCommands();
  if (millis() - lastSampleMs >= SAMPLE_INTERVAL_MS) {
    lastSampleMs = millis();
    updateMeasurementsAndMath();
    char json[640];
    buildTelemetryJson(json, sizeof(json));
    Serial.println(json);
  }
}
