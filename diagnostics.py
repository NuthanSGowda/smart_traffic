"""Plain-language warnings for the dashboard: the things that silently make detection/tracking bad."""
from __future__ import annotations
import numpy as np

SIM_DEFAULT_ROI = [[470, 100], [810, 100], [810, 640], [470, 640]]


def warnings(j, frame_size, proc_fps, src_fps, det_info) -> list[str]:
    out: list[str] = []
    if j.source.type == "sim":
        return out
    cw, ch = j.roi.coordinate_space
    if [[round(x), round(y)] for x, y in j.roi.polygon] == SIM_DEFAULT_ROI:
        out.append("The zone is still the simulator's default, so most vehicles in your video are ignored. "
                   "Live view > Draw zone: click the corners of the road area on your video.")
    if frame_size:
        fw, fh = frame_size
        if abs((fw / fh) / (cw / ch) - 1) > 0.02:
            out.append(f"The zone was drawn for a {cw}x{ch} picture but this video is {fw}x{fh}; the points are stretched and may not line up. Redraw the zone.")
        if j.roi.polygon:
            pts = np.array(j.roi.polygon, float) * [fw / cw, fh / ch]
            span = float(max(np.ptp(pts[:, 0]), np.ptp(pts[:, 1])))
            imgsz = j.processing.imgsz
            if span > 2 * imgsz:
                sug = int(min(1280, np.ceil(span / 2 / 32) * 32))
                out.append(f"The zone is {span:.0f}px across but YOLO sees it at {imgsz}px, so far-away vehicles become too small to detect. "
                           f"Tighten the zone, or set processing.imgsz to {sug} (needs a GPU with enough speed).")
    if det_info and det_info.get("device") == "cpu":
        out.append("YOLO is running on the CPU. Tracking will be unreliable. Run 'python check_gpu.py'.")
    ref = min(j.processing.max_fps, src_fps or j.processing.max_fps)
    if proc_fps and ref and 0 < proc_fps < 0.6 * ref and proc_fps < 10:
        out.append(f"Only {proc_fps:.1f} frames/s are being analysed (target {ref:.0f}). Below about 8-10 fps vehicle IDs start to switch and "
                   "counts drift. Use a smaller model (yolov8m/s), a TensorRT engine, a lower imgsz, or a tighter zone.")
    return out
