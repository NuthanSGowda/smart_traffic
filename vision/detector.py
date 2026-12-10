"""Detector + tracker behind one interface: process(frame, roi_polygon) -> [Det].
Only the ROI's bounding rectangle is sent to the network, with the pixels outside the polygon blacked out."""
from __future__ import annotations
import time
from dataclasses import dataclass
import cv2
import numpy as np


@dataclass
class Det:
    id: int
    cls: str
    conf: float
    box: tuple   # x1, y1, x2, y2 in full-frame pixels


class SimDetector:
    def __init__(self, sim):
        self.sim = sim

    def info(self):
        return {"model": "simulator", "device": "-", "gpu": None, "half": False, "imgsz": None, "infer_ms": None}

    def process(self, frame, poly):
        out = []
        for v in list(self.sim.vehicles):
            x1, y1 = v["x"] - v["wid"] / 2, v["y"] - v["len"]
            out.append(Det(v["id"], v["cls"], 0.95, (x1, y1, x1 + v["wid"], v["y"])))
        return out


class GpuError(RuntimeError):
    pass


class YoloDetector:
    """Ultralytics YOLO (.pt or TensorRT .engine) with built-in ByteTrack/BoT-SORT tracking."""

    def __init__(self, proc, allowed_classes: set[str]):
        try:
            from ultralytics import YOLO
            import torch
        except ImportError as e:
            raise GpuError(f"{e.name or 'a required package'} is not installed in this Python ({e}). pip install ultralytics, then run: python check_gpu.py")
        self.proc = proc
        cuda_ok = torch.cuda.is_available()
        dev = proc.device
        build = f"PyTorch {torch.__version__} (CUDA build: {torch.version.cuda or 'none - CPU-only build'})"
        if dev == "auto":
            dev = 0 if cuda_ok else "cpu"
        elif dev != "cpu" and not cuda_ok:
            raise GpuError(f"processing.device={dev!r} but {build} cannot see a GPU. Run: python check_gpu.py")
        if dev == "cpu" and proc.require_gpu:
            raise GpuError(f"No usable GPU: {build}. Run 'python check_gpu.py' for the fix, "
                           "or set processing.require_gpu=false to run on the CPU (slow: tracking becomes unreliable).")
        self.device = dev
        self.half = bool(proc.half) and dev != "cpu"
        self.gpu_name = torch.cuda.get_device_name(0) if dev != "cpu" else None
        self.model = YOLO(proc.model)
        self.class_ids = [i for i, n in self.model.names.items() if n in allowed_classes]
        if not self.class_ids:
            raise GpuError(f"model '{proc.model}' has none of the classes {sorted(allowed_classes)}")
        self.infer_ms = None

    def info(self):
        return {"model": self.proc.model, "device": "cpu" if self.device == "cpu" else f"cuda:{self.device}",
                "gpu": self.gpu_name, "half": self.half, "imgsz": self.proc.imgsz, "infer_ms": self.infer_ms}

    def process(self, frame, poly):
        x, y, w, h = cv2.boundingRect(poly.astype(np.int32))
        x, y = max(x, 0), max(y, 0)
        crop = frame[y:y + h, x:x + w].copy()
        mask = np.zeros(crop.shape[:2], np.uint8)
        cv2.fillPoly(mask, [(poly - [x, y]).astype(np.int32)], 255)
        crop = cv2.bitwise_and(crop, crop, mask=mask)
        t = time.perf_counter()
        res = self.model.track(crop, persist=True, tracker=self.proc.tracker, conf=self.proc.conf, iou=self.proc.iou,
                               imgsz=self.proc.imgsz, device=self.device, half=self.half,
                               classes=self.class_ids, verbose=False)[0]
        ms = (time.perf_counter() - t) * 1000
        self.infer_ms = ms if self.infer_ms is None else 0.9 * self.infer_ms + 0.1 * ms
        out = []
        if res.boxes is None or res.boxes.id is None:
            return out
        for b, tid, c, cf in zip(res.boxes.xyxy.cpu().numpy(), res.boxes.id.int().cpu().tolist(),
                                 res.boxes.cls.int().cpu().tolist(), res.boxes.conf.cpu().tolist()):
            out.append(Det(int(tid), res.names[c], float(cf), (b[0] + x, b[1] + y, b[2] + x, b[3] + y)))
        return out
