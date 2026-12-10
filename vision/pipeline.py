"""One camera's vision chain: scale geometry -> detect+track (ROI only) -> metrics -> annotate."""
from __future__ import annotations
import cv2
import numpy as np
from .metrics import MetricsEngine, Ground

COLORS = {"moving": (80, 200, 80), "slow": (230, 160, 40), "short_stop": (0, 210, 255),
          "long": (0, 140, 255), "very_long": (50, 50, 230), "emergency": (200, 60, 170)}   # BGR


class VisionPipeline:
    def __init__(self, jcfg, settings, frame_size):
        fw, fh = frame_size
        cw, ch = jcfg.roi.coordinate_space
        sx, sy = fw / cw, fh / ch
        self.poly = np.float32([[x * sx, y * sy] for x, y in jcfg.roi.polygon])
        line = [[jcfg.stop_line.p1[0] * sx, jcfg.stop_line.p1[1] * sy], [jcfg.stop_line.p2[0] * sx, jcfg.stop_line.p2[1] * sy]]
        self.line = np.int32(line)
        self.engine = MetricsEngine(self.poly, line, Ground(jcfg.calibration, (sx, sy)), jcfg.thresholds, settings)
        self.st = settings
        self.tracks = {}

    def colour(self, s, ts):
        if s.cls in self.st.emergency_classes:
            return COLORS["emergency"]
        dwell = ts - s.entry
        if dwell >= self.st.dwell_very_long_s:
            return COLORS["very_long"]
        if dwell >= self.st.dwell_long_s:
            return COLORS["long"]
        if s.stopped_since and ts - s.stopped_since >= self.st.dwell_short_stop_s:
            return COLORS["short_stop"]
        if s.speed is not None and s.speed < 15:
            return COLORS["slow"]
        return COLORS["moving"]

    def process(self, frame, ts, detector):
        dets = detector.process(frame, self.poly)
        inst, self.tracks = self.engine.update(dets, ts)
        return inst

    def annotate(self, frame, ts, hud: str = ""):
        img = frame.copy()
        cv2.polylines(img, [self.poly.astype(np.int32)], True, (255, 200, 0), 2)
        cv2.line(img, tuple(self.line[0]), tuple(self.line[1]), (255, 255, 255), 3)
        for d in self.engine.excluded:                       # detected but not counted (outside the zone)
            x1, y1, x2, y2 = map(int, d.box)
            cv2.rectangle(img, (x1, y1), (x2, y2), (130, 130, 130), 1)
        for s in self.tracks.values():
            c = self.colour(s, ts)
            x1, y1, x2, y2 = map(int, s.box)
            cv2.rectangle(img, (x1, y1), (x2, y2), c, 2)
            sp = "-" if s.speed is None else f"{s.speed:.0f}"
            label = f"#{s.id} {s.cls} {sp}km/h {ts - s.entry:.0f}s"
            cv2.putText(img, label, (x1, max(12, y1 - 5)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, c, 1, cv2.LINE_AA)
        if hud:
            cv2.putText(img, hud, (12, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2, cv2.LINE_AA)
        return img
