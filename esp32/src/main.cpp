// ESP32 field controller: lamps + route board. NOT compiled by the author (no toolchain available) - the safety core in
// signal_guard.cpp and board_frame.cpp are tested on a PC (test/host_test.cpp). Expect small API fixes when you build.
//
// ---------------------------------------------------------------------------------------------------------
// THREADING (HUB12 builds only) - read this if the board ever looks distorted
// ---------------------------------------------------------------------------------------------------------
// HUB12 (display_hub12.cpp) has no DMA refreshing the panel in the background like HUB75 does: its
// Display::pump() must be called very frequently or the row multiplexing falls behind and the image
// tears/smears ("distorted"), not corrupted data. Wi-Fi and MQTT are not fast enough to share a loop with
// that - mqtt.connect() alone can block for seconds - so for USE_HUB12 builds, all of the networking runs on
// its own FreeRTOS task ("netTask") pinned to ESP32's other core, and loop() (which Arduino already runs as
// a task on core 1) does almost nothing but disp->pump(). The two sides share a few pieces of data (the
// board bitmap, the countdown, ...), protected by a mutex so one side never reads the other's data
// half-written. HUB75 (DMA-driven) and the serial stub don't need any of this, so they keep the original
// single-loop design - see the #ifdef USE_HUB12 blocks below.
// ---------------------------------------------------------------------------------------------------------
#include <Arduino.h>
#include <ArduinoJson.h>
#include <Preferences.h>
#include <PubSubClient.h>
#include <WiFi.h>
#include <esp_task_wdt.h>
#include <mbedtls/base64.h>
#ifdef USE_HUB12
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#endif
#include "board_frame.h"
#include "config.h"
#include "display.h"
#include "signal_guard.h"

using namespace tl;

static WiFiClient net;
static PubSubClient mqtt(net);
static Supervisor sup;                    // touched only by networkTick() - on HUB12 builds that means netTask only
static Display* disp;
static Preferences prefs;
static uint32_t lastMqttTry = 0, lastWifiTry = 0, lastDisp = 0;
static char T_CMD[80], T_CFG[80], T_STATUS[80], T_FRAME[80];
static uint8_t packedBuf[board::W * board::H / 2];
static bool cfgMismatch = false;

// ---- state read by loop()'s display update; on HUB12 builds this crosses tasks, so it's mutex-protected
// (harmless overhead on the other builds, where only one task ever touches it) ----
#ifdef USE_HUB12
static SemaphoreHandle_t stateMux;
#define LOCK() xSemaphoreTake(stateMux, portMAX_DELAY)
#define UNLOCK() xSemaphoreGive(stateMux)
#else
#define LOCK()
#define UNLOCK()
#endif
static board::Frame sharedFrame;
static uint32_t sharedFrameVer = 0;
static int sharedLevel = 0, sharedClockBaseMin = -1;
static bool sharedEmergency = false, sharedFallback = true;
static uint8_t sharedAspect = 0;
static uint32_t sharedClockBaseMs = 0, sharedLastCmdMs = 0;
static float sharedRemaining = -1;
static bool sharedHaveRemaining = false;

static inline void lamp(int pin, bool on) { digitalWrite(pin, (on != (LAMP_ACTIVE_LOW != 0)) ? HIGH : LOW); }

static void writeLamps() {
  for (int g = 0; g < sup.groups() && g < 2; g++) {
    Aspect a = sup.actual(g);
    for (int k = 0; k < 3; k++) if (k != (int)a) lamp(LAMP_PINS[g][k], false);   // break before make
    lamp(LAMP_PINS[g][(int)a], true);                                              // Aspect enum order = R,Y,G = pin order
  }
}

static Aspect parseAspect(const char* s) {
  if (!s) return RED;
  if (!strcmp(s, "GREEN")) return GREEN;
  if (!strcmp(s, "YELLOW")) return YELLOW;
  return RED;
}

static bool applyConfig(JsonDocument& d, bool first) {
  Config c = Config::defaults();
  int n = d["groups"].size();
  if (n < 1 || n > MAX_GROUPS || n > 2) return false;            // LAMP_PINS has 2 groups; extend config.h for more
  c.nGroups = n;
  for (int i = 0; i < MAX_GROUPS; i++) for (int j = 0; j < MAX_GROUPS; j++) c.conflict[i][j] = false;
  for (JsonArrayConst p : d["conflicts"].as<JsonArrayConst>()) { int a = p[0], b = p[1]; if (a < MAX_GROUPS && b < MAX_GROUPS) c.conflict[a][b] = c.conflict[b][a] = true; }
  c.nPhases = 0;
  for (JsonObjectConst ph : d["plan"].as<JsonArrayConst>()) {
    if (c.nPhases >= MAX_PHASES) break;
    uint8_t mask = 0; for (int g : ph["green"].as<JsonArrayConst>()) mask |= 1 << g;
    c.plan[c.nPhases++] = Phase(mask, (uint32_t)(ph["green_s"].as<float>() * 1000), (uint32_t)(ph["yellow_s"].as<float>() * 1000), (uint32_t)(ph["all_red_s"].as<float>() * 1000));
  }
  if (d["min_yellow_s"].is<float>()) c.minYellowMs = max<uint32_t>(3000, d["min_yellow_s"].as<float>() * 1000);   // never below 3 s
  if (d["min_all_red_s"].is<float>()) c.minAllRedMs = max<uint32_t>(1000, d["min_all_red_s"].as<float>() * 1000);
  if (d["timeout_s"].is<float>()) c.timeoutMs = d["timeout_s"].as<float>() * 1000;
  if (first) sup.begin(c, millis()); else sup.reconfigure(c);
  return true;
}

// Runs wherever networkTick() runs (netTask on HUB12 builds, loop() otherwise) - always single-threaded with
// the rest of that function, so only the fields loop()'s display update also reads need the lock.
static void onMessage(char* topic, byte* payload, unsigned int len) {
  JsonDocument doc;
  if (deserializeJson(doc, payload, len)) return;
  if (!strcmp(topic, T_CMD)) {
    JsonArrayConst g = doc["signal"]["groups"];
    if (g.isNull() || (int)g.size() != sup.groups()) return;
    Aspect want[MAX_GROUPS]; int i = 0;
    for (JsonVariantConst v : g) if (i < MAX_GROUPS) want[i++] = parseAspect(v.as<const char*>());
    sup.onServer(want, millis());
    LOCK();
    sharedLastCmdMs = millis();
    if (!doc["display"].isNull()) {
      sharedLevel = doc["display"]["level"] | 0;
      sharedEmergency = doc["display"]["emergency"] | false;
      sharedClockBaseMin = doc["display"]["clock_min"] | -1;
      sharedClockBaseMs = millis();
    }
    sharedHaveRemaining = !doc["signal"]["remaining"].isNull();
    sharedRemaining = sharedHaveRemaining ? doc["signal"]["remaining"].as<float>() : -1;
    UNLOCK();
  } else if (!strcmp(topic, T_CFG)) {
    cfgMismatch = !applyConfig(doc, false);
    if (!cfgMismatch) { String s; serializeJson(doc, s); prefs.putString("cfg", s); }   // keep the fallback plan across reboots
  } else if (!strcmp(topic, T_FRAME)) {
    const char* b64 = doc["data"];
    size_t olen = 0;
    static board::Frame decoded;
    if (b64 && mbedtls_base64_decode(packedBuf, sizeof(packedBuf), &olen, (const unsigned char*)b64, strlen(b64)) == 0 && board::unpack(packedBuf, olen, decoded)) {
      uint32_t ver = doc["ver"] | (sharedFrameVer + 1);
      LOCK();
      sharedFrame = decoded;
      sharedFrameVer = ver;
      UNLOCK();
    }
  }
}

static void connectNetwork() {
  uint32_t now = millis();
  if (WiFi.status() != WL_CONNECTED) {
    if (now - lastWifiTry > 10000) { lastWifiTry = now; WiFi.disconnect(); WiFi.begin(WIFI_SSID, WIFI_PASSWORD); }
    return;
  }
  if (!mqtt.connected() && now - lastMqttTry > 5000) {
    lastMqttTry = now;
    String id = String(DEVICE_ID) + "-" + String((uint32_t)ESP.getEfuseMac(), HEX);
    if (mqtt.connect(id.c_str(), MQTT_USER[0] ? MQTT_USER : nullptr, MQTT_USER[0] ? MQTT_PASSWORD : nullptr, T_STATUS, 1, true, "{\"online\":false}")) {
      mqtt.subscribe(T_CMD); mqtt.subscribe(T_CFG); mqtt.subscribe(T_FRAME);
    }
  }
}

static void publishStatus() {
  static uint32_t lastStatusMs = 0;
  if (!mqtt.connected() || millis() - lastStatusMs < 2000) return;
  lastStatusMs = millis();
  char buf[220], gs[40] = "";
  for (int g = 0; g < sup.groups(); g++) { strcat(gs, g ? ",\"" : "\""); strcat(gs, sup.actual(g) == GREEN ? "GREEN" : sup.actual(g) == YELLOW ? "YELLOW" : "RED"); strcat(gs, "\""); }
  snprintf(buf, sizeof(buf), "{\"online\":true,\"device_id\":\"%s\",\"mode\":\"%s\",\"groups\":[%s],\"fault\":%s,\"fw\":\"%s\",\"rssi\":%d,\"uptime_s\":%lu}",
           DEVICE_ID, sup.fallback() ? "FALLBACK" : "SERVER", gs, (sup.fault() || cfgMismatch) ? "true" : "false", FW_VERSION, WiFi.RSSI(), millis() / 1000);
  mqtt.publish(T_STATUS, buf, true);
}

// Wi-Fi, MQTT, the signal safety tick, lamp GPIO, status reporting. On HUB12 builds this runs on netTask
// (core 0), entirely separate from loop() (core 1) so nothing here can ever delay the panel's row-scan
// multiplexing; on other builds it just runs inline from loop(), same as before.
static void networkTick() {
  uint32_t now = millis();
  sup.tick(now);
  writeLamps();
  connectNetwork();
  mqtt.loop();
  publishStatus();
  LOCK();
  sharedAspect = (uint8_t)sup.actual(0);
  sharedFallback = sup.fallback();
  UNLOCK();
}

#ifdef USE_HUB12
static void netTaskFn(void*) {
  esp_task_wdt_add(NULL);
  for (;;) {
    esp_task_wdt_reset();
    networkTick();
    vTaskDelay(pdMS_TO_TICKS(20));   // far tighter than the signal's shortest timing (3 s yellow), and yields the core
  }
}
#endif

void setup() {
  Serial.begin(115200);
  for (int g = 0; g < 2; g++) for (int k = 0; k < 3; k++) { pinMode(LAMP_PINS[g][k], OUTPUT); lamp(LAMP_PINS[g][k], k == 0); }   // all RED first
  snprintf(T_CMD, sizeof(T_CMD), "traffic/junction/%s/command", JUNCTION_ID);
  snprintf(T_CFG, sizeof(T_CFG), "traffic/junction/%s/config", JUNCTION_ID);
  snprintf(T_STATUS, sizeof(T_STATUS), "traffic/junction/%s/status", JUNCTION_ID);
  snprintf(T_FRAME, sizeof(T_FRAME), "traffic/board/%s/frame", BOARD_ID);
#ifdef USE_HUB12
  stateMux = xSemaphoreCreateMutex();
#endif
  prefs.begin("tl", false);
  bool started = false;
  String saved = prefs.getString("cfg", "");
  if (saved.length()) { JsonDocument d; if (!deserializeJson(d, saved)) started = applyConfig(d, true); }
  if (!started) sup.begin(Config::defaults(), millis());          // stand-alone fixed-time plan until the server configures us
  disp = makeDisplay(); disp->begin();
  WiFi.mode(WIFI_STA); WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  mqtt.setBufferSize(board::W * board::H / 2 * 4 / 3 + 1536); mqtt.setKeepAlive(10); mqtt.setServer(MQTT_HOST, MQTT_PORT); mqtt.setCallback(onMessage);
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  esp_task_wdt_config_t wdt = {.timeout_ms = 8000, .idle_core_mask = 0, .trigger_panic = true};
  esp_task_wdt_reconfigure(&wdt);
#else
  esp_task_wdt_init(8, true);
#endif
#ifdef USE_HUB12
  xTaskCreatePinnedToCore(netTaskFn, "net", 8192, NULL, 1, NULL, 0);   // core 0: away from loop()'s panel scanning on core 1
#else
  esp_task_wdt_add(NULL);
#endif
}

void loop() {
#ifndef USE_HUB12
  esp_task_wdt_reset();
  networkTick();
#endif
  disp->pump();   // no-op for HUB75/serial; for HUB12 this is the row-scan multiplexing and must run every iteration
  uint32_t now = millis();
  if (now - lastDisp >= 200) {
    lastDisp = now;
    static board::Frame localFrame;
    board::Overlay o;
    uint32_t ver;
    LOCK();
    localFrame = sharedFrame;
    ver = sharedFrameVer;
    o.aspect = sharedAspect;
    o.level = sharedLevel;
    o.emergency = sharedEmergency;
    o.clockMin = sharedClockBaseMin < 0 ? -1 : (sharedClockBaseMin + (int)((now - sharedClockBaseMs) / 60000)) % 1440;
    if (sharedFallback || !sharedHaveRemaining) {
      o.timerSec = -1;
    } else {
      float r = sharedRemaining - (now - sharedLastCmdMs) / 1000.0f;
      o.timerSec = r < 0 ? 0 : (int)(r + 0.5f);
    }
    UNLOCK();
    o.blink = (now / 500) % 2 == 0;
    disp->update(localFrame, ver, o);   // the 6144-pixel write loop happens outside the lock, so it can't stall netTask either
  }
#ifndef USE_HUB12
  delay(20);   // HUB12 needs loop() to spin continuously for pump(); the other displays can spare 20 ms
#endif
}
