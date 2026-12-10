#pragma once
// ---- edit these for your site -------------------------------------------------------------------------
#define WIFI_SSID      "your-wifi"
#define WIFI_PASSWORD  "your-password"
#define MQTT_HOST      "192.168.1.50"     // the machine running Mosquitto (and main.py)
#define MQTT_PORT      1883
#define MQTT_USER      ""                 // leave empty for anonymous (fine on an isolated test LAN only)
#define MQTT_PASSWORD  ""
#define JUNCTION_ID    "J1"               // must match map.json
#define BOARD_ID       "RB_J1"            // route_board.id in map.json
#define DEVICE_ID      "ESP32-J1"         // controller.device_id in map.json

// Board size (BOARD_COLS x BOARD_ROWS, in P10 panels) is set in platformio.ini as a compiler flag (-DBOARD_COLS=... -DBOARD_ROWS=...),
// not here: it must be identical in every source file, and a #define in this header is not guaranteed to reach files that
// include board_frame.h before this one. Match it to route_board.panels_cols / panels_rows in map.json.

// Lamp outputs per signal group, in the SAME order as the server's groups (map.json phases: MAIN first, then CROSS).
// Each entry = {red, yellow, green} GPIO. Drive relays / SSRs / lamp drivers, never mains straight from a GPIO.
static const int LAMP_PINS[2][3] = {{25, 26, 27}, {32, 33, 23}};
#define LAMP_ACTIVE_LOW 0                 // many relay boards switch on LOW: set to 1
#ifndef FW_VERSION
#define FW_VERSION "0.1.0"
#endif
