# Smart Traffic Network Management: updated plan (v2, prototype scope)

## 1. Prototype scope (decided)
One real junction (**J1**) with **one incoming approach and two exits**. The neighbours are virtual stubs whose state you set from the dashboard, so the whole chain can be tested without more cameras.

```
 J0 (previous, virtual) --> [J1: camera + signal + route board] --straight--> J2 (virtual) --\
                                                                 --right----> J3 (virtual) ---> J4 (rejoin, virtual)
```
- Camera: video file now, RTSP URL later (one line in `map.json`: `source.type` = `file` -> `rtsp`).
- Signal: two phases, `MAIN_GREEN` (adaptive 10-45 s) and `CROSS_GREEN` (fixed 15 s). Yellow 4 s, all-red 2 s.
- Board: **4 x 4 P10 panels = 128 x 64 LEDs** (compact layout), two routes, one per exit. 4 x 6 (128 x 96) is supported but not needed; see README 7b.
- Every part sits behind an interface (video source, detector, predictor, device), and adding J5 is a `map.json` edit.

## 2. Changes made to the original plan, and why
| Area | Original | Now | Reason |
|---|---|---|---|
| Scenarios | one flat list | base level (free / moderate / heavy) + overlays (rush hour, incident, emergency) | "heavy + ambulance" must be expressible |
| Incident | slow speed = incident | vehicles standing still **while the signal is green**, sustained 45 s, needs on-site confirmation | a queue at red is normal |
| Speed | one `meters_per_pixel` | optional 4-point homography, `meters_per_pixel` kept as fallback | perspective distorts a single scale |
| Stop line | horizontal `y` + x range | two arbitrary points | any camera angle |
| Historical features | `date`, `month`, rolling 1/2/3 h, etc. | `date`/`month` replaced by day-of-week and holiday flag; rolling 1/2/3 h kept, plus 15-min trend | `date`/`month` overfit on weeks of data; you can't extrapolate a date |
| Forecast | one number | +5 / +15 / +30 min density and speed, compared with a "nothing changes" baseline at training time | you can see if the model beats persistence |
| Forecast role | drives timing | one **soft input** to the scenario rules | 30-min accuracy is modest; safety must not depend on it |
| Adaptive green | queue now | **peak queue of the last cycle** (queue at green start), 60 s smoothing, hysteresis (4 s change, 2 confirmations) | queue-now shrinks while green discharges it, causing 10 s / 24 s flip-flop |
| Downstream | mentioned | turn-share-weighted severity of both exits caps the green (spillback rule) | don't push cars into a jammed junction |
| Alternate route | shortest path | route to a *destination beyond* the next junction that avoids the congested junction; shown only if it saves > 60 s | an alternate that ends at the same congested junction is useless |
| Storage | PostgreSQL | `map.json` (config) + SQLite (observations/decisions), repository style | fewer moving parts now; swap later |
| Frontend | React | single `index.html` + WebSocket | backend first |
| Safety | server validator | server state machine **plus** a copy of the same rules must live on the ESP32 firmware | Wi-Fi/MQTT can drop |
| Kannada on P10 | ESP32 renders text | server renders the board to a bitmap (128x64) (HarfBuzz shaping) and the ESP32 draws pixels + its own timer | Kannada needs complex-script shaping the usual ESP32 fonts lack |

## 3. Signal safety rules (implemented in `traffic/signal.py`, covered by tests)
1. Green is never cut below `green_min` (except the operator's explicit "end green now").
2. Green -> yellow (>= 3 s) -> all-red (>= 1 s) -> next phase. No direct green-to-green.
3. Auto green is clamped to `[green_min, green_max]`; plan changes need +-4 s and two confirmations.
4. Emergency priority and operator override are time-capped (90 s / 300 s) and still pass through yellow + all-red.
5. Priority: safety > emergency > operator override > fixed-time fallback (camera down) > network coordination > adaptive.
6. `map.json` is rejected on save if a phase pairs conflicting groups, yellow < 3 s, or all-red < 1 s.

## 4. Build status
| Step | Status |
|---|---|
| Config + graph + dashboard + simulation | done, tested |
| Vision: ROI-only detection, tracking, dwell/colour, speed, queue, occupancy, 5 s / 1 min aggregation | done; runs on simulator, **YOLO path not yet run on your footage** |
| Extract + train + predict (5/15/30 min) | done; tested on synthetic data and the simulator |
| Scenario engine, decision engine, signal controller, coordination with J0/J2/J3 | done, tested |
| Routing + alternate route + road block + board content (EN/KN) | done, tested |
| Board simulator (dot matrix, shows the real bitmap + overlay) | done |
| GPU/diagnostics: `check_gpu.py`, device + ms/frame in the dashboard, warnings, `require_gpu` | done (added after the first field test) |
| Manual control: immediate cut, live status line, real countdown during holds, fixed green time | done (added after the first field test) |
| MQTT + server-rendered board bitmap (Kannada shaped with HarfBuzz) | done; tested against a real broker with a simulated ESP32 |
| ESP32 firmware | safety core + board drawing **tested on a PC**; Arduino glue and HUB75 driver **written but never compiled** (see `esp32/README.md`) |
| Emergency: manual, upstream junction, camera class (needs custom model) | done |
| NVDEC decode, TensorRT, multi-stream | next (inference on GPU works through Ultralytics/CUDA/TensorRT; decode is still OpenCV) |
| Operator key + audit log, safe default host | done |
| Configuration editor: schema-driven forms, live validation with field-level errors, id-rename/delete cascades, diff review, backups/restore | done (logic tested in jsdom + against the live server; CSS not checked in a real browser) |
| Real board firmware: 3x4, single-colour (yellow) HUB12, your exact panel-chaining map (`logicalPixel`) ported in | done (safety core + board drawing tested on a PC for this board size; the Arduino/DMD32Hub12 glue is still uncompiled) |
| Arduino IDE sketch (`esp32_arduino/SmartTrafficESP32/`), matching how you tested your panel code, sharing the tested safety/board-drawing files with the PlatformIO project | done (a test keeps the two copies from drifting; the sketch itself is still uncompiled) |
| Board size moved from `config.h` `#define` to `platformio.ini` compiler flags | done — the old approach had a real include-order bug: `board_frame.h` fixes its LED-count constants the first time any file includes it, so a later `#define` in `config.h` was not guaranteed to reach files that include `board_frame.h` first |
| Level-meter "unlit" colour fixed from dim grey to true black | done — dim grey still reads as "on" once a monochrome panel thresholds colour to on/off, so all 4 bars looked lit regardless of the actual level |
| HTTP transport to the user's LED_Board_WebAPI sketch (`protocol: http`): server posts `bitmap_hex` + `countdown` scenes to its existing `/api/display`; sketch extended additively (new `countdown` object), enforced by a test against the original upload | done (server side tested against a mock board; sketch uncompiled). Display only: no lamps/safety controller on this path |
| Board distortion on real hardware, cause 1: Wi-Fi/MQTT/JSON work sharing loop() with the HUB12 row-scan (scanDisplayBySPI must run continuously; those calls can block for seconds) | fixed — networking now runs on its own FreeRTOS task pinned to the other CPU core, in both esp32_arduino/ and esp32/src/main.cpp (USE_HUB12 builds only; HUB75 is DMA-driven and unaffected). Four tests per delivery guard against this regression |
| Board distortion on real hardware, cause 2 (confirmed present even after fix 1, and visible to the naked eye, not just in photos): `display_hub12.cpp` wrote all 6144 pixels individually every update, most of them explicit "off" writes — a far heavier access pattern than the user's working test sketch ever uses | fixed — now calls `dmd.clearScreen(true)` once then writes only the lit pixels, matching the working sketch's own checkerboard test screen exactly (iterate every position, write only the "on" ones, skip the rest). Two tests guard against this regression |
| 4-point ground calibration, `benchmark.py` (model/imgsz/TensorRT + tracking check), `compare_control.py` (fixed vs VAC vs adaptive) | done |
| Optional cross-road demand hint (Webster split, adaptive cross green) | done, documented caveat: underestimating starves the cross road |
| **Cross-road sensor (second approach/camera)** | **next, the biggest control improvement** |
| Retraining comparison, per-user roles, pedestrian phases | later |

## 5. Recommended next steps
1. Run your video through the dashboard: draw zone, stop line, measure distance. Check that IDs are stable and the queue looks right.
2. Record data: `extract.py` on several hours of footage with the real start time (the forecast needs at least ~8 h of it; days are better).
3. `training_model.py`, look at MAE vs the baseline. If it doesn't beat the baseline the forecast stays informational only.
4. ESP32: compile `main.cpp`, bring up lamps + fallback on LEDs, then one HUB75 panel, then the 4 x 4 chain (checklist in `esp32/README.md`). Decide panel type (RGB recommended) before buying.
5. Custom YOLO class for ambulance / auto-rickshaw if you want camera-based emergency detection.
