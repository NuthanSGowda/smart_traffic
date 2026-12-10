# SmartTrafficESP32 — Arduino IDE sketch

Your 3-column x 4-row P10 board (96x64 LEDs, single colour/yellow, HUB12), talking to the server over MQTT.
This is the same firmware logic as `esp32/` (the PlatformIO project) restructured as one Arduino IDE sketch, since
that's what you tested your panel-driving code with. The safety core and board-drawing code (`signal_guard.cpp`,
`board_frame.cpp`) are unchanged from the PlatformIO version and are tested on a PC; `SmartTrafficESP32.ino` and
`display_hub12.cpp` were not compiled here (no matching toolchain) — expect small fixes on your first build, not a rewrite.

## 0. If the board has looked distorted
Two separate bugs caused this, now both fixed. Neither ever touched `logicalPixel()` (the panel wiring map), which is unchanged from your working test sketch throughout.

1. **Networking sharing the panel-scan loop.** An early version put Wi-Fi/MQTT/JSON code in the same `loop()` that scans the panel. Those can block for a long time (an MQTT connection attempt alone can block for seconds), and while blocked the panel isn't being refreshed. Fixed by running the network side on its own FreeRTOS task, pinned to ESP32's other CPU core, so nothing it does can ever delay the scan. See the comment at the top of `SmartTrafficESP32.ino`.
2. **Writing every pixel individually, most of them "off".** Even after fix 1, the board still looked torn, reported directly by eye (not just in photos) - so there was a second, separate problem. `displayUpdate()` was writing all 6144 pixels one by one every update, most of them explicit "off" writes. Your test sketch never does that: every screen it draws calls `dmd.clearScreen(true)` once, then sets only the pixels that are actually on (its checkerboard test is the closest match - it iterates every position but calls `logicalPixel(..., true)` only for about half of them, skipping the rest entirely, exactly like the fix below). `display_hub12.cpp` now does the same: `dmd.clearScreen(true)` once, then only writes the lit pixels.

## 1. Install the board package and libraries
1. **File > Preferences > Additional Boards Manager URLs**: add `https://raw.githubusercontent.com/espressif/arduino-esp32/gh-pages/package_esp32_index.json`, then **Tools > Board > Boards Manager**, install **esp32 by Espressif Systems**.
2. **Tools > Board**: choose **ESP32 Dev Module** (or your exact board).
3. **Tools > Manage Libraries...**, install:
   - **ArduinoJson** by Benoit Blanchon, version 7.x
   - **PubSubClient** by Nick O'Leary, version 2.8.x
4. **DMD32Hub12** is not in the Library Manager. Install the copy you already have working: **Sketch > Include Library > Add .ZIP Library...** and pick its folder zipped up, or copy the library folder straight into your sketchbook's `libraries/` folder (**File > Preferences** shows the Sketchbook location; the library then goes in `<sketchbook>/libraries/DMD32Hub12/`, containing `DMD32Hub12.h`, `DMD32Hub12.cpp` and the `fonts/` folder with `SystemFont5x7.h`). Restart the IDE afterwards.

## 2. Open the sketch
Open `SmartTrafficESP32.ino` (this folder) in the Arduino IDE — the other files in this folder appear as tabs
automatically. Do not rename the folder without also renaming the `.ino` to match; Arduino IDE requires them to be identical.

## 3. Edit two files for your site
- **`config.h`**: `WIFI_SSID`, `WIFI_PASSWORD`, `MQTT_HOST` (the PC running `main.py` and your MQTT broker), `JUNCTION_ID` / `BOARD_ID` / `DEVICE_ID` (must match `map.json`), and `LAMP_PINS` (your red/yellow/green GPIOs for each signal group).
- **`board_frame.h`**: `BOARD_COLS` / `BOARD_ROWS` near the top — already set to **3** and **4** for your board. If the physical grid ever changes, these are the only two numbers to touch; everything else (LED count, timer layout, MQTT message size) follows automatically. This must match `route_board.panels_cols` / `panels_rows` for this junction in the server's `map.json` (already set to 3 x 4 there too).

## 4. Verify, then upload
**Sketch > Verify/Compile** first. If DMD32Hub12's API differs even slightly from what your test sketch used
(`dmd.setBrightness`, `dmd.clearScreen(bool)`, `dmd.writePixel(x, y, GRAPHICS_NORMAL, bool)`, `dmd.scanDisplayBySPI()`),
the only file that should need edits is `display_hub12.cpp` — the call sites are collected near the top of that file.
Then **Sketch > Upload**, and open **Tools > Serial Monitor** at 115200 baud.

You should see the panel print its ready message, then Wi-Fi/MQTT connect attempts. Until the server sends this
junction its configuration, the board runs a built-in fixed-time cycle so the signal is never left dark.

## 5. What's single-colour about this
Your panel only lights on or off, no hue. Status colours, the lamp-colour bar, and the level meter's colour-coding
are all lost — `display_hub12.cpp` treats any non-black rendered pixel as "on". Vehicle names, arrows, the countdown
and the clock still read fine; the level meter still shows the right *number* of lit bars (0-4), just not their colour.
Rely on the board's text ("HEAVY TRAFFIC", "CLEAR", etc.) rather than colour for status.

## 6. Files in this sketch
| File | What it does | Tested how |
|---|---|---|
| `SmartTrafficESP32.ino` | Wi-Fi, MQTT, JSON parsing, lamp GPIO, watchdog, status reporting | Not compiled here |
| `config.h` | Your site's settings (Wi-Fi, MQTT, ids, lamp pins) | — |
| `signal_guard.h` / `.cpp` | Safety core: yellow >= 3 s, all-red clearance, no two conflicting greens, fixed-time fallback if the server goes quiet | **Yes**, on a PC, including deliberately-broken variants to confirm the checks catch them |
| `board_frame.h` / `.cpp` | Board size (3x4, baked in here), unpacks the server's bitmap, draws the countdown/lamp bar/level meter/clock | **Yes**, on a PC, and checked pixel-for-pixel against the dashboard's own drawing code |
| `display_hub12.h` / `.cpp` | Talks to your panel via DMD32Hub12; `logicalPixel()` is your exact working panel-chaining map, unchanged | No — only the safety/drawing logic it calls into is tested |

Full protocol details (MQTT topics, message formats, bring-up checklist) are in the main project's `esp32/README.md`.
