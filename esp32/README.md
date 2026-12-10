# ESP32 field controller (lamps + route board)

| File | What it is | Tested? |
|---|---|---|
| `src/signal_guard.*` | Safety core: Guard (yellow >= 3 s, all-red >= 1 s, no green-green, startup all-red), local fixed plan, server/fallback supervisor | **Yes**, on a PC (`test/host_test.cpp`, checked with deliberately broken variants) |
| `src/board_frame.*` | Unpacks the server's bitmap, draws the overlay in the timer column (countdown, lamp bar, level meter, clock) | **Yes**, output compared pixel-for-pixel with the dashboard's JavaScript for 60 cases, on 4-row and 6-row boards |
| `src/main.cpp` | Wi-Fi, MQTT, JSON parsing, lamp GPIO, watchdog, status. For `USE_HUB12` builds, networking runs on its own FreeRTOS task on the other CPU core, so it can never block the panel scan (see the comment at the top of the file) - HUB75/serial builds keep the original single-loop design, since HUB75 doesn't need this. | **No.** Not compiled (no toolchain where this was written). Expect small API fixes. |
| `src/display_hub12.cpp` | Draws onto the panel: `dmd.clearScreen(true)` once per update, then sets only the lit pixels - matching the access pattern your test sketch's own screens use, not writing all 6144 pixels individually | **No** (same caveat). This is the fix for board distortion that persisted even after the threading fix above. |
| `src/display_serial.cpp` | Prints to the serial monitor instead of a panel (default build) | No |
| `src/display_hub75.cpp` | Full-colour HUB75 P10 panels (configurable size) | **No.** See the warning at the top of the file. |
| `src/display_hub12.cpp` | Your **3 x 4, single-colour (yellow) HUB12** board, via DMD32Hub12 | **No** (no DMD32Hub12 toolchain here). The physical panel-chaining map (`logicalPixel()`) is copied **unchanged** from your working test sketch. |

The server side of this contract (config, 1 Hz commands, retained board bitmap, status ingestion) was tested against a real MQTT broker with a simulated ESP32.

## Build
```bash
pip install platformio
pio run -e esp32dev                 # no panel: lamps + MQTT + serial "display"
pio run -e esp32dev_hub75           # with HUB75 panels
pio run -e esp32dev -t upload && pio device monitor
```
Edit `src/config.h` first (Wi-Fi, broker IP, junction/board ids, lamp GPIOs, `LAMP_ACTIVE_LOW`). Run a broker on the server PC (`mosquitto -v`) and set
`"controller": {"protocol": "mqtt", "mqtt_host": "<broker ip>", "device_id": "ESP32-J1"}` in `map.json`.

## How it behaves
- Power-up: all lamps RED for 3 s. It then runs the last saved plan (stored in flash) or a built-in 20 s / 15 s cycle until the server talks to it.
- Server up: follows the server's lamp command (one aspect per signal group) once a second, **but the Guard still enforces** yellow, all-red and no-conflict, so a wrong command cannot light conflicting greens.
- Server silent for 8 s (`timeout_s`): runs the fixed plan from the server's last config. Control returns to the server on the next command, always through yellow/all-red.
- The timer column (countdown, lamp bar, junction level meter, clock) is drawn by the ESP32; the clock is set from the server and keeps running offline. The countdown and keeps counting between messages; it shows `--` in fallback or while a manual/emergency hold has no end time.
- Status once every 2 s on `traffic/junction/J1/status` (retained; last-will publishes `{"online":false}`); the dashboard shows online/offline, SERVER/FALLBACK and faults.
- Hardware watchdog resets a stuck loop. A reset briefly leaves the lamp outputs undefined, so **a hardware conflict monitor / flasher fail-safe on the lamp drivers is required for a real signal.**

## MQTT contract
| Topic | Direction | Payload |
|---|---|---|
| `traffic/junction/J1/config` (retained) | server -> ESP32 | `groups`, `conflicts` (index pairs), fixed `plan`, `timeout_s`, `min_yellow_s`, `min_all_red_s` |
| `traffic/junction/J1/command` (1 Hz) | server -> ESP32 | `signal.groups` = aspect per group in config order, `signal.remaining` (s or null), mode, phase; `display.level` (0-4), `display.emergency`, `display.clock_min` |
| `traffic/board/RB_J1/frame` (retained) | server -> ESP32 | `w`,`h`,`fmt:"idx4"`,`palette`,`ver`,`data` = base64, 4 bits/LED, row-major, high nibble first (3072 bytes for your 96x64 board) |
| `traffic/junction/J1/status` (retained) | ESP32 -> server | `online`, `mode`, `groups`, `fault`, `fw`, `rssi`, `uptime_s` |

The board bitmap is re-rendered and re-sent only when its content changes (status, alternate route, language); it does not contain the timer.

## Your board: 3 x 4, single-colour (yellow) HUB12, 96 x 64 LEDs
This is what `esp32dev_hub12` and the current `map.json` (`panels_cols: 3, panels_rows: 4`) are built for. Because it is single-colour, hue is lost: status colours (green/amber/red/cyan), the lamp bar and the level meter all become plain on/off. Vehicle counts, names, arrows, the countdown and the clock read fine; rely on the text ("HEAVY TRAFFIC" etc.) rather than colour for status.

`logicalPixel()` in `src/display_hub12.cpp` is your exact working panel-chaining map (physical wiring order + per-panel 180-degree rotation for rows 1 and 3), copied over unchanged — do not edit it unless the physical wiring changes.

**Before building:** copy your DMD32Hub12 library (it is not on the public registry) into `esp32/lib/DMD32Hub12/` — see that folder's `README.md` for the exact layout.

**Continuous scanning:** unlike HUB75 (which refreshes via DMA in the background), HUB12 needs `dmd.scanDisplayBySPI()` called constantly to keep the rows multiplexed. `main.cpp` calls this every `loop()` iteration through `Display::pump()`, and the `esp32dev_hub12` build skips the other builds' 20 ms per-loop `delay()` so nothing blocks it.

## Other panel sizes
For a different board, set `-DBOARD_COLS=`/`-DBOARD_ROWS=` in `platformio.ini` for that build environment (not in `config.h` — see the comment at the top of `platformio.ini` for why) and match `panels_cols`/`panels_rows` for this junction in `map.json`. See the main README, section 7b, for board-size trade-offs.
- **Full-colour (RGB, HUB75)** P10 outdoor panels are what this design assumes: status colours (green / amber / red / cyan) come from the palette. **Recommended.**
- **Single-colour** panels (HUB12): this is `src/display_hub12.cpp` — any non-black rendered pixel is "on". The board still reads (the text says CLEAR / HEAVY TRAFFIC), but colour cues are lost. The server bitmap format does not change.
- Outdoor P10 is normally **1/4 scan** with odd pixel mapping. Get one panel working with the DMA library's P10 example before chaining more.
- A long chain (24 panels = 128 x 96 LEDs; 16 panels = 128 x 64) may exceed the DMA library's memory on one ESP32 (16 is the safer start) at full colour depth; lower the depth in `HUB75_I2S_CFG`, or plan a second controller / a smaller board (e.g. 2 x 4 panels) if it will not fit.

## First bring-up checklist
1. Flash `esp32dev`, watch the serial log. Wire **LEDs** (not a real signal) to the lamp GPIOs.
2. Start the broker and `main.py`; confirm the dashboard shows the controller online and the LEDs follow it.
3. Stop the broker: after ~8 s the LEDs must run the fixed plan, the dashboard must show OFFLINE. Restart it: control returns.
4. Try to break it: use `mosquitto_pub` to send `["GREEN","GREEN"]` and verify only one group lights.
5. Copy the DMD32Hub12 library into `lib/DMD32Hub12/`, build `esp32dev_hub12`, and check the serial log prints "HUB12 single-colour panel, 96x64 LEDs (3 x 4 panels)".
6. Flash to the real board with all 12 panels wired as in your working test sketch. Check the panel-number test pattern mentally (top-left = P1 = logical column 0, row 0) if anything looks mirrored or swapped — that is the `logicalPixel()` map, and it is unchanged from your sketch, so a mismatch means the physical wiring differs from what the sketch assumed.
