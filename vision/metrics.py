"""Per-vehicle state + traffic metrics + time-window aggregation.
Shared by the live system and extract.py so training data uses the exact same definitions."""
from __future__ import annotations
from collections import deque
import cv2
import numpy as np

MEAN_KEYS = ("count", "density", "avg_speed", "occupancy", "avg_dwell", "queue_veh", "queue_m", "stopped")
SUM_KEYS = ("arrivals", "departures")


class Ground:
    """Image pixel -> metres on the road plane. Uses a 4-point homography when calibrated, else a flat scale."""

    def __init__(self, cal, scale_xy=(1.0, 1.0)):
        sx, sy = scale_xy
        self.H = None
        if len(cal.image_points) == 4 and len(cal.world_points_m) == 4:
            src = np.float32([[x * sx, y * sy] for x, y in cal.image_points])
            self.H = cv2.getPerspectiveTransform(src, np.float32(cal.world_points_m))
        self.mpp = cal.meters_per_pixel / max(sx, 1e-9)

    def __call__(self, p):
        if self.H is not None:
            q = cv2.perspectiveTransform(np.float32([[p]]), self.H)[0][0]
            return float(q[0]), float(q[1])
        return p[0] * self.mpp, p[1] * self.mpp


class TrackState:
    def __init__(self, det, ts, side):
        self.id, self.cls, self.entry, self.last, self.side = det.id, det.cls, ts, ts, side
        self.hist = deque(maxlen=20)
        self.speed = None            # km/h, None until enough history
        self.stopped_since = None
        self.crossed = False
        self.box = det.box
        self.dist = 0.0              # metres before the stop line (>0 = on approach side)


class MetricsEngine:
    def __init__(self, poly, stop_line, ground: Ground, th, settings):
        self.poly = np.float32(poly)
        self.roi_area = max(cv2.contourArea(self.poly), 1.0)
        self.p1, self.p2 = np.float32(stop_line[0]), np.float32(stop_line[1])
        self.g, self.th, self.st = ground, th, settings
        self.g1, self.g2 = np.float32(ground(tuple(self.p1))), np.float32(ground(tuple(self.p2)))
        self.glen = max(float(np.linalg.norm(self.g2 - self.g1)), 1e-6)
        self.approach_side = self._side(self.poly.mean(axis=0))
        self.tracks: dict[int, TrackState] = {}
        self.excluded = []

    def _side(self, p):
        d = self.p2 - self.p1
        v = np.float32(p) - self.p1
        return 1 if d[0] * v[1] - d[1] * v[0] >= 0 else -1

    def _dist_m(self, g):
        d = self.g2 - self.g1
        v = np.float32(g) - self.g1
        return float((d[0] * v[1] - d[1] * v[0]) / self.glen) * self.approach_side

    def update(self, dets, ts) -> tuple[dict, dict]:
        th, arrivals, departures, emergency = self.th, 0, 0, False
        seen = set()
        for d in dets:
            foot = ((d.box[0] + d.box[2]) / 2, d.box[3])
            if cv2.pointPolygonTest(self.poly, foot, False) < 0:
                continue
            seen.add(d.id)
            g = self.g(foot)
            s = self.tracks.get(d.id)
            if s is None:
                s = self.tracks[d.id] = TrackState(d, ts, self._side(foot))
                arrivals += 1
            s.cls, s.box, s.last = d.cls, d.box, ts
            s.hist.append((ts, g))
            old = next((h for h in s.hist if ts - h[0] <= 1.5), None)
            if old is not None and ts - old[0] >= 0.5:
                v = float(np.hypot(g[0] - old[1][0], g[1] - old[1][1])) / (ts - old[0]) * 3.6
                s.speed = v if s.speed is None else 0.6 * s.speed + 0.4 * v
            if s.speed is not None:
                if s.speed < th.stop_speed_kmh:
                    s.stopped_since = s.stopped_since or ts
                else:
                    s.stopped_since = None
            s.dist = self._dist_m(g)
            if not s.crossed and self._side(foot) != s.side:
                s.crossed = True
                departures += 1
            if d.cls in self.st.emergency_classes:
                emergency = True
        for tid in [t for t, s in self.tracks.items() if t not in seen and ts - s.last > 1.5]:
            s = self.tracks.pop(tid)
            if not s.crossed and abs(s.dist) < 6:      # vanished right at the stop line
                departures += 1
        self.excluded = [d for d in dets if d.id not in seen]      # seen by the detector but outside the zone (foot point)
        live = [s for s in self.tracks.values() if s.id in seen]
        speeds = [s.speed for s in live if s.speed is not None]
        w = self.st.class_weights
        area = sum((s.box[2] - s.box[0]) * (s.box[3] - s.box[1]) for s in live)
        # queue: stopped/slow vehicles chained back from the stop line
        cand = sorted((s for s in live if s.speed is not None and s.speed < th.queue_speed_kmh
                       and s.dist >= 0), key=lambda s: s.dist)
        qn, qm = 0, 0.0
        if cand and cand[0].dist <= 10:
            prev = cand[0].dist
            for s in cand:
                if s.dist - prev > 8:
                    break
                qn, qm, prev = qn + 1, s.dist, s.dist
        by_class: dict[str, int] = {}
        for s in live:
            by_class[s.cls] = by_class.get(s.cls, 0) + 1
        inst = dict(ts=ts, count=len(live), by_class=by_class,
                    density=float(sum(w.get(s.cls, 1.0) for s in live)),
                    avg_speed=float(np.mean(speeds)) if speeds else None,
                    occupancy=float(min(100.0, area / self.roi_area * 100)),
                    avg_dwell=float(np.mean([ts - s.entry for s in live])) if live else 0.0,
                    queue_veh=qn, queue_m=float(qm),
                    stopped=sum(1 for s in live if s.stopped_since and ts - s.stopped_since >= 2.0),
                    arrivals=arrivals, departures=departures, emergency=emergency)
        return inst, {s.id: s for s in live}


class Aggregator:
    """Collapses instantaneous samples into fixed windows (mean for levels, sum for events)."""

    def __init__(self, window_s: float):
        self.w, self.buf, self.start = window_s, [], None

    def add(self, ts, inst):
        if self.start is None:
            self.start = ts
        self.buf.append(inst)
        if ts - self.start < self.w:
            return None
        out = {}
        for k in MEAN_KEYS:
            vals = [x[k] for x in self.buf if x.get(k) is not None]
            out[k] = float(np.mean(vals)) if vals else None
        for k in SUM_KEYS:
            out[k] = int(sum(x.get(k, 0) for x in self.buf))
        out["arrival_rate"] = out["arrivals"] * 60.0 / self.w
        out["departure_rate"] = out["departures"] * 60.0 / self.w
        self.buf, self.start = [], ts
        return out
