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

// Board size (panels across / down) is set in board_frame.h, not here - it is read by several files,
// so it lives in one header (board_frame.h) that all of them include, rather than being repeated.

// Lamp outputs per signal group, in the SAME order as the server's groups (map.json phases: MAIN first, then CROSS).
// Each entry = {red, yellow, green} GPIO. Drive relays / SSRs / lamp drivers, never mains straight from a GPIO.
static const int LAMP_PINS[2][3] = {{25, 26, 27}, {32, 33, 23}};
#define LAMP_ACTIVE_LOW 0                 // many relay boards switch on LOW: set to 1
#define FW_VERSION "0.1.0"
