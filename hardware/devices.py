"""Field-device interface. SimDevice keeps the last command in memory; MqttDevice talks to the ESP32.
Server -> device : traffic/junction/{id}/command (1 Hz), /config (retained), traffic/board/{board}/command (1 Hz), /frame (retained bitmap)
Device -> server : traffic/junction/{id}/status (every ~2 s, JSON: online, mode SERVER|FALLBACK, groups, fault, fw)"""
from __future__ import annotations
import json, threading, time
from collections import deque


class SimDevice:
    def __init__(self, device_id="", jid=""):
        self.device_id, self.last, self.log = device_id, {}, deque(maxlen=20)

    def send(self, topic, payload, retain=False):
        self.last[topic] = payload
        self.log.appendleft({"t": time.time(), "topic": topic})

    def status(self):
        return {"device_id": self.device_id, "protocol": "sim", "connected": True, "online": True, "device_mode": "SIMULATED",
                "fault": False, "firmware": None}

    def close(self):
        pass


class MqttDevice:
    def __init__(self, ctl, jid):
        import paho.mqtt.client as mqtt
        self.device_id, self.jid, self.connected, self.last = ctl.device_id, jid, False, {}
        self.retained, self.dev, self.last_seen = {}, {}, 0.0
        try:
            self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        except AttributeError:            # paho-mqtt 1.x
            self.client = mqtt.Client()
        if ctl.mqtt_user:
            self.client.username_pw_set(ctl.mqtt_user, ctl.mqtt_password)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = lambda *a, **k: setattr(self, "connected", False)
        self.client.on_message = self._on_message
        try:
            self.client.connect_async(ctl.mqtt_host, ctl.mqtt_port)
            self.client.loop_start()
        except Exception as e:
            print("MQTT connect failed:", e)

    def _on_connect(self, client, userdata, flags, rc, props=None):
        self.connected = True
        client.subscribe(f"traffic/junction/{self.jid}/status")
        for t, p in self.retained.items():           # re-publish retained config / board frame after a reconnect
            client.publish(t, json.dumps(p, ensure_ascii=False), qos=1, retain=True)

    def _on_message(self, client, userdata, msg):
        try:
            self.dev, self.last_seen = json.loads(msg.payload), time.time()
        except Exception:
            pass

    def send(self, topic, payload, retain=False):
        self.last[topic] = payload
        if retain:
            self.retained[topic] = payload
        if self.connected:
            self.client.publish(topic, json.dumps(payload, ensure_ascii=False), qos=1 if retain else 0, retain=retain)

    def status(self):
        online = self.connected and time.time() - self.last_seen < 15 and self.dev.get("online", True)
        return {"device_id": self.device_id, "protocol": "mqtt", "connected": self.connected, "online": bool(online),
                "device_mode": self.dev.get("mode"), "fault": self.dev.get("fault"), "firmware": self.dev.get("fw")}

    def close(self):
        try:
            self.client.loop_stop()
            self.client.disconnect()
        except Exception:
            pass


class HttpDevice:
    """Drives an ESP32 running the LED_Board_WebAPI sketch by POSTing JSON scenes to its /api/display endpoint.

    DISPLAY ONLY. That sketch draws the board; it does not run traffic lamps or the signal safety controller, so the
    junction's own signal/lamp topics are ignored here. Use the MQTT device (or a second ESP32 running
    SmartTrafficESP32) for the lamps.

    send() is called from the same thread that runs the signal state machine, so it must NEVER block on the network:
    it only records the latest wanted state and wakes a background worker, which posts it (newest state wins - if
    the board is slow or unreachable nothing queues up and the signal loop is unaffected).
    """
    RESYNC_S = 10.0        # re-post at least this often (recovers a rebooted board, refreshes the clock)
    DRIFT_S = 2.0          # re-post when the board's locally-ticking countdown has drifted this far from the server's timer

    def __init__(self, ctl, jid=""):
        import httpx
        self.device_id, self.jid = ctl.device_id, jid
        self.base = f"http://{ctl.http_host}:{ctl.http_port}"
        self.client = httpx.Client(timeout=httpx.Timeout(2.0, connect=1.5), trust_env=False)
        self.connected, self.last_ok, self.note, self.fails = False, 0.0, "", 0
        self.posts = 0
        self.last = {}
        self._lock = threading.Lock()
        self._want = None              # latest wanted state (dict) or None until the first frame arrives
        self._posted = None            # what the board was last told, and when
        self._size_checked = False
        self._wake, self._stop = threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name=f"http-device-{jid}")
        self._thread.start()

    # ---- called from the control loop: must return immediately ----
    def send(self, topic, payload, retain=False):
        self.last[topic] = payload
        try:
            if topic.endswith("/frame"):
                from hardware.board_scene import frame_to_hex_rows
                rows, w, h = frame_to_hex_rows(payload)
                with self._lock:
                    prev = self._want or {}
                    self._want = {**prev, "rows": rows, "w": w, "h": h, "ver": payload.get("ver")}
            elif "/board/" in topic and topic.endswith("/command"):
                b = payload.get("board") or {}
                with self._lock:
                    prev = self._want or {}
                    self._want = {**prev, "timer": b.get("timer"), "level": b.get("level") or 0,
                                  "emergency": bool(b.get("emergency")), "clock_min": b.get("clock_min")}
            else:
                return                 # junction command/config topics: not used by a display-only transport
        except Exception as e:
            print(f"HttpDevice({self.jid}): ignoring bad payload for {topic}: {e}")
            return
        self._wake.set()

    # ---- background worker ----
    def _needs_post(self, want, now):
        if "rows" not in want:
            return False
        p = self._posted
        if p is None:
            return True
        if want["ver"] != p["ver"] or want.get("level") != p.get("level") or want.get("emergency") != p.get("emergency"):
            return True
        if (want.get("timer") is None) != (p.get("timer") is None) or want.get("clock_min") != p.get("clock_min"):
            return True
        if want.get("timer") is not None:
            expected = p["timer"] - (now - p["t"])
            if abs(want["timer"] - expected) >= self.DRIFT_S:
                return True
        return now - p["t"] >= self.RESYNC_S

    def _run(self):
        while not self._stop.is_set():
            self._wake.wait(timeout=1.0)
            self._wake.clear()
            if self._stop.is_set():
                break
            with self._lock:
                want = dict(self._want) if self._want else None
            now = time.time()
            if want is None or not self._needs_post(want, now):
                continue
            if self._post(want):
                self.fails = 0
            else:
                self.fails += 1
                self._stop.wait(min(5.0, 0.5 * 2 ** min(self.fails, 4)))       # back off while the board is unreachable

    def _post(self, want):
        from hardware.board_scene import build_scene
        scene = build_scene(want["rows"], want["w"], want["h"], want.get("timer"), want.get("level", 0),
                            want.get("emergency", False), want.get("clock_min"))
        try:
            r = self.client.post(f"{self.base}/api/display", json=scene)
            ok = r.status_code == 200 and bool(r.json().get("ok"))
        except Exception as e:
            self.connected = False
            self.note = f"cannot reach {self.base}: {type(e).__name__}"
            return False
        if not ok:
            self.connected, self.note = False, f"board rejected the scene (HTTP {r.status_code}): {r.text[:80]}"
            return False
        self.connected, self.last_ok, self.note = True, time.time(), ""
        self.posts += 1
        self._posted = {"ver": want.get("ver"), "level": want.get("level"), "emergency": want.get("emergency"),
                        "timer": want.get("timer"), "clock_min": want.get("clock_min"), "t": time.time()}
        if not self._size_checked:
            self._check_size(want)
        return True

    def _check_size(self, want):
        """The sketch has a fixed panel size. A server frame of a different size would be silently cropped or padded."""
        try:
            caps = self.client.get(f"{self.base}/api/capabilities").json()
            bw, bh = int(caps["width"]), int(caps["height"])
        except Exception:
            return                     # try again after the next successful post
        self._size_checked = True
        if (bw, bh) != (want["w"], want["h"]):
            self.note = (f"size mismatch: the server renders {want['w']}x{want['h']} LEDs but the board reports {bw}x{bh}. "
                         "Set panels_cols / panels_rows in the junction's route board to match.")

    def status(self):
        online = self.connected and time.time() - self.last_ok < 2 * self.RESYNC_S
        return {"device_id": self.device_id, "protocol": "http", "connected": self.connected, "online": bool(online),
                "device_mode": "HTTP (display only)", "fault": (not online) or bool(self.note), "firmware": None, "note": self.note}

    def close(self):
        self._stop.set()
        self._wake.set()
        try:
            self.client.close()
        except Exception:
            pass


def make_device(ctl, jid=""):
    if ctl.protocol == "http":
        return HttpDevice(ctl, jid)
    if ctl.protocol == "mqtt":
        try:
            return MqttDevice(ctl, jid)
        except Exception as e:
            print("MQTT unavailable, using simulated device:", e)
    return SimDevice(ctl.device_id, jid)
