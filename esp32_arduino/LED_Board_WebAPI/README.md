# LED_Board_WebAPI — your sketch, extended

`LED_Board_WebAPI.ino` in this folder is **your file with additions only**. Nothing was removed, renamed or moved:
every original line is still there, in order. (`tests/test_led_board_webapi_sketch.py` checks this against a copy of
your upload in `tests/fixtures/`, and fails if any original line disappears or changes.) Every addition is marked `ADDED`.

## What was added
| Where | What |
|---|---|
| header comment | a note (after your original comment) explaining the additions |
| globals | `sceneReceivedMs`, `sceneHasCountdown` |
| `drawObject()` | a new **`countdown`** object type (below) |
| `renderCustomScene()` | keeps redrawing while a scene has a countdown, so it visibly ticks; the object list is re-scanned only when a scene has just changed |
| `handleDisplay()` / `handleDrawing()` | one line each: record when the scene arrived |
| `handleCapabilities()` | `"countdown"` added to the object list (one line extended in place) |

### The `countdown` object
Like `text`, but the number counts down by itself from `value`, measured from when the scene was received:
```json
{"type": "countdown", "x": 79, "y": 9, "scale": 3, "align": "center", "value": 23}
```
Clamps at 0. This lets a signal timer keep ticking on the board without a fresh HTTP request every second, the same
way the MQTT firmware's timer does. Send a new scene and it restarts from the new `value`.

## How the traffic server uses it
The server needed **no new endpoint**: it POSTs to your existing `POST /api/display`.

1. Flash this sketch. Join the board's Wi-Fi (`LED-BOARD`, password from your sketch) or, if you set `ENABLE_STA = true` and filled in `STA_SSID`/`STA_PASSWORD`, put the board on your normal network and note its IP (this line was already in your sketch; it is still `false`, as you had it).
2. In the server's dashboard: **Configuration > Junctions > J1 > Field controller**, set protocol to **http**, `http_host` to the board's IP (`192.168.4.1` when the PC is joined to the board's own Wi-Fi), `http_port` `80`. Or in `map.json`: `"controller": {"protocol": "http", "http_host": "192.168.4.1", "http_port": 80}`. Save and apply.
3. The server renders the board exactly as before, converts it to a `bitmap_hex` object (your format: 64 rows x 24 hex characters, left pixel = the character's top bit, verified against your `drawBitmapHex()` rule), and adds the timer column out of ordinary objects: a lamp bar, the `countdown`, a level meter, and the clock.

The board reports its size at `GET /api/capabilities`; if it does not match what the server renders (96 x 64 for 3 x 4 panels), the dashboard shows "size mismatch" next to the controller instead of silently cropping.

### When does the server POST?
Not every second. The board ticks the countdown itself, so the server posts only when something changed: the board content, the level meter/emergency, the clock minute, the timer jumping (a phase change or operator command moved it by 2 s or more), or every 10 s as a resync (which also recovers a board that rebooted). Sending never blocks the signal controller: posts happen on a background thread, the newest state wins, and an unreachable board only shows up as OFFLINE on the dashboard.

## What this transport does NOT do (read this)
- **It is display only.** Your sketch draws the board; it does not drive traffic lamps or run the signal safety controller (minimum yellow, all-red clearance, no conflicting greens, fixed-time fallback when the server goes quiet). With `protocol: http` those topics are ignored. Keep the lamps on the MQTT firmware (`esp32_arduino/SmartTrafficESP32/`, on its own ESP32) — do not run a real signal from this sketch.
- **No authentication.** The API accepts anyone who can reach it. Keep it on the board's own Wi-Fi or a trusted LAN, and change the default AP password.
- **Some overlay details differ from the MQTT firmware's own drawing:** the emergency meter shows all four bars lit instead of flashing; the clock refreshes about once a minute (and at each resync) rather than running on the board; the lamp bar is always lit (a single-colour panel cannot show red/amber/green anyway).

## One risk I did not change, because you asked me not to move anything
In your `loop()`, `server.handleClient()` runs between `dmd.scanDisplayBySPI()` calls, on the same core. Earlier on this exact hardware, slow work sharing the scan loop (MQTT connecting) made the board look torn. An HTTP request with a ~2 KB body is short, and the server posts rarely, so at worst you would see a brief flicker at the moment of an update — but if you do see that, this is why. The fix would be to run `server.handleClient()` on a FreeRTOS task on core 0 (as `SmartTrafficESP32.ino` does for MQTT); say the word and I will do that as a separate, clearly marked change.

## Untested
Not compiled: I have no ESP32 toolchain or DMD32Hub12 here. Verified without hardware: the server side end to end against a mock board that follows your handler's contract (size limit, `ok` reply, capabilities), the hex encoding against a port of your `drawBitmapHex()`, and that the sketch text is additive-only with balanced braces. Please build and try one update, and check the countdown ticks on the panel.
