# Smart Traffic Network Management (prototype)

Camera -> YOLO + tracking (ROI only) -> traffic metrics -> forecast -> scenario -> adaptive signal timing,
neighbour-aware, with a route board (English/Kannada) and manual override.
Runs **without any video or hardware** in simulation mode, then switches to your video / RTSP by editing `map.json`.
Design decisions and status are in [PLAN.md](PLAN.md).

## 1. Install
```bash
python -m venv .venv && .venv\Scripts\activate        # Linux/Mac: source .venv/bin/activate
pip install -r requirements.txt
```
For the GPU install a CUDA build of PyTorch **first** (pick the command on pytorch.org), then `pip install ultralytics`.
Simulation mode does not need torch/ultralytics.

## 2. Run
```bash
python main.py            # http://localhost:8000  (listens on this PC only)
python -m pytest -q tests # 89 tests: config + API, routing, scenarios, signal safety + manual control, features, YOLO adapter, board bitmaps, overlay cross-check (C++ vs JS, 3 board sizes), diagnostics, calibration, benchmark, auth, configuration editor (jsdom; needs `npm install jsdom`, otherwise skipped)
```
The default `map.json` uses `"source": {"type": "sim"}`: a synthetic approach where the cars really obey the signal.
Things to try on the dashboard:
- Raise **Demand** (Simulator) and watch queue -> scenario -> green target change (with reasons).
- Neighbours: set **J2 = Heavy congestion** -> the board shows an alternate route under "Majestic", and the main green is capped (spillback rule).
- Tick **Block MG Road** -> board shows ROAD BLOCK + alternate.
- Set **J0 = Emergency** or press **Ambulance approaching** -> the main road gets green after a safe yellow/all-red transition.
- **Main road green / Main road red / Skip to yellow**, hold 30 s to 5 min, then back to AUTO. A line under the buttons says what is happening ("switching: yellow / all-red", "holding cross green: 12 s left") and the timer keeps counting during a hold.
  By default the running green is cut short at once (yellow and all-red always follow); tick *wait for minimum green* to respect it. *Fix this time* pins the main green to N seconds until **Resume auto**.
- Toggle **ಕನ್ನಡ** for the board language (saved to `map.json`).

## 2b. Security: read this before the junction test
Anyone who can open the dashboard can change signals unless you set an operator key. By default the server listens on `127.0.0.1` only. To use it from another PC:
```bash
# Windows PowerShell                                   # Linux / macOS
$env:TRAFFIC_OPERATOR_KEY="a-long-random-string"       export TRAFFIC_OPERATOR_KEY=a-long-random-string
$env:TRAFFIC_HOST="0.0.0.0"                            export TRAFFIC_HOST=0.0.0.0
python main.py
```
Every change (signals, scenarios, config, calibration, board language) then needs the key (the dashboard asks once per browser session) and is written to an **audit log**
(who, when, what; shown under Signal control and at `/api/audit`). Reading stays open. The key travels in plain HTTP, so keep this on a trusted LAN or put it behind HTTPS/VPN.

## 2c. The configuration editor
The **Configuration** section at the bottom of the dashboard replaces hand-editing JSON:
- **Junctions:** a searchable list (filter camera / virtual) with a small map, and a detail form per junction: general, video source, YOLO, zone and calibration (buttons jump to the live video), traffic levels, approach and exits, signal phases and conflicts, ESP32 controller, route board.
  Fields that do not apply are hidden (file path only for a file source, MQTT settings only for MQTT). Every field has help text, units and limits.
- **Roads:** one editable table (from/to are dropdowns of your junctions, swap direction, delete).
- **Settings:** rush-hour windows, holidays, vehicle weights, dwell colours, fonts.
- **Referential safety:** renaming a junction or road updates every road, exit, upstream link and board line that uses it; deleting one shows what else goes with it and rebalances the exit shares. *Fill from exits* builds the board lines; *Split evenly* fixes the shares.
- **Checked as you type** by the same rules the server uses: the offending field turns red with the reason, and *Save and apply* stays disabled until it is valid. *Review changes* shows a readable diff; *Discard* goes back to the last save.
- **Backups:** every save keeps the previous file; the Backups tab compares and restores. **Advanced (JSON)** is still there for copy/paste, bulk edits, download and importing another site's file.
- **Scalable by design:** the forms are generated from the server's JSON Schema (`/api/config/schema`, taken from the models in `config.py`). Add a field to a model with a `description=` and it appears in the editor by itself; nothing in the page needs to change.
Geometry drawn on the video (zone, stop line, calibration) is saved immediately and the editor picks it up without losing your other unsaved edits. Saving restarts the cameras and control loops.

## 3. Use your video
1. Put the file in `videos/`, e.g. `videos/traffic.mp4`.
2. At the bottom of the dashboard: **Configuration > Junctions > J1 > Video source**, set the type to *file* and the path to `videos/traffic.mp4` (or edit `map.json`: `"source": {"type": "file", "path": "videos/traffic.mp4"}`), then **Save and apply**. The app restarts the junction loop. YOLO weights (`yolov8x.pt`) download automatically on first run.
3. In **Live view**: **Draw zone** (click the corners of the road area, then *Finish zone*), **Draw stop line** (two clicks),
   **Measure distance** (two clicks + real metres). Only pixels inside the zone go to the network.
4. Later, for the camera: `"source": {"type": "rtsp", "url": "rtsp://user:pass@ip:554/stream1"}`.
5. Delete `data/traffic.db` when you switch from sim to real footage so simulated minutes don't feed the forecast history.

Vehicle box colours: green moving, blue slow, yellow short stop, orange long dwell, red very long dwell, purple emergency
(thresholds in `settings`).

**Pick the model for your GPU (do this once):** `python benchmark.py --video videos/traffic.mp4 --models yolov8m.pt yolov8x.pt --imgsz 640 960 --annotate check.mp4` prints ms/frame, fps, vehicles in the zone and how long IDs survive, recommends a config, and writes a tracked video to inspect by eye. Add `--export-engine` to include TensorRT.

**Speed accuracy:** *Measure distance* gives one metres-per-pixel value (fine for a quick start). **Calibrate (4 points)** is more accurate: click the 4 corners of a rectangle of known size on the road (far-left, far-right, near-right, near-left; e.g. a lane width x two dashed-line periods) and enter width and length in metres. Under strong perspective a single scale is off by 15% or more; the 4-point version was within 4% in the test.

**TensorRT:** `yolo export model=yolov8x.pt format=engine half=True imgsz=640 device=0`, then set
`"processing": {"model": "yolov8x.engine", "imgsz": 640}`. If it is too heavy with several streams, try `yolov8m`. `max_fps` limits how many frames/s are analysed.

## 3b. "YOLO is not using my GPU" / "vehicles are missed"
Run this with the **same Python you start main.py with**: `python check_gpu.py` (add `--model yolov8x.pt` to time it). The dashboard also shows,
above the video, which model runs on which device with ms/frame, plus plain-language warnings.

**Most common cause of "no GPU": a CPU-only torch is installed.** `pip install ultralytics` pulls the CPU build on Windows, and a later
`pip install torch ... --index-url .../cu128` does nothing when torch is already installed (pip says "already satisfied"). Fix:
```bash
pip uninstall -y torch torchvision torchaudio
pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu128
python check_gpu.py          # must say: cuda usable : True
```
`processing.require_gpu` is `true` by default: on a CPU-only torch the junction shows the exact reason instead of running badly. Set it to `false` only to experiment.

**Missed or flickering vehicles, in order of likelihood**
1. *CPU (or a slow GPU) + a fast video.* Below ~8-10 analysed frames/s the tracker loses IDs and counts drift. Local video files are now processed frame by frame, never skipped
   (`source.drop_frames: false`), so playback may run slower than real time; check the "fps analysed" figure in the dashboard.
2. *The zone was never redrawn.* The default zone is for the simulator; on your video it is a narrow strip and everything else is ignored. Grey boxes on the video = detected but outside the zone.
3. *Zone too big for `imgsz`.* The zone is cropped and resized to `imgsz` (default 640): a 1400 px wide zone shrinks 2x+ and distant cars vanish. Tighten the zone or raise `imgsz` (960/1280) if the GPU can take it.
4. *Model classes.* COCO YOLO has car / motorcycle / bus / truck / bicycle; auto-rickshaws come out as car/motorcycle/truck. Fine-tuning is the real fix.
5. Tuning knobs in `processing`: `conf` (lower = more detections, more false ones), `iou` (NMS overlap, matters in dense traffic), `max_fps`, `model` (`yolov8m` if `x` is too slow), `.engine` for TensorRT.

## 4. Build the forecast model
```bash
python extract.py --video videos/morning.mp4 --start "2026-09-19 07:30:00" --out data/j1_morning.csv   # real start time!
python training_model.py --csv data/j1_morning.csv --csv data/j1_evening.csv
python training_model.py --db data/traffic.db --junction J1        # or from what the live system recorded
python training_model.py --synthetic 14                            # pipeline test only, not real traffic
```
Needs about 8+ hours of usable minutes; more (days, weekday + weekend) is much better. It prints MAE/RMSE/R2 for +5/+15/+30 min against a
"nothing changes" baseline, saves `models/traffic_forecast/v_<time>/` and points `current.txt` at it (`--no-promote` to keep the old one).
Restart the app to load the new model. Without a model the dashboard shows a simple trend forecast (labelled `fallback:trend`).
`extract.py --sim --hours 48 --out data/sim.csv` exercises the same code path without video.

## 5. Files
```
main.py               FastAPI app (wiring only)          runtime.py       per-junction vision + control loops, network state
config.py             map.json schema, validation, save  storage.py       SQLite: observations, decisions, events
map.json              junctions, roads, edges, signal phases, route boards, sources, thresholds
extract.py            video -> 1-minute CSV              training_model.py  CSV/DB -> forecast model
index.html            dashboard (LED board simulator, ROI editor, controls, config editor)
vision/               sources.py (file/RTSP/sim), detector.py (YOLO+ByteTrack / sim), metrics.py, pipeline.py
traffic/              scenario.py, decision.py, signal.py (state machine + safety)
routing/              network.py (graph, Dijkstra, alternates), board.py (semantic board content EN/KN)
prediction/           features.py (shared by training and live), predictor.py
hardware/devices.py   SimDevice / MqttDevice              tests/           pytest suite
routing/bitmap.py     board -> 128x64 bitmap (EN/KN)       esp32/           firmware (PlatformIO) + host tests
```

## 6. API (also what the dashboard uses)
`GET /api/state` and `WS /ws` (live) - `GET/PUT /api/config` - `PATCH /api/junctions/{id}/vision` (roi, stop_line, calibration, thresholds) -
`POST /api/junctions/{id}/signal/override` `{action: FORCE_GREEN|FORCE_RED|FORCE_YELLOW|SET_PHASE, duration, phase_id}` and `/signal/resume` -
`POST /api/junctions/{id}/emergency` - `POST /api/network/{id}/scenario` (`null` clears) - `POST /api/network/roads/{road}/block` -
`POST /api/boards/{id}/language` - `POST /api/junctions/{id}/sim` - `GET /video_feed/{id}` (MJPEG) - `GET /api/junctions/{id}/snapshot.jpg` - `GET /api/junctions/{id}/history`.

## 7. Route board bitmap, ESP32 and MQTT
Two ESP32 deliveries share the same tested safety core and board-drawing code (`signal_guard.*`, `board_frame.cpp`):
- **`esp32/`** — a PlatformIO project, supports HUB75 (colour), HUB12 (mono) and a no-panel serial stub via build environments.
- **`esp32_arduino/SmartTrafficESP32/`** — a single Arduino IDE sketch for your exact hardware (3x4 HUB12, single colour), matching how you tested it before. **Open this one directly in the Arduino IDE — see its own `README.md` for the exact steps.**

The board is rendered **on the server** to a palette bitmap (128 x 64 by default) (Pillow + HarfBuzz shaping, so Kannada is correct). The dashboard shows exactly that
bitmap, and the ESP32 receives it unchanged; only the signal timer is drawn locally. Fonts are auto-detected (Windows: Segoe UI / Nirmala UI; Linux:
`fonts-noto-core`). Override with `settings.font_en` / `settings.font_kn` in `map.json`. If Pillow has no libraqm (common on Windows) the HarfBuzz fallback
is used (`pip install uharfbuzz freetype-py`, already in requirements.txt).

Set `"controller": {"device_id": "ESP32-J1", "protocol": "mqtt", "mqtt_host": "<broker>"}` and run a broker (`mosquitto -v`). The server publishes
config + board frame (retained) and a command once a second; the ESP32 answers with status. **Firmware, wiring, MQTT contract and a bring-up checklist are in
[esp32/README.md](esp32/README.md).** The firmware safety core is unit-tested on a PC (`g++`, or via pytest); the Arduino glue and the HUB75 driver are not compiled yet.

## 7b. Your board: 3 x 4 panels, single colour (yellow), HUB12
`map.json` is currently set for this: `route_board.panels_cols: 3, panels_rows: 4` (96 x 64 LEDs). The ESP32 firmware for it is `esp32/src/display_hub12.cpp` — **firmware and hardware setup are in `esp32/README.md`, section "Your board".** Being single-colour, everything on the board is on/off yellow: status colours, the lamp bar, and the level meter all lose their colour coding, so the operator (and driver) relies on the text and countdown rather than colour. Two independent renders confirmed the layout still reads correctly at 96 px wide and in monochrome (below).

## 7c. How big should the board be, generally? (24 panels are usually not needed)
One P10 LED is 10 mm, so a 16-LED row is ~160 mm tall whatever the number of panels: more panels give you **more lines and wider names, not bigger letters**.
Rule-of-thumb sign legibility is roughly 1 inch (25 mm) of letter height per 10-30 ft, i.e. about 20-60 m for 160 mm letters; at 40 km/h a driver covers ~11 m/s, so test at your real
approach distance before deciding.

| Panels | LEDs | Size | Layout | Status |
|---|---|---|---|---|
| 4 x 6 (24) | 128 x 96 | 1280 x 960 mm | full: name / status / alternate per route | supported (`panels_rows: 6`) |
| **4 x 4 (16)** | **128 x 64** | **1280 x 640 mm** | **compact: arrow + name coloured by status; second line = alternate route, else status text** | **default, recommended for the junction test** |
| smaller | < 96 x 64 | | | rejected by the config check (timer column needs 64 LEDs of height, names need width) |

Keep 4 panels across if you can: width, not height, decides how long a road name can be. Fewer panels also means less power, a lighter frame and a much easier job for one ESP32.
Check the panel datasheet for power (RGB outdoor modules are commonly rated at tens of watts each at full white, so 16 modules need several 5 V supplies). Change `panels_rows` in `map.json` and `BOARD_ROWS` in `esp32/src/config.h` together.

Under the countdown the board now shows (drawn by the ESP32 itself, so they keep running offline): a 4-bar **level meter** of *this* junction (green 1 bar ... red 4 bars, flashing magenta during an emergency),
and the **clock** (HH:MM). The lamp colour bar above the digits shows the main-road lamp.

## 7d. Does it beat fixed-time and VAC? (`compare_control.py`)
`python compare_control.py` runs the simulator headless under three controllers with identical traffic and reports seconds of delay per vehicle **on both roads** (the cross road is a simple queue model, since it has no camera).
Example (15 simulated minutes, 2 seeds; main veh/h / cross veh/h -> total delay per vehicle):

| main / cross | fixed 20+15 | VAC-style | adaptive (blind to cross) | adaptive + correct cross hint |
|---|---|---|---|---|
| 1500 / 300 | 7.9 s | 8.9 s | 8.4 s | 8.9 s |
| 600 / 650 | 35.7 s | 18.2 s | **11.6 s** | 12.3 s |
| 1500 / 650 | 26.2 s | 59.2 s | 35.1 s | **23.4 s** |

What this says, honestly:
- With moderate flows all three are within a second or two; the simulator's main road has spare capacity, so there is little to win.
- **VAC-style control is the risky one:** if the main road stays busy it never gives up green and the cross road collapses (59 s, up to 159 s cross delay).
- The adaptive controller is never catastrophic and clearly best when the cross road is busy but the main road is not; when **both** roads are heavy it is only good if it knows the cross demand.
- **The cross road has no sensor.** Optional fix today: set `signal.cross_demand_vph` (and `cross_demand_rush_vph`) in `map.json` from a 10-minute manual count; the controller then uses Webster's method to split green.
  **Estimate high, not low:** told half the true value it starved the cross road (117 s); told double it was fine. The real fix is a second camera/zone on the cross approach (not built yet).
- It is a simplified model. Use it to compare controllers and tune parameters, not to predict real delays.

## 7e. Driving your own board web API (`protocol: http`)
If your board runs the **LED_Board_WebAPI** sketch (a JSON API on the ESP32: `POST /api/display`), the server can push the board to it directly instead of over MQTT:
set the junction's controller `protocol` to `http` and `http_host` / `http_port` to the board (dashboard: Configuration > Junctions > Field controller).
The server converts the rendered board to that sketch's `bitmap_hex` object and adds the timer column (lamp bar, `countdown`, level meter, clock) as ordinary objects; the
`countdown` object type is the one addition made to the sketch (**`esp32_arduino/LED_Board_WebAPI/`**, your file with additions only; see its README).
**Display only:** this transport does not run traffic lamps or the signal safety controller. Posts are throttled (the board ticks the countdown itself) and never block the signal controller.

## 8. Known limits (honest list)
- The YOLO/ByteTrack path was written against the Ultralytics API but **not run on real footage in the environment this was built in**; expect to tune `conf`, `imgsz`, ROI and calibration on your video.
- GPU is used for inference (CUDA/TensorRT). Video *decode* is still OpenCV; NVDEC is a later step once you have measured the bottleneck.
- Camera-based emergency detection needs a model with `ambulance` / `fire_truck` / `police` classes (COCO has none). Manual, upstream-junction and API triggers work today.
- ESP32 `main.cpp` and the HUB75 driver have never been compiled or run (details in esp32/README.md).
- One shared operator key (no per-user roles). Use a trusted LAN/VPN; plain HTTP.
- Kannada strings were written by an AI. Have a Kannada speaker check them (`routing/board.py`). Kannada is legible at 12-14 px rows on the 128 x 64 board, but only just; keep destination names short.
- Speed uses a flat scale unless you provide 4 calibration points in `calibration.image_points` / `world_points_m` (JSON only).
- This is a prototype/demo. A signal controller on a public road needs the traffic authority's approval and a certified conflict monitor.
