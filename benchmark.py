"""Pick the model / image size for YOUR GPU and YOUR video, and see how well it tracks, before trusting the numbers.

  python benchmark.py --video videos/traffic.mp4 --models yolov8m.pt yolov8x.pt --imgsz 640 960 --frames 300
  python benchmark.py --video videos/traffic.mp4 --models yolov8x.pt --imgsz 640 --export-engine   # also TensorRT (fp16)
  python benchmark.py ... --annotate check.mp4        # writes the recommended config's tracked video so you can look at it

Uses the zone / stop line / calibration from map.json, so draw the zone first. List models small -> large; the recommendation is
the LAST config that reaches --target-fps. 'mean track s' is how long an ID survives in the zone: if it is far below the time a car
needs to cross the zone, IDs are switching (tracker losing vehicles), which no fps figure shows."""
from __future__ import annotations
import argparse, time

import cv2
import numpy as np

from config import MAP_PATH, load_config
from vision.detector import YoloDetector
from vision.pipeline import VisionPipeline


def bench(cfg, j, video, model, imgsz, frames, half=True, require_gpu=True, writer_path=None):
    proc = j.processing.model_copy(update={"model": model, "imgsz": imgsz, "half": half, "require_gpu": require_gpu})
    det = YoloDetector(proc, set(cfg.settings.class_weights))
    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        raise SystemExit(f"cannot open {video}")
    fps_src = cap.get(cv2.CAP_PROP_FPS) or 25.0
    size = (int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
    pipe = VisionPipeline(j, cfg.settings, size)
    step = max(1, round(fps_src / max(proc.max_fps, 1)))            # same frame rate the live system analyses
    writer = cv2.VideoWriter(writer_path, cv2.VideoWriter_fourcc(*"mp4v"), fps_src / step, size) if writer_path else None
    ms, counts, first, last, n, idx = [], [], {}, {}, 0, 0
    while n < frames + 5:
        ok, frame = cap.read()
        if not ok:
            break
        idx += 1
        if (idx - 1) % step:
            continue
        ts = (idx - 1) / fps_src
        t = time.perf_counter()
        inst = pipe.process(frame, ts, det)
        dt = (time.perf_counter() - t) * 1000
        n += 1
        if n > 5:                                                   # first frames = warm-up
            ms.append(dt)
            counts.append(inst["count"])
            for tid in pipe.tracks:
                first.setdefault(tid, ts)
                last[tid] = ts
        if writer is not None:
            writer.write(pipe.annotate(frame, ts, f"{model} @{imgsz}"))
    cap.release()
    if writer is not None:
        writer.release()
    if not ms:
        raise SystemExit("no frames processed")
    life = [last[t] - first[t] for t in first]
    return {"model": model, "imgsz": imgsz, "device": det.info()["device"], "ms": float(np.mean(ms)), "p95_ms": float(np.percentile(ms, 95)),
            "fps": 1000 / float(np.mean(ms)), "mean_count": float(np.mean(counts)), "ids": len(first), "mean_track_s": float(np.mean(life)) if life else 0.0}


def export_engine(model, imgsz):
    from ultralytics import YOLO
    return str(YOLO(model).export(format="engine", half=True, imgsz=imgsz, device=0, batch=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--models", nargs="+", default=["yolov8m.pt", "yolov8x.pt"])
    ap.add_argument("--imgsz", type=int, nargs="+", default=[640])
    ap.add_argument("--frames", type=int, default=300)
    ap.add_argument("--target-fps", type=float, default=15)
    ap.add_argument("--export-engine", action="store_true")
    ap.add_argument("--cpu-ok", action="store_true", help="allow running on the CPU (numbers will be poor)")
    ap.add_argument("--annotate", default=None)
    ap.add_argument("--map", default=str(MAP_PATH))
    a = ap.parse_args()
    cfg = load_config(a.map)
    j = next(x for x in cfg.junctions if not x.virtual)
    cases = [(m, s) for m in a.models for s in a.imgsz]
    if a.export_engine:
        cases += [(export_engine(m, s), s) for m in a.models if m.endswith(".pt") for s in a.imgsz]
    rows = []
    print(f"{'model':<20}{'imgsz':>6}{'device':>8}{'ms/frame':>10}{'p95':>7}{'fps':>7}{'cars in zone':>13}{'IDs':>6}{'mean track s':>13}")
    for m, s in cases:
        r = bench(cfg, j, a.video, m, s, a.frames, require_gpu=not a.cpu_ok)
        rows.append(r)
        print(f"{r['model']:<20}{r['imgsz']:>6}{r['device']:>8}{r['ms']:>10.1f}{r['p95_ms']:>7.0f}{r['fps']:>7.1f}{r['mean_count']:>13.1f}{r['ids']:>6}{r['mean_track_s']:>13.1f}")
    ok = [r for r in rows if r["fps"] >= a.target_fps]
    if ok:
        best = ok[-1]
        print(f"\nRecommended (last config with >= {a.target_fps:.0f} fps): {best['model']} at imgsz {best['imgsz']}  ->  set processing.model / processing.imgsz in map.json")
        if a.annotate:
            bench(cfg, j, a.video, best["model"], best["imgsz"], a.frames, require_gpu=not a.cpu_ok, writer_path=a.annotate)
            print(f"annotated video written to {a.annotate}: check it by eye; look for missed vehicles and ID changes")
    else:
        print(f"\nNo config reached {a.target_fps:.0f} fps. Try a smaller model, a lower imgsz, a tighter zone, or --export-engine.")


if __name__ == "__main__":
    main()
