"""Video sources behind one interface: read() -> (frame, ts). ts is the source clock in seconds.
FileSource  : MP4 etc., paced like a live stream (drops frames if processing lags), loops.
RtspSource  : threaded reader that always returns the newest frame, reconnects on failure.
SimSource   : synthetic junction approach (cars obey the signal) for developing without video/hardware."""
from __future__ import annotations
import math, random, threading, time
import cv2
import numpy as np


class FileSource:
    kind = "file"

    def __init__(self, path: str, realtime: bool = True, loop: bool = True, drop_frames: bool = False):
        self.drop_frames, self.skipped = drop_frames, 0
        self.cap = cv2.VideoCapture(path)
        if not self.cap.isOpened():
            raise RuntimeError(f"cannot open video file: {path}")
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or 25.0
        self.realtime, self.loop = realtime, loop
        self.idx, self.base, self.t0 = 0, 0.0, time.time()
        self.size = (int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))

    def read(self):
        if self.realtime:
            now_idx = int((time.time() - self.t0) * self.fps)
            while self.drop_frames and self.idx < now_idx - 1 and self.cap.grab():   # behind real time: skip frames
                self.idx += 1
                self.skipped += 1
            wait = self.idx / self.fps - (time.time() - self.t0)
            if wait > 0:
                time.sleep(wait)
        ok, frame = self.cap.read()
        if not ok:
            if not self.loop:
                return None, None
            self.base += self.idx / self.fps
            self.idx, self.t0 = 0, time.time()
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = self.cap.read()
            if not ok:
                return None, None
        ts = self.base + self.idx / self.fps
        self.idx += 1
        return frame, ts

    def release(self):
        self.cap.release()


class RtspSource:
    kind = "rtsp"

    def __init__(self, url: str):
        self.url, self.frame, self.n, self.seen, self.alive = url, None, 0, 0, True
        self.size = None
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while self.alive:
            cap = cv2.VideoCapture(self.url)
            while self.alive and cap.isOpened():
                ok, f = cap.read()
                if not ok:
                    break
                self.frame, self.n = f, self.n + 1
            cap.release()
            time.sleep(2)   # reconnect

    def read(self):
        t = time.time()
        while self.alive and self.n == self.seen and time.time() - t < 3:
            time.sleep(0.005)
        if self.n == self.seen or self.frame is None:
            return None, None
        self.seen = self.n
        return self.frame, time.time()

    def release(self):
        self.alive = False


class SimSource:
    """Vertical two-lane approach, vehicles travel top -> bottom, stop line at y=560. 1 px = 0.08 m."""
    kind = "sim"
    W, H, STOP_Y, LANES = 1280, 720, 560, (560, 720)
    SIZES = {"car": (60, 34), "motorcycle": (34, 16), "bus": (130, 44), "truck": (110, 42),
             "bicycle": (30, 12), "ambulance": (66, 36)}
    MIX = [("car", .62), ("motorcycle", .2), ("truck", .09), ("bus", .06), ("bicycle", .03)]
    COLORS = {"car": (200, 160, 60), "motorcycle": (60, 180, 220), "truck": (90, 120, 200), "bus": (60, 90, 220),
              "bicycle": (150, 200, 90), "ambulance": (240, 240, 240)}

    def __init__(self, signal_getter=None, realtime: bool = True, render: bool = True,
                 demand_vph: float = 900, daily_profile: bool = False, sim_start_hour: float = 0.0, fps: float = 15, seed: int = 7):
        self.get_signal = signal_getter
        self.realtime, self.render, self.fps = realtime, render, fps
        self.demand_vph, self.daily_profile, self.sim_start_hour = demand_vph, daily_profile, sim_start_hour
        self.t, self.next_id, self.vehicles, self.wall = 0.0, 1, [], time.time()
        self.pending_ambulance = False
        self.size = (self.W, self.H)
        self.rng = random.Random(seed)
        self.delays = []          # per-vehicle delay at the stop line (s), for compare_control.py

    # --- controls used by the dashboard ---
    def spawn_ambulance(self):
        self.pending_ambulance = True

    def _aspect(self):
        if self.get_signal:
            return self.get_signal()
        return "GREEN" if (self.t % 60) < 35 else "RED"      # fixed-time fallback (used by extract.py --sim)

    def _rate(self):
        r = self.demand_vph / 3600.0
        if self.daily_profile:
            h = (self.sim_start_hour + self.t / 3600.0) % 24
            r *= 0.35 + 1.6 * math.exp(-((h - 9) / 1.6) ** 2) + 1.8 * math.exp(-((h - 18) / 1.8) ** 2)
        return r

    def _spawn(self, dt):
        cls = None
        if self.pending_ambulance:
            cls, self.pending_ambulance = "ambulance", False
        elif self.rng.random() < self._rate() * dt:
            x, acc = self.rng.random(), 0
            for c, p in self.MIX:
                acc += p
                if x <= acc:
                    cls = c
                    break
        if not cls:
            return
        lane = self.rng.randrange(len(self.LANES))
        ln, wd = self.SIZES[cls]
        if any(v["lane"] == lane and v["y"] - v["len"] < 40 + ln for v in self.vehicles):
            return
        self.vehicles.append(dict(id=self.next_id, cls=cls, lane=lane, x=self.LANES[lane], y=10.0, len=ln, wid=wd,
                                  v=0.0, t0=self.t, v0=self.rng.uniform(110, 150) * (1.3 if cls == "ambulance" else 1)))
        self.next_id += 1

    def _step(self, dt):
        aspect = self._aspect()
        for lane in range(len(self.LANES)):
            vs = sorted((v for v in self.vehicles if v["lane"] == lane), key=lambda v: -v["y"])
            for i, v in enumerate(vs):
                gap = 1e9
                if i > 0:
                    gap = vs[i - 1]["y"] - vs[i - 1]["len"] - v["y"] - 14
                before_line = v["y"] < self.STOP_Y - 2
                if before_line and (aspect != "GREEN") and v["cls"] != "ambulance" and not (aspect == "YELLOW" and self.STOP_Y - v["y"] < 40):
                    gap = min(gap, self.STOP_Y - 4 - v["y"])
                target = min(v["v0"], max(gap, 0) * 2.2)
                v["v"] += max(-450 * dt, min(250 * dt, target - v["v"]))
                v["y"] += v["v"] * dt
                if not v.get("crossed") and v["y"] >= self.STOP_Y:
                    v["crossed"] = True
                    self.delays.append(self.t - v["t0"] - (self.STOP_Y - 10) / v["v0"])
        self.vehicles = [v for v in self.vehicles if v["y"] - v["len"] < self.H]

    def read(self):
        if self.realtime:
            wait = self.wall + 1 / self.fps - time.time()
            if wait > 0:
                time.sleep(wait)
            now = time.time()
            dt, self.wall = min(0.25, now - self.wall), now
        else:
            dt = 1 / self.fps
        self._spawn(dt)
        self._step(dt)
        self.t += dt
        return (self._draw() if self.render else None), self.t

    def _draw(self):
        img = np.full((self.H, self.W, 3), 45, np.uint8)
        cv2.rectangle(img, (470, 0), (810, self.H), (70, 70, 70), -1)
        for y in range(0, self.H, 60):
            cv2.line(img, (640, y), (640, y + 30), (200, 200, 200), 3)
        cv2.line(img, (470, self.STOP_Y), (810, self.STOP_Y), (255, 255, 255), 6)
        for v in self.vehicles:
            x1, y1 = int(v["x"] - v["wid"] / 2), int(v["y"] - v["len"])
            cv2.rectangle(img, (x1, y1), (x1 + int(v["wid"]), int(v["y"])), self.COLORS[v["cls"]], -1)
        col = {"GREEN": (80, 200, 80), "YELLOW": (0, 200, 255), "RED": (60, 60, 230)}[self._aspect()]
        cv2.circle(img, (870, self.STOP_Y - 20), 22, col, -1)
        return img

    def release(self):
        pass


def make_source(src_cfg, signal_getter=None, realtime=True, render=True, demand_vph=900):
    if src_cfg.type == "file":
        return FileSource(src_cfg.path, realtime=realtime, loop=src_cfg.loop, drop_frames=src_cfg.drop_frames)
    if src_cfg.type == "rtsp":
        return RtspSource(src_cfg.url)
    return SimSource(signal_getter, realtime=realtime, render=render, demand_vph=demand_vph)
