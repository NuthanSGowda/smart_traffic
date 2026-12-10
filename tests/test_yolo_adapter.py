"""Checks OUR side of the YOLO adapter (ROI crop/mask, coordinate offsets, class filter) with a fake Ultralytics model.
It does not test Ultralytics itself; run the dashboard on real footage for that."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
from config import Processing
from vision.detector import YoloDetector


class T:                       # minimal tensor stand-in
    def __init__(self, a): self.a = np.array(a)
    def cpu(self): return self
    def numpy(self): return self.a
    def int(self): return T(self.a.astype(int))
    def tolist(self): return self.a.tolist()


class FakeModel:
    names = {2: "car", 0: "person", 5: "bus"}
    def track(self, crop, **kw):
        self.seen = (crop.shape, kw)
        boxes = type("B", (), dict(xyxy=T([[10, 20, 50, 60]]), id=T([7]), cls=T([2]), conf=T([0.9])))
        return [type("R", (), dict(boxes=boxes, names=FakeModel.names))()]


def test_roi_crop_offset_and_class_filter():
    d = object.__new__(YoloDetector)
    d.proc, d.device, d.half, d.model = Processing(), "cpu", False, FakeModel()
    d.class_ids = [2, 5]
    d.infer_ms = None
    frame = np.full((720, 1280, 3), 255, np.uint8)
    poly = np.float32([[400, 100], [800, 100], [800, 600], [400, 600]])
    out = d.process(frame, poly)
    shape, kw = d.model.seen
    assert shape[:2] == (501, 401)                       # only the ROI rectangle is sent to the network
    assert kw["classes"] == [2, 5] and kw["persist"] is True
    assert out[0].id == 7 and out[0].cls == "car" and out[0].box == (410, 120, 450, 160)   # mapped back to full-frame pixels
